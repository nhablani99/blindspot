"""The email search pipeline behind the assistant's search_emails tool and the search debug page.

    keyword   Postgres full-text search over the user's chunks (stemmed English), plus an ILIKE fallback
              for identifier-like terms (container, PO, booking numbers) that full-text search only
              matches whole: "7734512" still finds MSKU7734512
    semantic  the query embedded by Voyage (input_type="query"), nearest chunks by cosine distance through
              the HNSW index, kept when within SEMANTIC_MARGIN of the closest one and never past
              SEMANTIC_MAX_DISTANCE
    merged    each list collapsed to one hit per email (its best chunk), then reciprocal rank fusion:
              score = sum over lists of 1 / (RRF_K + rank), so an email found both ways comes first
    reranked  optional (RERANK_ENABLED): Voyage's reranker reorders the merged candidates
    results   the top RESULTS emails

Every query is filtered by user_id. The HNSW search runs with pgvector's iterative scan, so other users'
chunks near the query cannot crowd this user's rows out of the index's candidate list.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import func, or_, text
from sqlmodel import Session, select

from app.assistant.embeddings import EmbeddingError, RerankError
from app.models import EmailChunk

CANDIDATES = 20  # per list, and how many merged emails go to the reranker
RESULTS = 5
RRF_K = 60  # the usual reciprocal rank fusion constant
# Which semantic matches count. Distances depend on the question: a sharp one ("when is the cargo
# ready?") finds its email at ~0.45 with unrelated mail from ~0.58, while a vague one ("problem at the
# port") finds its best answer only at ~0.69. So a match must be within SEMANTIC_MARGIN of the closest
# match for this query, and never past the SEMANTIC_MAX_DISTANCE ceiling (unrelated mail: 0.72 and up).
# Measured with voyage-4 over 8 questions on real forwarder mail; see TESTING.md before changing.
SEMANTIC_MARGIN = 0.08
SEMANTIC_MAX_DISTANCE = 0.72
MIN_QUERY_CHARS = 2
MAX_QUERY_CHARS = 100
MATCHING_TEXT_CHARS = 800

# Terms worth matching inside words: 4+ characters with at least one digit (MSKU7734512, PO-1042, 7734512).
_TERM = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-/]{3,}")


@dataclass(frozen=True)
class Hit:
    """One email's best chunk in one list."""

    email_id: int
    chunk_id: int
    attachment_id: Optional[int]
    text: str
    score: float  # keyword: full-text rank (higher is better); semantic: cosine distance (lower is better)


@dataclass
class Merged:
    email_id: int
    rrf: float
    keyword_rank: Optional[int]
    semantic_rank: Optional[int]
    best: Hit  # the chunk shown as the matching text: from the list where the email ranked higher
    rerank_score: Optional[float] = None

    # "keyword", "semantic" or "both".
    @property
    def match(self) -> str:
        if self.keyword_rank and self.semantic_rank:
            return "both"
        return "keyword" if self.keyword_rank else "semantic"


@dataclass
class SearchStages:
    query: str
    semantic_status: str  # "used", "unavailable" (Voyage failed) or "not configured" (no key)
    keyword: list[Hit] = field(default_factory=list)
    semantic: list[Hit] = field(default_factory=list)
    semantic_threshold: Optional[float] = None  # the distance limit this query used; None without hits
    merged: list[Merged] = field(default_factory=list)
    rerank_status: str = "off"  # "off", "used" or "unavailable"
    reranked: Optional[list[Merged]] = None

    # The emails search returns: the reranked order when there is one, else the merged order.
    @property
    def results(self) -> list[Merged]:
        return (self.reranked if self.reranked is not None else self.merged)[:RESULTS]


# The query trimmed, or None when it is too short or long to search.
def clean_query(query: str) -> Optional[str]:
    query = " ".join(query.split())
    return query if MIN_QUERY_CHARS <= len(query) <= MAX_QUERY_CHARS else None


# Identifier-like terms in the query, for the ILIKE fallback.
def identifier_terms(query: str) -> list[str]:
    return [t for t in _TERM.findall(query) if any(c.isdigit() for c in t)]


