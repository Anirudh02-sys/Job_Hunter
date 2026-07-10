import os
import json
from datetime import datetime
from zoneinfo import ZoneInfo

# Allow OAuth over http://localhost for local development (oauthlib rejects http by default).
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

from dotenv import load_dotenv
from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for

import db
from classifier import classify_email
from discovery import discover_opportunities, load_discovery_config
from email_client import fetch_recent_emails, is_configured
from matcher import load_resume_text, score_opportunity
from ollama_extractor import is_ollama_available
from gmail_auth import (
    create_auth_flow,
    get_connected_email,
    has_client_config,
    is_connected,
    save_credentials,
)

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-secret-key")

db.init_db()

EASTERN = ZoneInfo("America/New_York")


def _format_eastern(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    return dt.astimezone(EASTERN).strftime("%b %d, %Y %I:%M %p %Z")


@app.route("/")
def dashboard():
    applications = db.get_all_applications()
    companies = db.group_applications_by_company(applications)
    stats = db.get_stats()
    last_sync = db.get_last_synced_at()
    stale_apps = db.get_stale_applications(days=10)
    return render_template(
        "index.html",
        applications=applications,
        companies=companies,
        stats=stats,
        stale_apps=stale_apps[:8],
        stale_count=len(stale_apps),
        configured=is_configured(),
        has_client_config=has_client_config(),
        connected_email=get_connected_email() if is_connected() else None,
        last_synced_at=_format_eastern(last_sync) if last_sync else None,
        ollama_available=is_ollama_available(),
    )


@app.route("/opportunities")
def opportunities():
    opps = db.get_opportunities()
    for opp in opps:
        for field in ("matched_skills", "skill_gaps"):
            try:
                opp[field] = json.loads(opp[field]) if opp[field] else []
            except (json.JSONDecodeError, TypeError):
                opp[field] = []
    config = load_discovery_config()
    return render_template(
        "opportunities.html",
        opportunities=opps,
        watchlist=config.get("watchlist", []),
        role_keywords=config.get("role_keywords", []),
        has_resume=load_resume_text() is not None,
    )


@app.route("/discover", methods=["POST"])
def discover():
    try:
        result = discover_opportunities()
        rows = result["opportunities"]
        for row in rows:
            scores = score_opportunity(row.get("description", ""))
            if scores:
                row.update(scores)
        inserted = db.upsert_opportunities(rows)
        msg = (
            f"Discovery: scanned {result['scanned']} openings, "
            f"{len(rows)} matched your filters, {inserted} new."
        )
        if result["errors"]:
            msg += f" Errors: {'; '.join(result['errors'][:3])}"
        flash(msg, "success" if not result["errors"] else "error")
    except Exception as e:
        flash(f"Discovery failed: {e}", "error")
    return redirect(url_for("opportunities"))


@app.route("/api/opportunities/<int:opp_id>/state", methods=["PATCH"])
def api_opportunity_state(opp_id):
    data = request.get_json(silent=True) or {}
    state = data.get("state", "")
    if not db.set_opportunity_state(opp_id, state):
        return jsonify({"error": "Invalid state or id"}), 400
    return jsonify({"ok": True, "state": state})


@app.route("/api/applications/<int:app_id>/followup")
def api_followup_draft(app_id):
    app_rec = db.get_application(app_id)
    if not app_rec:
        return jsonify({"error": "Not found"}), 404
    events = db.get_events_for_application(app_id)
    recruiter = ""
    for ev in reversed(events):
        sender = ev.get("email_from", "")
        if sender and "no-reply" not in sender.lower() and "noreply" not in sender.lower():
            recruiter = sender
            break
    role_part = f" for the {app_rec['role']} position" if app_rec.get("role") else ""
    draft = (
        f"Subject: Following up on my application{role_part}\n\n"
        f"Hi,\n\n"
        f"I hope you're doing well. I applied{role_part} at {app_rec['company']} "
        f"and wanted to check in on the status of my application. "
        f"I remain very interested in the opportunity and would be happy to share "
        f"any additional information that would be helpful.\n\n"
        f"Thank you for your time!\n\n"
        f"Best regards,\nAnirudh"
    )
    return jsonify({"draft": draft, "recruiter": recruiter, "company": app_rec["company"]})


@app.route("/api/applications/<int:app_id>")
def api_application(app_id):
    app_rec = db.get_application(app_id)
    if not app_rec:
        return jsonify({"error": "Not found"}), 404
    events = db.get_events_for_application(app_id)
    return jsonify({"application": app_rec, "events": events})


@app.route("/api/applications/<int:app_id>/role", methods=["PATCH"])
def api_update_role(app_id):
    data = request.get_json(silent=True) or {}
    role = data.get("role", "").strip()
    if not db.get_application(app_id):
        return jsonify({"error": "Not found"}), 404
    db.update_role(app_id, role)
    return jsonify({"ok": True, "role": role or None})


@app.route("/auth/login")
def auth_login():
    if not has_client_config():
        flash(
            "Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env first. "
            "See the setup steps on the dashboard.",
            "error",
        )
        return redirect(url_for("dashboard"))

    flow = create_auth_flow()
    authorization_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    session["oauth_state"] = state
    session["oauth_code_verifier"] = flow.code_verifier
    return redirect(authorization_url)


@app.route("/auth/callback")
def auth_callback():
    if not has_client_config():
        flash("Google OAuth is not configured.", "error")
        return redirect(url_for("dashboard"))

    state = session.pop("oauth_state", None)
    code_verifier = session.pop("oauth_code_verifier", None)
    if not code_verifier:
        flash("OAuth session expired. Please click Connect Gmail again.", "error")
        return redirect(url_for("dashboard"))

    flow = create_auth_flow(state=state)
    flow.code_verifier = code_verifier
    flow.fetch_token(authorization_response=request.url)

    save_credentials(flow.credentials)
    flash("Gmail connected successfully. Click Sync Emails to import your applications.", "success")
    return redirect(url_for("dashboard"))


@app.route("/sync", methods=["POST"])
def sync():
    if not is_configured():
        flash(
            "Gmail not connected. Click 'Connect Gmail' and sign in through your browser "
            "(Okta/2FA will work there).",
            "error",
        )
        return redirect(url_for("dashboard"))

    full_sync = request.form.get("full_sync") == "1"

    try:
        last_sync = db.get_last_synced_at()
        since_date = last_sync.date() if last_sync and not full_sync else None
        emails, effective_since = fetch_recent_emails(since_date=since_date, full_sync=full_sync)

        new_count = 0
        skipped = 0
        matched = 0
        duplicate_count = 0

        for email in emails:
            result = classify_email(
                subject=email["subject"],
                body=email["body"],
                sender=email["from"],
            )
            if not result.is_job_email or not result.company:
                skipped += 1
                continue

            matched += 1
            inserted = db.upsert_event(
                company=result.company,
                role=result.role,
                req_id=result.req_id,
                event_type=result.event_type,
                email_subject=email["subject"],
                email_from=email["from"],
                email_date=email["date"],
                message_id=email["message_id"],
                email_body=email.get("body", ""),
                thread_id=email.get("thread_id", ""),
            )
            if inserted:
                new_count += 1
            else:
                duplicate_count += 1

        db.set_last_synced_at()

        mode = "Full sync" if full_sync or not last_sync else "Incremental sync"
        flash(
            f"{mode} (since {effective_since.isoformat()}): scanned {len(emails)} emails, "
            f"{matched} job-related, {new_count} new saved, {duplicate_count} already in DB, "
            f"{skipped} skipped.",
            "success" if matched > 0 or len(emails) == 0 else "error",
        )
    except ValueError as e:
        flash(str(e), "error")
    except Exception as e:
        flash(f"Sync failed: {e}", "error")

    return redirect(url_for("dashboard"))


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5050"))
    app.run(debug=True, host="127.0.0.1", port=port)
