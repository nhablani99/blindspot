"""search_emails over email_chunks: full-text and semantic search, merged by reciprocal rank fusion, top 5
(Voyage faked by a deterministic concept embedder)."""

from contextlib import nullcontext

import pytest

from app.assistant import search as s
from app.assistant.embeddings import EmbeddingError
from app.assistant.indexing import index_email
from app.assistant.tools import TOOLS, AssistantContext, search_emails
from app.models import EMBEDDING_DIMENSIONS, Attachment, EmailChunk
from tests.test_assistant_indexing import FakeEmbedder
from tests.test_intake_graph import seed_email

CONTAINER = "MSKU7734512"


# A user's email, chunked and embedded the way intake does it.
def embedded_email(db, body, subject="Update", user_id="user_a", embedder=None, attachments=()):
    email = seed_email(db, body, subject=subject, user_id=user_id)
    for filename, text in attachments:
        db.add(Attachment(email_id=email.id, filename=filename, extracted_text=text))
    db.flush()
    index_email(db, email.id, embedder or FakeEmbedder())
    db.flush()
    return email


# Search as a user with the fake embedder (or the one given).
def search(db, query, embedder=None, user_id="user_a"):
    return search_emails(db, user_id, query, embedder=embedder if embedder is not None else FakeEmbedder())


# (email id, match kind) of each result, in order.
def hits(result) -> list[tuple[int, str]]:
    return [(e["email_id"], e["match"]) for e in result["emails"]]


# ---------- The three acceptance tests ----------


# Semantic: different words, same meaning.
def test_problem_at_the_port_finds_terminal_congestion(db):
    congestion = embedded_email(db, "Heavy terminal congestion at Long Beach; berths are 3 days behind.", subject="Delay notice")
    embedded_email(db, "Please find the commercial invoice attached.", subject="Invoice")
    result = search(db, "problem at the port")
    assert hits(result) == [(congestion.id, "semantic")]
    assert result["semantic_search"] == "used"


# Keyword: an exact container number finds that email, even among mail about the same topic.
def test_container_number_finds_the_exact_email(db):
    exact = embedded_email(db, f"Container {CONTAINER} is held for exam at the terminal.", subject="Exam hold")
    embedded_email(db, "Container MSCU1111111 is held for exam at the terminal.", subject="Exam hold")
    result = search(db, CONTAINER)
    assert hits(result)[0] == (exact.id, "keyword")
    assert CONTAINER in result["emails"][0]["matching_text"]


# Scoping: another user's mail never comes back, by keyword, by meaning, or by ID.
def test_one_user_never_sees_another_users_emails(db):
    embedded_email(db, f"Terminal congestion; container {CONTAINER} delayed.", user_id="user_b")
    for query in ["problem at the port", "terminal congestion", CONTAINER, "7734512"]:
        assert search(db, query)["emails"] == [], query


# ---------- Keyword (full-text) ----------


# Full-text search matches word forms: "congested" finds "congestion".
def test_full_text_matches_word_forms(db):
    email = embedded_email(db, "Expect congestion at the terminal this week.", subject="Heads up")
    # The fake embedder knows "congestion" and "terminal" but not these forms, so only full-text matches.
    assert hits(search(db, "congested terminals")) == [(email.id, "keyword")]


# A partial identifier still matches, through the ID fallback full-text search cannot do.
def test_partial_identifier_matches(db):
    exact = embedded_email(db, f"Container {CONTAINER} discharged.", subject="Discharge")
    assert hits(search(db, "7734512")) == [(exact.id, "keyword")]
    assert hits(search(db, "PO-1042")) == []  # no PO in the mail


# A PO number with a hyphen is found whole.
def test_po_number_matches(db):
    po = embedded_email(db, "Invoice for PO-1042 attached.", subject="Invoice")
    assert (po.id, "keyword") in hits(search(db, "PO-1042"))


