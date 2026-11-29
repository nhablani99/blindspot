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
   Postgres listens on **port 5433** (5432 is left for a Homebrew Postgres). The image is
   `pgvector/pgvector:pg17-trixie` (Postgres 17 with pgvector, for the assistant's email search).
   If your container was created from the old `postgres:17` image, run `docker compose up -d` again
   to recreate it; your data stays in the `pgdata` volume.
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
| 2 | Sign in, correct credentials → home (`/`) | `frontend/e2e/auth.spec.ts` |
| 3 | Wrong password → error, stays on sign-in | `frontend/e2e/auth.spec.ts` |
| 4 | Google sign-in → home (`/`) | **Manual**, below |
| 5 | `/dashboard` signed out → `/sign-in` | `frontend/e2e/auth.spec.ts` |
| 6 | Sign in after that redirect → `/dashboard` | `frontend/e2e/auth.spec.ts` |
| 7 | Sign out → `/dashboard` → `/sign-in` | `frontend/e2e/auth.spec.ts` |
| 8 | `/api/me` without token → 401 | `backend/tests/test_me.py` |
| 9 | `/api/me` with valid token → user id | `backend/tests/test_me.py` (locally signed token; tokens minted through Clerk's backend API carry no `azp`, so `require_user` rightly rejects them) |
| 10 | No `.env` files or Clerk secret keys in git (tracked files and full history) | `backend/tests/test_no_secrets.py` |

## Manual test 4: Google sign-in

Google blocks automated browsers, so this one is checked by hand.

1. Open a private window and go to `http://localhost:3001/sign-in`.
2. Click **Continue with Google** and pick a Google account that is allowed to sign in.
3. **Pass:** you land on the home page, `http://localhost:3001/`, and the account menu shows that Google account.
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
3. Open `http://localhost:3001/notifications` and click **Run reminders**.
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

# Testing the assistant (chat and email search)

The assistant (`backend/app/assistant/`) answers questions from read-only tools scoped to the signed-in
user, streams its reply, takes questions by voice and reads replies aloud. `search_emails` runs the
pipeline in `app/assistant/search.py` over `email_chunks` (each email's cleaned body, and ~400-word
slices of its attachments):

1. **Keyword:** Postgres full-text search (stemmed English), plus an `ILIKE` fallback so partial IDs
   match ("7734512" finds MSKU7734512).
2. **Semantic:** the query embedded by Voyage (`voyage-4`), nearest chunks through an HNSW index with
   pgvector's iterative scan, kept when within 0.08 of the closest match and never past 0.72.
3. **Merged:** one hit per email, combined by reciprocal rank fusion (k=60).
4. **Reranked (optional):** Voyage `rerank-3`, when `RERANK_ENABLED` is on.
5. **Results:** the top 5, with sender, date and the matching text.

## Setup

The automated tests need only the Docker database. Claude is a scripted fake chat model, ElevenLabs and
Voyage are mocked transports or fakes, so no keys are used and nothing leaves the machine. The test
setup hides `VOYAGE_API_KEY` from the app even when `backend/.env` has it, so no test calls Voyage by
accident.

For the live test and real use, `backend/.env` also needs:

- `ANTHROPIC_API_KEY` for answers, and `ELEVENLABS_API_KEY` for the mic and Read aloud.
- `VOYAGE_API_KEY` for semantic search. Without it, search is keyword-only and says so. A key whose
  account has no payment method is limited to **3 requests and 10K tokens a minute**. Every email
  intake reads, every assistant search, every rerank and every live test run counts against that.
  Over the limit, intake still writes chunks (vectors stay empty) and search falls back to keywords.
- `RERANK_ENABLED=true` (optional, off by default) reranks results with `rerank-3`. It is a second
  request per search, so leave it off on the free tier.
- `SEARCH_DEBUG_ENABLED=true` (optional, off by default; keep off in production) turns on
  `GET /api/search/debug` and the `/search-debug` page.

Emails read before chunking existed, or before the key was set, need the backfill. It writes missing
chunks (no key needed) and embeds missing vectors in batches, one request for up to 100 chunks:

```bash
cd backend && ./venv/bin/python -m app.assistant.indexing
```

## Run

```bash
cd backend && ./venv/bin/pytest -v tests/test_assistant_*.py tests/test_embeddings.py tests/test_models_chunks.py tests/test_chunking.py tests/test_search_debug.py   # 126 tests

# Live: real Voyage embeddings, two requests (skipped unless asked for, and in CI)
cd backend && VOYAGE_LIVE=1 ./venv/bin/pytest -v tests/test_assistant_search_live.py
```

## What is covered

| # | Scenario | Where |
|---|---|---|
| 26 | Each tool returns the user's data only, including when the model passes another user's shipment id; filters and bad arguments | `backend/tests/test_assistant_tools.py` |
| 27 | No tool takes a user id; it comes from the agent's runtime context, and a model that passes one cannot widen what it reads | `test_assistant_tools.py`, `test_assistant_graph.py` |
| 28 | End to end: "Which shipments are at risk?" calls `list_shipments`, reads only this user's data, and saves the exchange on the conversation's thread; follow-ups see history; conversations are separate | `test_assistant_graph.py` |
| 29 | `POST /api/assistant/chat`: 401 without a token; streams `conversation`, `tool`, `token`, `done` in order; 404 on another user's conversation; 422 for an empty or over-long question; 503 without an Anthropic key; model failures and endless tool calls end with an `error` event | `test_assistant_routes.py` |
| 30 | Mic: audio becomes text; 415 not audio, 422 empty, 413 too large, 502 ElevenLabs failure, 503 without a key; the ElevenLabs request shape | `test_assistant_routes.py` |
| 31 | Read aloud speaks only a saved reply (never browser text), cached on replay; unknown, user and other users' messages are refused | `test_assistant_routes.py` |
| 32 | `email_chunks`: optional vector, generated full-text column (stemming, whole identifiers), cascades with its email and attachment, HNSW and GIN indexes exist; emails and attachments have no vector column | `test_models_chunks.py` |
| 33 | Voyage clients: embedding and rerank request shapes, results in input order, every failure is an `EmbeddingError` or `RerankError` | `test_embeddings.py` |
| 34 | Cleaning drops quoted threads (Gmail, Apple, Outlook, wrapped headers), `>` lines, the `-- ` signature, phone footers and closing signature blocks, but keeps text after a mid-message sign-off; chunks are at most 400 words and overlap by 50 | `test_chunking.py` |
| 35 | Intake writes chunks for each email and attachment and embeds them; without an embedder or with Voyage failing, chunks are still written (keyword search works) and intake succeeds; re-indexing fills only missing vectors, never duplicates | `test_assistant_indexing.py` |
| 36 | Backfill chunks emails that have none, then embeds missing vectors in capped batches; works without a key; a failed batch is skipped and counted | `test_assistant_indexing.py` |
| 37 | Search acceptance: "problem at the port" finds "terminal congestion" (semantic); "MSKU7734512" finds the exact container email (keyword); one user never sees another's mail, by any route | `test_assistant_search.py` |
| 38 | Search details: word forms match, partial IDs and PO numbers match, odd punctuation never fails, quoted replies are not searched, an email found both ways is one `both` result ranked first, unrelated mail is not a match, attachment matches name the attachment, one long attachment is one result, at most five results | `test_assistant_search.py` |
| 39 | The HNSW search finds this user's match behind 80 nearer chunks of another user (iterative scan) | `test_assistant_search.py` |
| 40 | Reranking reorders the merged results; a failure keeps the merged order; it is off unless `RERANK_ENABLED` and a key are set; never called with no candidates | `test_assistant_search.py`, `test_assistant_indexing.py` |
| 41 | `GET /api/search/debug`: 401 without a token, 404 unless `SEARCH_DEBUG_ENABLED`; shows each stage with ranks and scores, the rerank stage when on, Voyage being unavailable, and no other user's mail; 422 for a bad query | `test_search_debug.py` |
| 42 | The chat route gives the tools its embedder, so a question in other words finds the email | `test_assistant_routes.py` |
| 43 | **Live:** with real `voyage-4` embeddings, "problem at the port" ranks the terminal congestion email first and keeps unrelated mail out | `test_assistant_search_live.py` (`VOYAGE_LIVE=1`) |
| 44 | The mock inbox includes the demo email: terminal congestion delays the berth for MSKU7731026 / PO-1042, and it never says "port" (so the search demo is purely by meaning) | `test_seed_inbox.py` |

## The semantic cut-off

A semantic match must be within `SEMANTIC_MARGIN` (0.08) of the closest match for that query, and never
past the `SEMANTIC_MAX_DISTANCE` ceiling (0.72), both in `app/assistant/search.py`. The page at
`/search-debug` shows the limit each query used.

Why relative: cosine distances depend on how specific the question is. Measured with `voyage-4` on real
forwarder mail, a sharp question ("when is the cargo ready?") found its email at 0.47 with unrelated mail
from 0.58, while a vague one ("problem at the port") found its best answer only at 0.69. Over 8 questions:

| Rule | Right emails missed | Unrelated emails let in |
|---|---|---|
| Fixed 0.62 (the first version) | 2 | 4 |
| Fixed 0.71 | 0 | about 14 |
| Within 0.08 of the closest, never past 0.72 | 1 | 0 |

These numbers come from a small inbox (12 chunks), so treat them as a starting point. If you change the
Voyage model, or search starts missing obvious answers or showing unrelated mail, re-measure: run
`VOYAGE_LIVE=1 ./venv/bin/pytest tests/test_assistant_search_live.py`, and compare the distances
`/search-debug` shows for a handful of real questions. The reranker only reorders what passed the
cut-off; its scores are not a threshold (Voyage does not document them as comparable across queries).

## Demo data

The mock inbox (`app/seed_inbox.py`) includes one email written for the search demo, from
`ops@harbor-forwarding.example`, received Nov 22:

> **LBCT congestion: MSC Aurora berth delayed (MSKU7731026)**: heavy congestion at the Long Beach container
> terminal; MSC Aurora, carrying MSKU7731026 (PO-1042), now berths Nov 28 instead of Nov 24.

It continues the seeded story (that container was rolled onto MSC Aurora) and never says "port", so
"problem at the port" can only find it by meaning. With real `voyage-4` vectors it ranks first as a
semantic-only match (distance 0.646), followed by "rolled to next vessel" (0.703); the freight newsletter
(0.724) stays out. An inbox with other mail can show more matches between them (one with a
"delayed at Busan" email showed it at 0.687). It is also a real ETA change, so intake turns it into a
delay notification.

To set it up for your Clerk user (safe to run again: emails already present are skipped). The emails
are about PO-1042, so the user needs a **PO-1042** shipment first, or intake leaves them all unlinked:
create it through **New order** (for example "PO-1042 to Yantian Cookware Co., Ltd. 2,000 units
DO-5QT-RED Dutch oven 5qt red. Cargo ready 2026-11-01.").

```bash
cd backend
./venv/bin/python -m app.seed_inbox --user-id <your clerk user id>   # adds it, unprocessed
./venv/bin/python -m app.assistant.indexing                          # indexes it now (one Voyage request)
```

Indexing it this way makes it searchable straight away while it stays **unprocessed**, so clicking
**Check inbox** on Notifications during the demo still has intake read it live and raise the Nov 28
delay notification.

## Manual test

1. With all three keys set, the demo data above set up, open `/dashboard`, click **Ask** and ask
   "Was there a problem at the port?". **Pass:** the lookup line shows "Searching email", and the answer
   is about the Long Beach terminal congestion, citing `ops@harbor-forwarding.example` and Nov 22.
2. Ask "Which shipments are at risk?". **Pass:** the answer matches the risk shown on the shipment cards,
   with no numbers that `get_impact` did not return.
3. Click the mic, ask a question aloud, then stop. **Pass:** the text appears in the input for review and
   nothing is sent until you press send.
4. Click **Read aloud** on a reply. **Pass:** the reply is spoken; clicking again stops it.
5. With `SEARCH_DEBUG_ENABLED=true`, open `/search-debug` and search "problem at the port". **Pass:**
   "LBCT congestion: MSC Aurora berth delayed" is first under Meaning (distance about 0.65) and absent
   from Keyword, then first in Merged and in "Sent to the assistant"; hovering it highlights it in every
   column. Search "MSKU7731026": **Pass:** the emails naming that container appear under Keyword.
6. On Notifications, click **Check inbox**. **Pass:** a notification for the congestion email appears,
   with the new ETA of Nov 28.
