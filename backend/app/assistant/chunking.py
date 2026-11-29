"""Turning email text into searchable chunks: strip what is not the sender's new message, then cut long
text into overlapping ~400-word pieces. Pure functions; app/assistant/indexing.py stores the result.

Cleaning is conservative: a rule only fires on a pattern that is clearly a quoted thread or a
signature, so a real sentence is never thrown away. Search would rather index a stray footer than lose
the line that says the container moved.
"""

import re

CHUNK_WORDS = 400  # about a page: big enough to keep a point together, small enough to match precisely
CHUNK_OVERLAP_WORDS = 50  # repeated at each boundary, so a sentence cut in two is still whole in one chunk
MAX_SIGNATURE_LINES = 6  # a sign-off followed by more than this is a message, not a signature
MAX_SIGNATURE_LINE_CHARS = 60

_THREAD_STARTS = [
    re.compile(r"^\s*On\b.*\bwrote:\s*$"),  # Gmail / Apple Mail: "On Mon, ... Sam <sam@x> wrote:"
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$", re.IGNORECASE),  # Outlook classic
    re.compile(r"^\s*_{10,}\s*$"),  # Outlook web's separator line
]
_ON_LINE = re.compile(r"^\s*On\b")
_WROTE_LINE = re.compile(r"\bwrote:\s*$")
_FROM_LINE = re.compile(r"^\s*From:\s")
_SENT_OR_DATE_LINE = re.compile(r"^\s*(Sent|Date):\s")
_SIGNATURE_DELIMITER = re.compile(r"^--\s?$")  # the standard "-- " line
_PHONE_FOOTER = re.compile(r"^\s*Sent from my \w+", re.IGNORECASE)
_SIGN_OFF = re.compile(
    r"^\s*((best|kind|warm(est)?)\s+regards|regards|thanks|thank you|many thanks|cheers|best|sincerely)\s*[,.!]?\s*$",
    re.IGNORECASE,
)


# Where the quoted thread or signature starts, or None.
def _cut_index(lines: list[str]) -> int | None:
    for i, line in enumerate(lines):
        if any(p.match(line) for p in _THREAD_STARTS) or _SIGNATURE_DELIMITER.match(line):
            return i
        # "On ... Sam Ortiz" with "<sam@x> wrote:" wrapped onto the next line.
        if _ON_LINE.match(line) and i + 1 < len(lines) and _WROTE_LINE.search(lines[i + 1]):
            return i
        # Outlook's header block: "From: ..." then "Sent:" or "Date:" within the next few lines.
        if _FROM_LINE.match(line) and any(_SENT_OR_DATE_LINE.match(l) for l in lines[i + 1 : i + 4]):
            return i
    return None


# Drop a closing signature block: the last sign-off line and a few short lines after it.
def _without_signature_block(lines: list[str]) -> list[str]:
    for i in range(len(lines) - 1, -1, -1):
        if _SIGN_OFF.match(lines[i]):
            after = [l for l in lines[i + 1 :] if l.strip()]
            if len(after) <= MAX_SIGNATURE_LINES and all(len(l) <= MAX_SIGNATURE_LINE_CHARS for l in after):
                return lines[:i]
            return lines
    return lines


# The sender's new message: quoted threads, "> " lines, signatures and phone footers removed.
def clean_email_body(body: str) -> str:
    lines = body.replace("\r\n", "\n").split("\n")
    cut = _cut_index(lines)
    if cut is not None:
        lines = lines[:cut]
    lines = [l for l in lines if not l.lstrip().startswith(">") and not _PHONE_FOOTER.match(l)]
    lines = _without_signature_block(lines)
    text = "\n".join(l.rstrip() for l in lines).strip()
    return re.sub(r"\n{3,}", "\n\n", text)


# Text cut into chunks of at most CHUNK_WORDS words, consecutive chunks sharing CHUNK_OVERLAP_WORDS.
def chunk_words(text: str, size: int = CHUNK_WORDS, overlap: int = CHUNK_OVERLAP_WORDS) -> list[str]:
    words = text.split()
    if not words:
        return []
    if len(words) <= size:
        return [" ".join(words)]
    step = size - overlap
    chunks, start = [], 0
    while True:
        chunks.append(" ".join(words[start : start + size]))
        if start + size >= len(words):
            return chunks
        start += step