# Search syntax and punctuation in a question never break the query.
@pytest.mark.parametrize("query", ['"terminal congestion"', "congestion -customs", "50% (urgent)!", "what's the ETA?"])
def test_odd_queries_do_not_fail(db, query):
    embedded_email(db, "Terminal congestion at the port.", subject="Port")
    assert "error" not in search(db, query)


# Quoted replies are not indexed, so an old message quoted in a reply does not match.
def test_quoted_replies_are_not_searched(db):
    embedded_email(db, "Thanks, noted.\n\nOn Mon, Nov 24, 2026 Sam <sam@x.example> wrote:\n> Is MSCU2222222 delayed?", subject="Re: update")
    assert search(db, "MSCU2222222")["emails"] == []


# ---------- Merging and results ----------


# An email found both ways appears once, as "both", and ranks first.
def test_found_both_ways_is_merged_and_ranked_first(db):
    both = embedded_email(db, "Port congestion is getting worse at the terminal.", subject="Port congestion")
    semantic_only = embedded_email(db, "Berths are full and the quay is backed up.", subject="Delay")
    result = search(db, "port congestion")
    assert hits(result)[0] == (both.id, "both")
    assert (semantic_only.id, "semantic") in hits(result)
    assert len({i for i, _ in hits(result)}) == len(hits(result))


# Unrelated mail is never a semantic match just for being the nearest vector.
def test_unrelated_mail_is_not_a_match(db):
    embedded_email(db, "Lunch on Friday?", subject="Team")
    assert search(db, "problem at the port")["emails"] == []


# A match inside an attachment returns its email, naming the attachment and quoting its text.
def test_attachment_match_names_the_attachment(db):
    email = embedded_email(db, "See the attached notice.", subject="Notice", attachments=[("notice.pdf", "Terminal congestion: berth windows cancelled")])
    [hit] = search(db, "problem at the port")["emails"]
    assert (hit["email_id"], hit["attachment"]) == (email.id, "notice.pdf")
    assert "berth windows cancelled" in hit["matching_text"]


# One long attachment matching in many chunks is still one result; at most five come back.
def test_one_email_is_one_result_and_at_most_five(db):
    long_pdf = " ".join(["terminal congestion at the berth"] * 400)  # many matching chunks
    embedded_email(db, "Report attached.", subject="Report", attachments=[("report.pdf", long_pdf)])
    for i in range(6):
        embedded_email(db, f"Terminal congestion update number {i}.", subject=f"Update {i}")
    result = search(db, "terminal congestion")
    ids = [i for i, _ in hits(result)]
    assert len(ids) == 5 == len(set(ids))


# Each result carries what the assistant needs to cite it.
def test_result_shape(db):
    email = embedded_email(db, "Terminal congestion at Long Beach.", subject="Delay notice")
    [hit] = search(db, "terminal congestion")["emails"]
    assert hit["email_id"] == email.id
    assert {"from", "date", "subject", "match", "matching_text", "attachment", "shipment_id", "folder"} <= set(hit)
    assert hit["from"] == "ops@harbor-forwarding.example" and hit["date"].startswith("2026-11-27")


# ---------- Without Voyage ----------


# Chunks without vectors are still found by keyword.
def test_unembedded_chunks_are_found_by_keyword(db):
    email = seed_email(db, "Terminal congestion report", subject="Report")
    index_email(db, email.id, None)
    db.flush()
    assert hits(search(db, "terminal congestion")) == [(email.id, "keyword")]


# Voyage down: keyword results, and the result says semantic search was unavailable.
def test_voyage_failure_falls_back_to_keywords(db):
    email = embedded_email(db, "Customs hold on the container", subject="Hold")
    result = search(db, "customs hold", embedder=FakeEmbedder(error=EmbeddingError("Voyage returned 429")))
    assert hits(result) == [(email.id, "keyword")]
    assert result["semantic_search"] == "unavailable"


# No embedder: keyword-only, and it says so.
def test_without_embedder_search_is_keyword_only(db):
    email = embedded_email(db, "Customs hold on the container", subject="Hold")
    result = search_emails(db, "user_a", "customs hold")
    assert hits(result) == [(email.id, "keyword")]
    assert result["semantic_search"] == "not configured"


