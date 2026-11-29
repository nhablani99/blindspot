"""Hybrid search_emails: keyword and semantic matches, merged, de-duplicated and scoped (Voyage faked)."""

from contextlib import nullcontext

from app.assistant import tools as t
from app.assistant.embeddings import EmbeddingError
from app.assistant.indexing import embed_email
from app.assistant.tools import TOOLS, AssistantContext
from app.models import Attachment
from tests.test_assistant_indexing import FakeEmbedder
from tests.test_intake_graph import seed_email


# A user's email, embedded the way intake would embed it.
def embedded_email(db, body, subject="Update", user_id="user_a", embedder=None):
    email = seed_email(db, body, subject=subject, user_id=user_id)
    embed_email(db, email.id, embedder or FakeEmbedder())
    db.flush()
    return email


# Search as user_a with the fake embedder.
def search(db, query, embedder=None, user_id="user_a"):
    return t.search_emails(db, user_id, query, embedder=embedder or FakeEmbedder())


# Ids and match kinds of the results, in order.
def hits(result) -> list[tuple[int, str]]:
    return [(e["email_id"], e["match"]) for e in result["emails"]]


# The Phase 2 acceptance test: different words, same meaning.
def test_problem_at_the_port_finds_terminal_congestion(db):
    congestion = embedded_email(db, "Heavy terminal congestion at Long Beach; berths are running 3 days behind.", subject="Delay notice")
    embedded_email(db, "Please find the commercial invoice attached.", subject="Invoice")
    result = search(db, "problem at the port")
    assert hits(result) == [(congestion.id, "semantic")]
    assert result["semantic_search"] == "used"


# An email found both ways appears once, marked "both", and ranks above single matches.
def test_keyword_and_semantic_hit_is_merged_and_ranked_first(db):
    both = embedded_email(db, "Port congestion is getting worse at the terminal.", subject="Port congestion")
    semantic_only = embedded_email(db, "Berths are full and the quay is backed up.", subject="Delay")
    keyword_only = embedded_email(db, "Reminder: the port congestion surcharge invoice is due.", subject="Invoice")
    keyword_only.embedding = FakeEmbedder.vector("invoice payment")  # its meaning is the invoice, not the port
    db.add(keyword_only)
    db.flush()
    result = search(db, "port congestion")
    ids = [i for i, _ in hits(result)]
    assert ids[0] == both.id and dict(hits(result))[both.id] == "both"
    assert len(ids) == len(set(ids)) == 3
    assert dict(hits(result))[semantic_only.id] == "semantic"
    assert dict(hits(result))[keyword_only.id] == "keyword"


# Unrelated mail is not returned just because it is the "nearest" vector.
def test_unrelated_emails_are_not_semantic_matches(db):
    embedded_email(db, "Lunch on Friday?", subject="Team")
    assert search(db, "problem at the port")["emails"] == []


# A match in an attachment's text finds its email, with the snippet from the attachment.
def test_attachment_text_matches_semantically(db):
    email = seed_email(db, "See the attached notice.", subject="Notice")
    db.add(Attachment(email_id=email.id, filename="notice.pdf", extracted_text="Terminal congestion: berth windows cancelled"))
    db.flush()
    embed_email(db, email.id, FakeEmbedder())
    db.flush()
    [hit] = search(db, "problem at the port")["emails"]
    assert (hit["email_id"], hit["match"], hit["attachment"]) == (email.id, "semantic", "notice.pdf")
    assert "Terminal congestion" in hit["snippet"]


# Another user's mail is never returned, by meaning or by attachment.
def test_semantic_search_is_scoped_to_the_user(db):
    theirs = embedded_email(db, "Terminal congestion everywhere", user_id="user_b")
    db.add(Attachment(email_id=theirs.id, filename="x.pdf", extracted_text="Port congestion", embedding=FakeEmbedder.vector("port")))
    db.flush()
    assert search(db, "problem at the port")["emails"] == []


# Emails not embedded yet are still found by keyword.
def test_unembedded_emails_still_match_by_keyword(db):
    plain = seed_email(db, "Terminal congestion report", subject="Report")
    assert hits(search(db, "terminal congestion")) == [(plain.id, "keyword")]


# With Voyage down, search falls back to keywords and says so.
def test_embedding_failure_falls_back_to_keywords(db):
    keyword = embedded_email(db, "Customs hold on the container", subject="Hold")
    result = search(db, "customs hold", embedder=FakeEmbedder(error=EmbeddingError("Voyage returned 503")))
    assert hits(result) == [(keyword.id, "keyword")]
    assert result["semantic_search"] == "unavailable"


# Without an embedder (no key) search is keyword-only and says so.
def test_without_embedder_search_is_keyword_only(db):
    keyword = seed_email(db, "Customs hold on the container", subject="Hold")
    result = t.search_emails(db, "user_a", "customs hold")
    assert hits(result) == [(keyword.id, "keyword")]
    assert result["semantic_search"] == "not configured"


# The query is embedded as a query, not a document.
def test_query_is_embedded_as_a_query(db):
    embedder = FakeEmbedder()
    search(db, "problem at the port", embedder=embedder)
    assert embedder.calls == [(["problem at the port"], "query")]


# The tool hands the context's embedder to the search.
def test_tool_uses_the_context_embedder(db):
    congestion = embedded_email(db, "Terminal congestion at the berth")
    context = AssistantContext(user_id="user_a", session_factory=lambda: nullcontext(db), embedder=FakeEmbedder())
    tool = next(x for x in TOOLS if x.name == "search_emails")
    result = tool.func(runtime=type("R", (), {"context": context})(), query="problem at the port")
    assert [e["email_id"] for e in result["emails"]] == [congestion.id]
