"""Cleaning email bodies (quoted replies, signatures) and cutting text into overlapping chunks: pure functions."""

import pytest

from app.assistant.chunking import CHUNK_OVERLAP_WORDS, CHUNK_WORDS, chunk_words, clean_email_body

FORWARDER_REPLY = """Hi Sam,

The terminal is congested and MSKU7734512 will now discharge on Dec 3.

Best regards,
Dana Lee
Ops Manager | Harbor Forwarding
+1 555 0100

On Mon, Nov 24, 2026 at 9:14 AM Sam Ortiz <sam@importer.example> wrote:
> Any update on the container?
> Thanks
"""


# A real reply: the new message stays, the signature block and the quoted thread go.
def test_cleans_a_forwarder_reply():
    assert clean_email_body(FORWARDER_REPLY) == "Hi Sam,\n\nThe terminal is congested and MSKU7734512 will now discharge on Dec 3."


# Each kind of quoted thread is cut from where it starts.
@pytest.mark.parametrize(
    "thread",
    [
        "On Mon, Nov 24, 2026 at 9:14 AM Sam <sam@x.example> wrote:\nold text",
        "On Mon, Nov 24, 2026 at 9:14 AM Sam Ortiz\n<sam@x.example> wrote:\nold text",  # header wrapped onto two lines
        "-----Original Message-----\nFrom: Sam\nold text",
        "From: Sam Ortiz <sam@x.example>\nSent: Monday, November 24, 2026 9:14 AM\nTo: Dana\nSubject: RE: update\nold text",
        "________________________________\nFrom: Sam\nold text",
    ],
)
def test_cuts_quoted_threads(thread):
    assert clean_email_body(f"New message.\n\n{thread}") == "New message."


# Lines quoted with ">" are dropped wherever they are.
def test_drops_quoted_lines():
    assert clean_email_body("Answer below.\n> what is the ETA?\nIt is Dec 3.") == "Answer below.\nIt is Dec 3."


# The standard "-- " signature delimiter cuts everything after it.
def test_cuts_at_signature_delimiter():
    assert clean_email_body("Box is cleared.\n-- \nDana Lee\nHarbor Forwarding") == "Box is cleared."


# Phone footers go.
def test_removes_sent_from_my_phone():
    assert clean_email_body("Pickup confirmed for tomorrow.\n\nSent from my iPhone") == "Pickup confirmed for tomorrow."


# A sign-off followed by real content is not a signature: nothing is cut.
def test_keeps_content_after_a_mid_message_sign_off():
    body = "Thanks for the update.\nThe vessel is MSC Aurora and the new ETA is Dec 3, with the invoice to follow next week once the factory confirms the final carton count."
    assert clean_email_body(body) == body


# Nothing to clean: the body comes back trimmed, with runs of blank lines collapsed.
def test_plain_body_is_kept():
    assert clean_email_body("  Line one.\n\n\n\nLine two.  ") == "Line one.\n\nLine two."


# A body that is only a quoted thread cleans to empty (the subject still gets indexed).
def test_all_quoted_body_cleans_to_empty():
    assert clean_email_body("> just the old message\n> again") == ""


# Short text is one chunk.
def test_short_text_is_one_chunk():
    assert chunk_words("Terminal congestion at Long Beach") == ["Terminal congestion at Long Beach"]


# Long text becomes ~400-word chunks that overlap, covering every word.
def test_long_text_is_cut_into_overlapping_chunks():
    words = [f"w{i}" for i in range(1000)]
    chunks = chunk_words(" ".join(words))
    sizes = [len(c.split()) for c in chunks]
    assert all(s <= CHUNK_WORDS for s in sizes)
    step = CHUNK_WORDS - CHUNK_OVERLAP_WORDS
    for a, b in zip(chunks, chunks[1:]):
        assert a.split()[step:] == b.split()[:CHUNK_OVERLAP_WORDS]  # the overlap repeats the boundary
    assert chunks[0].split()[0] == "w0" and chunks[-1].split()[-1] == "w999"


# Exactly one chunk's worth is not split.
def test_exactly_one_chunk_of_words():
    assert len(chunk_words(" ".join(["w"] * CHUNK_WORDS))) == 1


# Blank text has no chunks.
def test_blank_text_has_no_chunks():
    assert chunk_words("   \n ") == []
