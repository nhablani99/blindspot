"""GET /api/search/debug: every stage of the email search pipeline for one query, so it can be shown on
screen (the /search-debug page). Behind SEARCH_DEBUG_ENABLED, off by default and on Railway: it exposes
scores and internals. Signed-in only, and scoped to the caller's mail like the assistant's search.
"""

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, select

from app.assistant import search
from app.assistant.embeddings import Embedder, Reranker
from app.assistant.routes import get_query_embedder, get_reranker
from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.models import Attachment, Email

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/search", tags=["search"])

TEXT_CHARS = 280  # enough of each matching chunk to see why it matched, on a slide


# Whether the debug route is on; overridden in tests.
def get_debug_enabled() -> bool:
    return settings.search_debug_enabled


# Each stage of the search for `q`, with ranks, scores and the emails' subjects and senders.
@router.get("/debug")
def search_debug(
    q: str = Query(...),
    user_id: str = Depends(require_user),
    enabled: bool = Depends(get_debug_enabled),
    session: Session = Depends(get_session),
    embedder: Optional[Embedder] = Depends(get_query_embedder),
    reranker: Optional[Reranker] = Depends(get_reranker),
) -> dict[str, Any]:
    if not enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    query = search.clean_query(q)
    if query is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"Search for {search.MIN_QUERY_CHARS} to {search.MAX_QUERY_CHARS} characters"
        )
    stages = search.run_search(session, user_id, query, embedder, reranker)

    email_ids = {h.email_id for h in stages.keyword + stages.semantic}
    emails = {e.id: e for e in session.exec(select(Email).where(Email.id.in_(email_ids)))} if email_ids else {}
    attachment_ids = {h.attachment_id for h in stages.keyword + stages.semantic if h.attachment_id}
    filenames = (
        dict(session.exec(select(Attachment.id, Attachment.filename).where(Attachment.id.in_(attachment_ids))).all())
        if attachment_ids
        else {}
    )

    # Who sent the hit's email and what it matched on.
    def about(hit: search.Hit) -> dict[str, Any]:
        email = emails[hit.email_id]
        return {
            "email_id": hit.email_id,
            "subject": email.subject,
            "from": email.from_address,
            "date": email.received_at.isoformat(),
            "attachment": filenames.get(hit.attachment_id),
            "text": search.matching_text(hit.text, query)[:TEXT_CHARS],
        }

    # A merged (or reranked) entry, ranked in its list.
    def merged_out(rank: int, m: search.Merged) -> dict[str, Any]:
        return {
            "rank": rank,
            **about(m.best),
            "match": m.match,
            "rrf": m.rrf,
            "keyword_rank": m.keyword_rank,
            "semantic_rank": m.semantic_rank,
            "rerank_score": m.rerank_score,
        }

    logger.info(
        "search_debug user_id=%s keyword=%d semantic=%d semantic_status=%s rerank_status=%s",
        user_id, len(stages.keyword), len(stages.semantic), stages.semantic_status, stages.rerank_status,
    )
    return {
        "query": query,
        "semantic_status": stages.semantic_status,
        "rerank_status": stages.rerank_status,
        "semantic_margin": search.SEMANTIC_MARGIN,
        "semantic_ceiling": search.SEMANTIC_MAX_DISTANCE,
        "semantic_threshold": stages.semantic_threshold,  # the limit this query used: closest + margin, capped
        "rrf_k": search.RRF_K,
        "candidates": search.CANDIDATES,
        "keyword": [{"rank": i, **about(h), "score": h.score} for i, h in enumerate(stages.keyword, start=1)],
        "semantic": [{"rank": i, **about(h), "distance": h.score} for i, h in enumerate(stages.semantic, start=1)],
        "merged": [merged_out(i, m) for i, m in enumerate(stages.merged, start=1)],
        "reranked": [merged_out(i, m) for i, m in enumerate(stages.reranked, start=1)] if stages.reranked is not None else None,
        "results": [merged_out(i, m) for i, m in enumerate(stages.results, start=1)],
    }
