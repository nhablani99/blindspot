"""Seed a mock inbox for one user: python -m app.seed_inbox --user-id <clerk user id>

Stands in for a real mailbox in the demo. Safe to run twice: emails already present (by
message id) are skipped. Message ids are per user so two users can each have the mock inbox.
"""

import argparse
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlmodel import Session, select

from app.intake.sample_pdf import make_pdf
from app.models import Attachment, Email


@dataclass(frozen=True)
class SeedEmail:
    key: str
    from_address: str
    subject: str
    body: str
    received_at: datetime
    folder: str = "inbox"
    attachments: tuple[tuple[str, bytes], ...] = field(default_factory=tuple)


_INVOICE = make_pdf(
    [
        "COMMERCIAL INVOICE   No. CI-55120   Date: 2026-10-29",
        "Seller: Yantian Cookware Co., Ltd., Yantian District, Shenzhen, China",
        "Buyer PO: PO-1042",
        "2,000 x DO-5QT-RED  Dutch oven 5qt red   USD 18.10   USD 36,200.00",
        "Container MSKU7731026   B/L MAEU123456789   Vessel MSC Lena",
    ]
)
_SCANNED_CUSTOMS_NOTICE = make_pdf([])  # an image-only scan: pdfplumber finds no text, Claude reads it

SEED_EMAILS: list[SeedEmail] = [
    SeedEmail(
        key="rolled",
        from_address="ops@harbor-forwarding.example",
        subject="MSKU7731026 / PO-1042 rolled to next vessel",
        body=(
            "Hi,\n\nContainer MSKU7731026 (PO-1042, booking BKG-88231) was rolled from MSC Lena to the next "
            "vessel, MSC Aurora, due to overbooking.\n\nNew ETA Long Beach: Nov 24.\n\nRegards,\nHarbor Forwarding"
        ),
        received_at=datetime(2026, 11, 2, 9, 30, tzinfo=UTC),
    ),
    # The search demo: says "terminal congestion" and "berth", never "port", so "problem at the port"
    # finds it only by meaning. It is also a real ETA change for the rolled container.
    SeedEmail(
        key="congestion",
        from_address="ops@harbor-forwarding.example",
        subject="LBCT congestion: MSC Aurora berth delayed (MSKU7731026)",
        body=(
            "Hi,\n\nHeavy congestion at the Long Beach container terminal: vessels are waiting up to 4 days "
            "for a berth. MSC Aurora, carrying container MSKU7731026 (PO-1042), is now expected to berth on "
            "Nov 28 instead of Nov 24. Discharge and truck pickup move with it.\n\nWe will confirm the berth "
            "window once the terminal publishes it.\n\nRegards,\nHarbor Forwarding"
        ),
        received_at=datetime(2026, 11, 22, 14, 10, tzinfo=UTC),
    ),
    SeedEmail(
        key="invoice",
        from_address="sales@yantian-cookware.example",
        subject="Commercial invoice CI-55120",
        body="Dear buyer,\n\nPlease find the commercial invoice for your order attached.\n\nLi Wei\nYantian Cookware",
        received_at=datetime(2026, 10, 30, 3, 15, tzinfo=UTC),
        attachments=(("CI-55120.pdf", _INVOICE),),
    ),
    SeedEmail(
        key="customs",
        from_address="entries@pacific-brokerage.example",
        subject="Customs notice for PO-1042",
        body="Hello,\n\nThe customs notice for PO-1042 is attached (scanned).\n\nPacific Brokerage",
        received_at=datetime(2026, 11, 25, 16, 5, tzinfo=UTC),
        attachments=(("customs-notice-scan.pdf", _SCANNED_CUSTOMS_NOTICE),),
    ),
    SeedEmail(
        key="spam-match",
        from_address="noreply@carrier-alerts.example",
        subject="Delivery appointment needed: PO-1042",
        body="Your shipment for PO-1042 needs a delivery appointment at the warehouse. Reply to book a slot.",
        received_at=datetime(2026, 11, 26, 7, 45, tzinfo=UTC),
        folder="spam",
    ),
    SeedEmail(
        key="spam-promo",
        from_address="deals@label-printer.example",
        subject="40% off thermal shipping labels this week",
        body="Stock up on 4x6 thermal labels. Offer ends Sunday.",
        received_at=datetime(2026, 11, 26, 12, 0, tzinfo=UTC),
        folder="spam",
    ),
    SeedEmail(
        key="newsletter",
        from_address="news@freight-weekly.example",
        subject="Freight Weekly: Pacific rates ease",
        body="Spot rates on the transpacific eased for a third week as capacity returned.",
        received_at=datetime(2026, 11, 27, 6, 0, tzinfo=UTC),
    ),
]


# A message id unique per user and seed email, so seeding is repeatable.
def _message_id(user_id: str, key: str) -> str:
    return f"<seed-{key}-{user_id}@blindspot.example>"


# Add the mock emails (and their PDFs) to a user's inbox; returns how many were new.
def seed_inbox(session: Session, user_id: str) -> int:
    existing = set(
        session.exec(select(Email.message_id).where(Email.message_id.in_([_message_id(user_id, s.key) for s in SEED_EMAILS])))
    )
    added = 0
    for seed in SEED_EMAILS:
        message_id = _message_id(user_id, seed.key)
        if message_id in existing:
            continue
        email = Email(
            message_id=message_id,
            user_id=user_id,
            from_address=seed.from_address,
            subject=seed.subject,
            body=seed.body,
            folder=seed.folder,
            received_at=seed.received_at,
        )
        session.add(email)
        session.flush()
        session.add_all(Attachment(email_id=email.id, filename=name, content=pdf) for name, pdf in seed.attachments)
        added += 1
    session.commit()
    return added


# CLI entry point: seed the dev database for one Clerk user.
def main() -> None:
    from app.db import engine

    parser = argparse.ArgumentParser(description="Seed a mock inbox for one Clerk user.")
    parser.add_argument("--user-id", required=True, help="Clerk user id, e.g. user_2abc...")
    args = parser.parse_args()
    with Session(engine) as session:
        added = seed_inbox(session, args.user_id)
    print(f"Added {added} email(s) to {args.user_id}'s inbox ({len(SEED_EMAILS) - added} already present).")


if __name__ == "__main__":
    main()
