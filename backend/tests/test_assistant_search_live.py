"""Search against the real Voyage API. Runs only with VOYAGE_LIVE=1 (and a key); two requests per run,
since keys without a payment method get 3 a minute. The fake embedder proves the plumbing; this proves
the meaning, and is where the semantic cut-off is checked when the model changes."""

from app.assistant.embeddings import VoyageEmbedder
from app.assistant.indexing import index_email
from app.assistant.tools import search_emails
from app.config import settings
from sqlmodel import select

from app.models import EmailChunk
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
    for email in [congestion, *others]:
        index_email(db, email.id, None)  # chunks first, as intake writes them without a key
    db.flush()
    chunks = list(db.exec(select(EmailChunk).order_by(EmailChunk.id)))
    for chunk, vector in zip(chunks, voyage([c.text for c in chunks], input_type="document")):  # one request
        chunk.embedding = vector
    db.flush()

    result = search_emails(db, "user_a", "problem at the port", embedder=voyage)  # the second request

    assert result["semantic_search"] == "used"
    assert result["emails"], "nothing matched: the semantic cut-off is too strict for Voyage's distances"
    assert (result["emails"][0]["email_id"], result["emails"][0]["match"]) == (congestion.id, "semantic")
    lunch = others[2]
    assert lunch.id not in [e["email_id"] for e in result["emails"]], "the cut-off lets unrelated mail through"
