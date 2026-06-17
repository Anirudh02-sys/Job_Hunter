# Solutions Log

A running record of issues encountered while building the Job Application Tracker and how each was resolved.

---

## 1. Blank screen at `http://localhost:5000`

**Symptom:** Browser showed a blank page (or 403) at `localhost:5000`, even though Flask reported it was running.

**Root cause:** On macOS (Monterey and later), the **AirPlay Receiver** system service listens on port **5000** over IPv6 (`::1`). When the browser opens `localhost:5000`, it resolves `localhost` to `::1` first and hits AirPlay instead of Flask. Confirmed by testing:

- `curl http://127.0.0.1:5000/` → HTTP 200 (full page, Flask)
- `curl --ipv6 http://localhost:5000/` → HTTP 403 (AirPlay Receiver)

**Fix:** Moved the app off port 5000 to **5050**.

- `app.py` now reads `PORT` from env (default `5050`) and binds `127.0.0.1`.
- `OAUTH_REDIRECT_URI`, `.env.example`, README, and the in-app setup banner all reference `5050`.

Alternative (not used): disable AirPlay Receiver in System Settings → General → AirDrop & Handoff.

---

## 2. Gmail IMAP login failed: `[AUTHENTICATIONFAILED] Invalid credentials`

**Symptom:** Sync failed with `MailboxLoginError` / "Invalid credentials" even with a correct-looking password.

**Root cause:** The account `anikrish@umich.edu` is a **Google Workspace account behind U-M Okta SSO**. As of Feb 25, 2026, U-M uses Okta + Okta Verify for sign-in. Google Workspace blocks basic-auth (password/app-password) IMAP for these accounts and recommends only Google-supported clients/OAuth. Okta MFA cannot be satisfied by a stored IMAP password.

**Fix:** Replaced IMAP entirely with **Gmail OAuth 2.0** (browser-based):

- New `gmail_auth.py` handles the OAuth flow and token storage (`token.json`).
- `email_client.py` now reads mail via the Gmail API instead of IMAP.
- New routes `/auth/login` and `/auth/callback` in `app.py`.
- When the user clicks **Connect Gmail**, Google redirects to U-M's Okta sign-in; the user completes Okta Verify in the browser, and Google returns a token. No custom Okta integration is required — the browser OAuth handshake handles it.

Reference: U-M ITS, "Sign In to U-M Google" — U-M Google uses Okta SSO and recommends Google-supported clients.

---

## 3. Empty dashboard / nothing showing

**Symptom:** Dashboard loaded but showed no applications, and Sync appeared to do nothing.

**Root causes (two):**
1. `.env` was empty, so no credentials were loaded and sync silently failed.
2. Originally the page was reachable only at the AirPlay-blocked port (see Issue 1).

**Fixes:**
- Added an in-app **setup banner** that appears until Gmail is connected, with step-by-step instructions.
- `/sync` now returns clear flash messages (configured vs not, counts of scanned/matched/saved emails).
- Sync button is disabled until Gmail is connected.
- Port fix (Issue 1) makes the page reliably reachable.

---

## 4. `TypeError: unsupported operand type(s) for |` on startup

**Symptom:** App crashed importing `db.py` / `classifier.py`.

**Root cause:** The local interpreter is **Python 3.9**, which does not support `X | None` type-union syntax (added in 3.10).

**Fix:** Replaced all `str | None` style annotations with `Optional[...]` / `List[...]` / `Tuple[...]` from `typing` in `db.py`, `classifier.py`, and `email_client.py`.

---

## 5. Weak email detection (few/no matches) + misclassification

**Symptom:** Many real job emails were not classified, or confirmations tagged as "interview".

**Root causes:**
- `"next steps"` appearing in confirmation email bodies triggered `interview` instead of `applied`.
- The `applied` keyword check ran after `interview` in priority order.
- Company extraction relied on sender name (`No-Reply`) instead of parsing the subject.
- `noreply@mail.amazon.jobs` → extracted as "Noreply" not "Amazon".
- Workday emails (`qualcomm@myworkday.com`) had the company in the sender local part.
- 90 days of all-email fetch was too slow (thousands of irrelevant emails).

