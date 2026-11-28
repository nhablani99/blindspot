# Testing the login slice

## Setup (once)

1. **Test user.** Create a user in the Clerk dashboard whose email contains `+clerk_test`
   (e.g. `blindspot-e2e+clerk_test@example.com`). Clerk accepts `424242` as the
   verification code for these addresses.
2. **Frontend env** (`frontend/.env.local`, gitignored): the Clerk keys plus
   `E2E_CLERK_USER_USERNAME` and `E2E_CLERK_USER_PASSWORD`. See `.env.local.example`.
3. **Backend env** (`backend/.env`, gitignored): `CLERK_SECRET_KEY` and
   `E2E_CLERK_USER_USERNAME`. See `.env.example`.
4. **Browser:** `cd frontend && pnpm exec playwright install chromium`
5. **Database:** start Docker Desktop, then `docker compose up -d` from the repo root.
   Postgres listens on **port 5433** (5432 is left for a Homebrew Postgres).
   The model tests create and migrate their own `inbound_test` database; each test
   runs in a transaction that is rolled back.

## Migrations (Alembic)

```bash
cd backend
./venv/bin/alembic upgrade head                          # apply all migrations
./venv/bin/alembic revision --autogenerate -m "message"  # after changing app/models.py
./venv/bin/alembic check                                 # fails if models and migrations differ
./venv/bin/alembic downgrade -1                          # roll back the last migration
```

Always read a generated migration before applying it.

## Run

```bash
# Backend: database model, /api/me and no-secrets checks (needs the Docker database)
cd backend && ./venv/bin/pytest -v

# Frontend: auth flows in Chromium (starts `pnpm dev` if it isn't running)
cd frontend && pnpm test:e2e
```

## What is covered