# The query is embedded once, as a query.
def test_query_is_embedded_as_a_query(db):
    embedder = FakeEmbedder()
    search(db, "problem at the port", embedder=embedder)
    assert embedder.calls == [(["problem at the port"], "query")]


# A query that is too short or long is refused.
@pytest.mark.parametrize("query", ["x", "y" * 101])
def test_query_length_is_checked(db, query):
    assert "error" in search(db, query)


# ---------- The semantic cut-off: relative to the closest match, with a ceiling ----------


# A user's email with one chunk whose vector sits at exactly `distance` (cosine) from the fake "port" query.
def email_at_distance(db, distance: float, subject: str, axis: int) -> int:
    import math

    similarity = 1 - distance
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[0] = similarity  # the "port" axis
    vector[axis] = math.sqrt(1 - similarity**2)  # each email its own other axis, so they are unrelated
    email = seed_email(db, subject, subject=subject)
    db.add(EmailChunk(email_id=email.id, user_id="user_a", chunk_index=0, text=subject, embedding=vector))
    db.flush()
    return email.id


# The semantic distances search kept, by subject, for the fake "port" query.
def kept(db) -> dict[int, float]:
    stages = s.run_search(db, "user_a", "port", FakeEmbedder())
    return {h.email_id: round(h.score, 3) for h in stages.semantic}


# A sharp question: the closest match is near, so a mediocre one just past the margin is dropped,
# even though it is well inside the ceiling (the old fixed 0.62 let these in).
def test_sharp_question_keeps_only_matches_near_the_best(db):
    best = email_at_distance(db, 0.45, "Cargo ready date", axis=600)
    within = email_at_distance(db, 0.52, "Cargo ready (revised)", axis=601)
    past_margin = email_at_distance(db, 0.56, "Delivery appointment", axis=602)
    assert set(kept(db)) == {best, within}
    assert past_margin not in kept(db)


# A vague question: the best answer is far, but still the best, so it and its near neighbours are kept.
def test_vague_question_keeps_its_best_answer(db):
    best = email_at_distance(db, 0.687, "Container delayed at Busan", axis=610)
    near = email_at_distance(db, 0.703, "Rolled to next vessel", axis=611)
    past_ceiling = email_at_distance(db, 0.724, "Freight Weekly newsletter", axis=612)
    assert set(kept(db)) == {best, near}
    assert past_ceiling not in kept(db)


# When nothing is within the ceiling, nothing matches, however "best" the nearest is.
def test_nothing_within_the_ceiling_matches_nothing(db):
    email_at_distance(db, 0.80, "Lunch on Friday?", axis=620)
    assert kept(db) == {}


# The margin and ceiling are inclusive, and the threshold used is reported for the debug page.
def test_threshold_is_reported(db):
    email_at_distance(db, 0.40, "Invoice", axis=630)
    stages = s.run_search(db, "user_a", "port", FakeEmbedder())
    assert stages.semantic_threshold == pytest.approx(0.40 + s.SEMANTIC_MARGIN)
    assert s.run_search(db, "user_b", "port", FakeEmbedder()).semantic_threshold is None  # no hits, no threshold


# ---------- The HNSW index under a user filter ----------


# Another user's chunks nearest the query (more than one HNSW candidate list) do not crowd out this
# user's match: the iterative scan keeps going until it has this user's rows.
def test_hnsw_search_finds_the_users_match_behind_other_users_chunks(db):
    port = FakeEmbedder.vector("port")
    theirs = seed_email(db, "theirs", user_id="user_b")
    db.add_all(
        [EmailChunk(email_id=theirs.id, user_id="user_b", chunk_index=i, text=f"chunk {i}", embedding=port) for i in range(80)]
    )
    mine = seed_email(db, "mine")
    near_port = [0.9, 0.1] + [0.0] * (EMBEDDING_DIMENSIONS - 2)  # close to "port", but behind all of theirs
    db.add(EmailChunk(email_id=mine.id, user_id="user_a", chunk_index=0, text="berth delays", embedding=near_port))
    db.flush()
    stages = s.run_search(db, "user_a", "problem at the port", FakeEmbedder())
    assert [h.email_id for h in stages.semantic] == [mine.id]