**Fixes (final version):**
- **Priority reorder**: Rejection keywords are checked first (full body); then `applied` keywords (subject-only). This prevents body content like "next steps" from overriding a clear subject confirmation.
- **Gmail API targeted queries**: Instead of fetching all emails, uses OR-combined queries targeting ATS domains, job-related subjects, and known senders. Reduced fetch from 5000+ to ~176 relevant emails.
- **Company extraction** (6-strategy cascade):
  1. Parse from subject: "applying to X", "application to X", "sent to X"
  2. Named sender before `<` brackets (skip generic names like "No-Reply")
  3. Subject pattern "X Application Update"
  4. Workday: local part of `@myworkday.com` is the company
  5. Domain name fallback (skip generic domains)
  6. Subdomain parts (e.g. `mail.amazon.jobs` → "Amazon")
- **Role extraction**: Parses from Workday pipe-separated subjects (`| R1234 Data Scientist`) and explicit "for <role>" patterns. Filters out false matches containing "applying", "thank you", etc.
- **Deduplication**: Events without a role merge into the first existing record for that company.

---

## 6. `InsecureTransportError: OAuth 2 MUST utilize https`

**Symptom:** After signing in, the `/auth/callback` route crashed with `oauthlib ... InsecureTransportError`.

**Root cause:** `oauthlib` refuses to complete an OAuth token exchange over plain HTTP. Local dev runs on `http://localhost:5050`, not HTTPS. This is **not** a reason to deploy — it only needs a local opt-out.

**Fix:** Persist PKCE `code_verifier` in the Flask session at `/auth/login` and restore it on the same `Flow` in `/auth/callback` before `fetch_token()`.

---

## 7. Apple / corporate recruiting emails missed

**Symptom:** Apple confirmation ("Thanks for your interest in Apple" / "received your resume for the following role") was not synced.

**Root causes:**
- Gmail search queries did not include `apple.com` / `email.apple.com` or "thanks for your interest" subjects.
- Classifier only matched "thank you for applying" in subject, not body phrases like "received your resume".
- Role lives in body (`following role: Software Engineer...`), not subject.
- Bug: rejection pre-check used `RULES[1]` after adding body-applied rules at index 0, so applied subject keywords were treated as rejection signals.

**Fixes:**
- Added Gmail queries for Apple domains, "thanks for your interest", "received your resume", and recruiting senders.
- Body-first applied keywords; Apple role extraction from `following role:` pattern.
- Rejection keyword lookup by status name instead of hard-coded index.

---

## 8. Incremental sync (last synced date)

**Symptom:** Every sync re-scanned 90 days of Gmail (~176 emails). DB deduped by `message_id` but API calls were wasteful.

**Fix:**
- `sync_metadata` table stores `last_synced_at`.
- **Sync New** fetches only since last sync (minus 1-day buffer for Gmail date granularity).
- **Full Resync** re-runs 90-day lookback (first sync or manual refresh).
- Dashboard shows last sync time; flash message reports scanned / new / duplicate counts.

---

## Quick reference

| Issue | Fix |
|-------|-----|
| Blank page on `localhost:5000` | Use port **5050** (macOS AirPlay owns 5000) |
| IMAP "invalid credentials" | Switched to Gmail **OAuth** (Okta handled in browser) |
| Empty dashboard | Setup banner + clear flash messages + port fix |
| `|` TypeError | Use `typing.Optional` (Python 3.9) |
| Few email matches | Broader keywords + sender heuristics |
| OAuth vars not detected | `.env` must use `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` (aliases `CLIENT_ID` / `CLIENT_SECRET` also work) |
| `InsecureTransportError` on callback | Set `OAUTHLIB_INSECURE_TRANSPORT=1` for local http (done automatically in `app.py`) |