| # | Scenario | Where |
|---|---|---|
| 1 | Sign up → verify → `/dashboard` | `frontend/e2e/auth.spec.ts` (expected failure: sign-in only) |
| 2 | Sign in, correct credentials → `/dashboard` | `frontend/e2e/auth.spec.ts` |
| 3 | Wrong password → error, stays on sign-in | `frontend/e2e/auth.spec.ts` |
| 4 | Google sign-in → `/dashboard` | **Manual**, below |
| 5 | `/dashboard` signed out → `/sign-in` | `frontend/e2e/auth.spec.ts` |
| 6 | Sign in after that redirect → `/dashboard` | `frontend/e2e/auth.spec.ts` |
| 7 | Sign out → `/dashboard` → `/sign-in` | `frontend/e2e/auth.spec.ts` |
| 8 | `/api/me` without token → 401 | `backend/tests/test_me.py` |
| 9 | `/api/me` with valid token → user id | `backend/tests/test_me.py` (locally signed token; tokens minted through Clerk's backend API carry no `azp`, so `require_user` rightly rejects them) |
| 10 | No `.env` files or Clerk secret keys in git (tracked files and full history) | `backend/tests/test_no_secrets.py` |

## Manual test 4: Google sign-in

Google blocks automated browsers, so this one is checked by hand.

1. Open a private window and go to `http://localhost:3000/sign-in`.
2. Click **Continue with Google** and pick a Google account that is allowed to sign in.
3. **Pass:** you land on `http://localhost:3000/dashboard` and the account menu shows that Google account.
4. Sign out from the account menu. **Pass:** you are back on `/sign-in`.
5. If sign-in is restricted in Clerk, also try an account that is *not* allowed.
   **Pass:** Clerk refuses it and you stay on `/sign-in`.

# Testing the memory agent (task reminders)

The memory agent (`backend/app/agents/`) marks overdue tasks, emails reminders through Resend,
escalates tasks only the user can fix, closes tasks when a matching update is accepted, and reminds
team channels about posts nobody acknowledged within 4 hours.

## Setup

The automated tests need only the Docker database (see step 5 above). Resend is replaced by a stub
mailer or `httpx.MockTransport`, and Claude by a fake client, so no keys are used and no email is sent.

For the manual test below, `backend/.env` also needs:

- `RESEND_API_KEY`: from the Resend dashboard.
- `RESEND_FROM` (optional): a sender on a domain verified in Resend. Without it, mail goes from
  `onboarding@resend.dev`, which Resend only delivers to the Resend account's own address. A
  reminder to anyone else is refused, and the task is escalated with
  "Resend refused it: You can only send testing emails to your own email address…".
- `SCHEDULER_ENABLED=false` (optional): stops the 5-minute job, so only **Run reminders** sends.

`--reload` only watches `.py` files: restart uvicorn after editing `.env`.

## Run

```bash
cd backend && ./venv/bin/pytest -v tests/test_memory_*.py tests/test_mailer.py   # 75 tests
```

They also run as part of the full `./venv/bin/pytest` suite and in CI.

## What is covered

| # | Scenario | Where |
|---|---|---|
| 11 | Each reminder rule on its own: automation off, no contact, contact not on the shipment, no template → escalate; reminded < 24h ago → wait (never escalate); exactly 24h → send | `backend/tests/test_memory_rules.py` |
| 12 | 3 reminders unanswered → escalate instead of a 4th, but only after the 3rd has had its 24h | `test_memory_rules.py`, `test_memory_service.py` |
| 13 | Waiting tasks past due become overdue; tasks not yet due and done tasks are left alone | `test_memory_service.py` |
| 14 | A send writes `messages_sent` (`auto_sent`, `status=sent`), increments `reminder_count`, sets `last_contacted_at` and adds a "Sent a reminder to…" alert | `test_memory_service.py` |
| 15 | A contact who emailed about the shipment counts as on it (address case ignored) | `test_memory_service.py` |
| 16 | **No double-sends:** a second run the same day, and two concurrent runs (two real sessions; the second skips the locked task), each send exactly once | `test_memory_service.py` |
| 17 | A temporary Resend failure records nothing and retries with the same idempotency key; no Resend key → nothing sent or logged as sent | `test_memory_service.py` |
| 18 | Resend refuses the email (4xx) → task escalated with Resend's reason, not retried | `test_memory_service.py`, `test_mailer.py` |
| 19 | Resend request: auth header, `Idempotency-Key`, payload; 409 reused key → rejection for a person to check; 409 concurrent / 429 / 5xx / timeout → retry later | `test_mailer.py` |
| 20 | Templates: the ask is fixed text, kept word for word; a Claude greeting with numbers, money, a question, a link or a second line falls back to the plain greeting | `test_memory_templates.py` |
| 21 | Accepting a `pickup_confirmed` update closes the matching task (direct path and paused graph); two matching tasks → none closed, user alerted | `test_memory_completion.py` |
| 22 | Unacknowledged channel post > 4h → reminded once, for the owner and team members; no email | `test_memory_channel.py` |
| 23 | Live stream sends each `memory_alert` and `channel_post_reminder` once; alerts are private to the shipment owner | `test_memory_stream.py` |
| 24 | `POST /api/memory/run`: 401 without a token; runs only for the caller's shipments; second run sends nothing | `test_memory_routes.py` |
| 25 | The scheduler job runs every 5 minutes, one run at a time, missed runs coalesced | `test_memory_routes.py` |

## Manual test: a real reminder email

This sends one real email. Use a contact address your Resend sender can deliver to (see Setup).

1. Start the backend and frontend, and sign in as the owner of a shipment with a `Commercial invoice`
   task whose contact can receive mail.
2. Make that task overdue (note its id and due date first, to restore them afterwards):
   ```bash
   docker exec blindspot-db-1 psql -U inbound -d inbound \
     -c "update tasks set due_at = now() - interval '1 hour' where id = <task id>;"
   ```
3. Open `http://localhost:3000/notifications` and click **Run reminders**.
   **Pass:** the status line says "1 reminder sent", **Agent activity** shows "Sent a reminder to
   <contact> about Commercial invoice for <PO>" with a **View** link, and the email arrives
   (check spam). The ask reads "We are still missing the commercial invoice for <PO>. Could you
   please send it?"
4. Click **Run reminders** again. **Pass:** "1 reminded in the last day"; no second email.
5. Check the log:
   ```bash
   docker exec blindspot-db-1 psql -U inbound -d inbound \
     -c "select status, reminder_count, last_contacted_at from tasks where id = <task id>;" \
     -c "select auto_sent, status, subject from messages_sent where task_id = <task id>;"
   ```
   **Pass:** `reminder_count = 1`, one `messages_sent` row with `auto_sent = t` and `status = sent`.
6. Escalation: make a `Booking confirmation` task (nobody assigned, auto-follow-up off) overdue the
   same way and run reminders. **Pass:** a **Needs you** line naming the reasons, and the task's
   status is `escalated`.
7. Restore the due dates, statuses and counts you changed.
