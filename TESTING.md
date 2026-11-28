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

## Run

```bash
# Backend: /api/me + no-secrets checks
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
| 9 | `/api/me` with valid token → user id | `backend/tests/test_me.py` |
| 10 | No `.env` files or Clerk secret keys in git (tracked files and full history) | `backend/tests/test_no_secrets.py` |

## Manual test 4: Google sign-in

Google blocks automated browsers, so this one is checked by hand.

1. Open a private window and go to `http://localhost:3000/sign-in`.
2. Click **Continue with Google** and pick a Google account that is allowed to sign in.
3. **Pass:** you land on `http://localhost:3000/dashboard` and the account menu shows that Google account.
4. Sign out from the account menu. **Pass:** you are back on `/sign-in`.
5. If sign-in is restricted in Clerk, also try an account that is *not* allowed.
   **Pass:** Clerk refuses it and you stay on `/sign-in`.