# ---------- Reranking ----------


class FakeReranker:
    """Scores each document by how many times it says "urgent"; records what it was asked."""

    def __init__(self, error: Exception | None = None):
        self.calls: list[tuple[str, list[str]]] = []
        self.error = error

    # One score per document, in document order.
    def __call__(self, query: str, documents: list[str]) -> list[float]:
        self.calls.append((query, list(documents)))
        if self.error:
            raise self.error
        return [d.lower().count("urgent") / 10 for d in documents]


# With a reranker the results follow its scores, and both orders are kept for the debug page.
def test_reranker_reorders_the_merged_results(db):
    plain = embedded_email(db, "Terminal congestion at the port.", subject="Port congestion")
    urgent = embedded_email(db, "Urgent urgent: congestion at the terminal.", subject="Delay")
    reranker = FakeReranker()
    stages = s.run_search(db, "user_a", "port congestion", FakeEmbedder(), reranker=reranker)
    assert [m.email_id for m in stages.merged][0] == plain.id  # found both ways, so first before reranking
    assert [m.email_id for m in stages.results] == [urgent.id, plain.id]
    assert stages.rerank_status == "used" and stages.reranked[0].rerank_score == pytest.approx(0.2)
    [(query, documents)] = reranker.calls
    assert query == "port congestion" and len(documents) == len(stages.merged)


# A reranker failure keeps the merged order and says so.
def test_reranker_failure_keeps_the_merged_order(db):
    embedded_email(db, "Terminal congestion at the port.", subject="Port congestion")
    stages = s.run_search(db, "user_a", "port congestion", FakeEmbedder(), reranker=FakeReranker(error=s.RerankError("429")))
    assert stages.rerank_status == "unavailable" and stages.reranked is None
    assert stages.results == stages.merged[: s.RESULTS]


# Without a reranker nothing is reranked.
def test_no_reranker_means_no_rerank_stage(db):
    embedded_email(db, "Terminal congestion at the port.", subject="Port congestion")
    stages = s.run_search(db, "user_a", "port congestion", FakeEmbedder())
    assert (stages.rerank_status, stages.reranked) == ("off", None)


# The reranker is never called when nothing matched.
def test_reranker_is_not_called_without_candidates(db):
    reranker = FakeReranker()
    s.run_search(db, "user_a", "port congestion", FakeEmbedder(), reranker=reranker)
    assert reranker.calls == []


# The tool passes the context's reranker through.
def test_tool_uses_the_context_reranker(db):
    embedded_email(db, "Terminal congestion at the port.", subject="Port congestion")
    urgent = embedded_email(db, "Urgent: terminal congestion.", subject="Delay")
    context = AssistantContext(user_id="user_a", session_factory=lambda: nullcontext(db), embedder=FakeEmbedder(), reranker=FakeReranker())
    tool = next(x for x in TOOLS if x.name == "search_emails")
    result = tool.func(runtime=type("R", (), {"context": context})(), query="terminal congestion")
    assert result["emails"][0]["email_id"] == urgent.id and result["reranked"] is True


# ---------- The tool ----------


# The tool passes the context's embedder to the search.
def test_tool_uses_the_context_embedder(db):
    congestion = embedded_email(db, "Terminal congestion at the berth")
    context = AssistantContext(user_id="user_a", session_factory=lambda: nullcontext(db), embedder=FakeEmbedder())
    tool = next(x for x in TOOLS if x.name == "search_emails")
    result = tool.func(runtime=type("R", (), {"context": context})(), query="problem at the port")
    assert [e["email_id"] for e in result["emails"]] == [congestion.id]
