# Job Application Tracker

A local web dashboard that tracks job applications by scanning your Gmail for confirmation, rejection, and interview emails.

Works with **Google Workspace accounts that use Okta** (e.g. @umich.edu) via browser OAuth — no app passwords needed.

## Setup

### 1. Google Cloud OAuth (one-time, ~5 min)

1. Go to [Google Cloud Console → Credentials](https://console.cloud.google.com/apis/credentials)
2. Create a project (or pick an existing one)
3. Enable the **Gmail API** (APIs & Services → Library → search "Gmail API")
4. Configure **OAuth consent screen** (External is fine for personal use; add your email as a test user)
5. Create **OAuth client ID** → Application type: **Web application**
6. Add authorized redirect URI: `http://localhost:5050/auth/callback`
7. Copy the Client ID and Client Secret

### 2. Install & configure

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET
```

### 3. Run

```bash
python app.py
```

Open http://localhost:5050 → click **Connect Gmail** → sign in with your @umich.edu account → complete Okta Verify in the browser → click **Sync Emails**.

> Note: We use port **5050**, not 5000. On macOS, port 5000 is occupied by the AirPlay Receiver, which returns a blank/403 page.

## Opportunities (role discovery + fit scoring)

The **Opportunities** page (link in the dashboard header) discovers open US roles from public ATS APIs (Greenhouse, Lever, Ashby) — no LinkedIn scraping, no ToS risk.

1. Edit `discovery_config.json`: set your `role_keywords` and company `watchlist`.
2. Save your resume as plain text to `resume.txt` (gitignored; used locally for fit scoring).
3. Click **Discover Roles** — each match gets a fit score, matched skills, and skill gaps.
4. Mark roles Save / Applied / Hide.

The dashboard also shows a **"Needs a follow-up"** panel for applications with no email activity in 10+ days, with one-click copyable follow-up drafts.

## How it works

- OAuth opens Google's login in your browser (Okta/2FA works normally there)
- A refresh token is saved locally in `token.json` (gitignored)
- Sync scans the last 90 days of Gmail via the Gmail API
- Emails are classified as Applied / Interview / Rejected / Offer
- Applications are grouped by company on the dashboard

## Status precedence

Offer > Rejected > Interview > Applied
