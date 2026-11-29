"""Hybrid search against the real Voyage API. Skipped without VOYAGE_API_KEY (as in CI); costs a few
hundred tokens and two requests per run (keys without a payment method are limited to a few requests a
minute). The fake embedder proves the plumbing; this proves the meaning."""

from app.assistant import tools as t
from app.assistant.embeddings import VoyageEmbedder
from app.assistant.indexing import email_text, embed_email
from app.config import settings
from tests.test_intake_graph import seed_email

# Realistic mail for an importer: one about the port, the rest about other things.
CONGESTION = ("Delay notice", "Heavy terminal congestion at Long Beach. Vessels are waiting 4 days for a berth.")
OTHERS = [
    ("Commercial invoice", "Please find attached the commercial invoice for PO-1042, payment due in 30 days."),
    ("Customs entry filed", "We filed the customs entry for your shipment; duty will be invoiced separately."),
    ("Lunch Friday?", "Are you free for lunch on Friday? The new taco place opened downtown."),
    ("New product samples", "The factory sent photos of the new enamel colours for next season."),
]


# "problem at the port" shares no words with "terminal congestion", but real embeddings find it first.
def test_problem_at_the_port_finds_terminal_congestion_with_voyage(db, live_voyage_key):
    voyage = VoyageEmbedder(live_voyage_key, model=settings.voyage_model)
    congestion = seed_email(db, CONGESTION[1], subject=CONGESTION[0])
    others = [seed_email(db, body, subject=subject) for subject, body in OTHERS]
    emails = [congestion, *others]
    # One request for every document, then hand each email its real vector.
    vectors = dict(zip((email_text(e) for e in emails), voyage([email_text(e) for e in emails], input_type="document")))
    for email in emails:
        assert embed_email(db, email.id, lambda texts, input_type: [vectors[t] for t in texts])
    db.flush()
    embedder = voyage  # the query is embedded for real, in the search

    result = t.search_emails(db, "user_a", "problem at the port", embedder=embedder)

    assert result["semantic_search"] == "used"
    assert result["emails"], "nothing matched: the semantic cut-off is too strict for Voyage's distances"
    top = result["emails"][0]
    assert (top["email_id"], top["match"]) == (congestion.id, "semantic")
    lunch = others[2]
    assert lunch.id not in [e["email_id"] for e in result["emails"]], "the cut-off lets unrelated mail through"