# The term with LIKE wildcards escaped, so "50%" means the text "50%".
def _like(term: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", term) + "%"


# The hits with only each email's first (best) one kept, in order.
def _best_per_email(hits: list[Hit]) -> list[Hit]:
    seen: set[int] = set()
    best = []
    for h in hits:
        if h.email_id not in seen:
            seen.add(h.email_id)
            best.append(h)
    return best


# A hit for a chunk row.
def _hit(chunk: EmailChunk, score: float) -> Hit:
    return Hit(chunk.email_id, chunk.id, chunk.attachment_id, chunk.text, float(score))


# The user's chunks matching the query by full-text search, best first, then identifier matches.
def keyword_hits(session: Session, user_id: str, query: str) -> list[Hit]:
    tsquery = func.websearch_to_tsquery("english", query)
    rank = func.ts_rank_cd(EmailChunk.search_vector, tsquery)
    rows = session.exec(
        select(EmailChunk, rank)
        .where(EmailChunk.user_id == user_id, EmailChunk.search_vector.op("@@")(tsquery))
        .order_by(rank.desc(), EmailChunk.id)
        .limit(CANDIDATES)
    ).all()
    hits = [_hit(chunk, r) for chunk, r in rows]
    terms = identifier_terms(query)
    if terms:
        found = {h.chunk_id for h in hits}
        for chunk in session.exec(
            select(EmailChunk)
            .where(EmailChunk.user_id == user_id, or_(*(EmailChunk.text.ilike(_like(t), escape="\\") for t in terms)))
            .order_by(EmailChunk.id)
            .limit(CANDIDATES)
        ):
            if chunk.id not in found:
                hits.append(_hit(chunk, 0.0))
    return _best_per_email(hits)


# The user's chunks nearest the query vector within the cut-off, nearest first, and the cut-off used:
# the closest distance plus SEMANTIC_MARGIN, capped at SEMANTIC_MAX_DISTANCE (None when nothing is near).
def semantic_hits(session: Session, user_id: str, vector: list[float]) -> tuple[list[Hit], Optional[float]]:
    # Keep scanning the HNSW graph past other users' rows until there are enough of this user's.
    session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    distance = EmailChunk.embedding.cosine_distance(vector)
    rows = session.exec(
        select(EmailChunk, distance)
        .where(EmailChunk.user_id == user_id, EmailChunk.embedding.is_not(None))
        .order_by(distance)
        .limit(CANDIDATES)
    ).all()
    # relaxed_order may return near-ties slightly out of order; the cut-off applies after the index search.
    ranked = sorted(((chunk, float(d)) for chunk, d in rows), key=lambda r: (r[1], r[0].id))
    if not ranked or ranked[0][1] > SEMANTIC_MAX_DISTANCE:
        return [], None
    threshold = min(ranked[0][1] + SEMANTIC_MARGIN, SEMANTIC_MAX_DISTANCE)
    return _best_per_email([_hit(chunk, d) for chunk, d in ranked if d <= threshold]), threshold


# Reciprocal rank fusion of the two lists, one entry per email, best first.
def merge(keyword: list[Hit], semantic: list[Hit]) -> list[Merged]:
    merged: dict[int, Merged] = {}
    for rank, h in enumerate(keyword, start=1):
        merged[h.email_id] = Merged(h.email_id, 1 / (RRF_K + rank), keyword_rank=rank, semantic_rank=None, best=h)
    for rank, h in enumerate(semantic, start=1):
        entry = merged.get(h.email_id)
        if entry is None:
            merged[h.email_id] = Merged(h.email_id, 1 / (RRF_K + rank), keyword_rank=None, semantic_rank=rank, best=h)
        else:
            entry.rrf += 1 / (RRF_K + rank)
            entry.semantic_rank = rank
            if rank < entry.keyword_rank:
                entry.best = h
    best_rank = lambda m: min(r for r in (m.keyword_rank, m.semantic_rank) if r)  # noqa: E731
    return sorted(merged.values(), key=lambda m: (-m.rrf, best_rank(m), -m.email_id))[:CANDIDATES]


# Run the whole pipeline for one user and return every stage (search_emails shows the results; the
# debug page shows all of it). A Voyage failure only skips the semantic list or the rerank.
def run_search(
    session: Session,
    user_id: str,
    query: str,
    embedder: Optional[Callable[..., list[list[float]]]] = None,
    reranker: Optional[Callable[[str, list[str]], list[float]]] = None,
) -> SearchStages:
    stages = SearchStages(query=query, semantic_status="not configured")
    stages.keyword = keyword_hits(session, user_id, query)
    if embedder is not None:
        try:
            [vector] = embedder([query], input_type="query")
            stages.semantic, stages.semantic_threshold = semantic_hits(session, user_id, vector)
            stages.semantic_status = "used"
        except EmbeddingError:
            stages.semantic_status = "unavailable"
    stages.merged = merge(stages.keyword, stages.semantic)
    if reranker is not None and stages.merged:
        try:
            scores = reranker(query, [m.best.text for m in stages.merged])
            for m, score in zip(stages.merged, scores):
                m.rerank_score = score
            stages.reranked = sorted(stages.merged, key=lambda m: -m.rerank_score)
            stages.rerank_status = "used"
        except RerankError:
            stages.rerank_status = "unavailable"  # keep the merged order
    return stages


# Up to MATCHING_TEXT_CHARS of the chunk around the first query word it contains, or its start.
def matching_text(chunk_text: str, query: str) -> str:
    if len(chunk_text) <= MATCHING_TEXT_CHARS:
        return chunk_text
    lowered = chunk_text.lower()
    positions = [lowered.find(w.lower()) for w in query.split() if len(w) > 2]
    at = min((p for p in positions if p >= 0), default=0)
    start = max(0, at - MATCHING_TEXT_CHARS // 4)
    piece = chunk_text[start : start + MATCHING_TEXT_CHARS]
    return ("…" if start else "") + piece + ("…" if start + MATCHING_TEXT_CHARS < len(chunk_text) else "")
