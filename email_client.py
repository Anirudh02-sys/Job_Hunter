import base64
import os
import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from typing import List, Optional, Tuple

from dotenv import load_dotenv

from gmail_auth import get_gmail_service, is_connected

load_dotenv()

# Gmail search query to narrow results to job-related emails only.
# This makes sync 10-50x faster than fetching every inbox email.
JOB_SEARCH_QUERIES = [
    "from:greenhouse.io",
    "from:lever.co",
    "from:myworkday.com",
    "from:ashbyhq.com",
    "from:icims.com",
    "from:smartrecruiters.com",
    "from:jobvite.com",
    "from:bamboohr.com",
    "from:taleo.net",
    "from:eightfold.ai",
    "from:apple.com",
    "from:email.apple.com",
    "from:linkedin.com subject:(application OR applied OR interview OR position)",
    "from:indeed.com subject:(application OR applied OR interview)",
    "subject:(application received OR application confirmation)",
    "subject:(thank you for applying)",
    "subject:(thanks for your interest)",
    "subject:(we received your application)",
    "subject:(received your resume)",
    "subject:(interview OR phone screen OR coding challenge OR technical screen)",
    "subject:(unfortunately OR regret to inform OR not moving forward OR position has been filled)",
    "subject:(pleased to offer OR offer letter OR excited to offer)",
    "subject:(next steps) from:(careers OR recruiting OR talent OR jobs OR hiring)",
    "subject:(your application) from:(careers OR recruiting OR talent OR jobs OR noreply OR no-reply)",
    "from:(recruiting OR careers OR talent) subject:(thank OR received OR application OR resume)",
]


def _strip_html(html: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _header_value(headers: List[dict], name: str) -> str:
    for header in headers:
        if header.get("name", "").lower() == name.lower():
            return header.get("value", "")
    return ""


def _decode_part_data(data: str) -> str:
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")


def _extract_body(payload: dict) -> str:
    mime_type = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data")

    if mime_type == "text/plain" and body_data:
        return _decode_part_data(body_data)
    if mime_type == "text/html" and body_data:
        return _strip_html(_decode_part_data(body_data))

    parts = payload.get("parts", [])
    plain_text = ""
    html_text = ""

    for part in parts:
        part_type = part.get("mimeType", "")
        if part_type == "text/plain":
            plain_text = _extract_body(part) or plain_text
        elif part_type == "text/html":
            html_text = _extract_body(part) or html_text
        elif part.get("parts"):
            nested = _extract_body(part)
            if nested:
                return nested

    return plain_text or html_text


def fetch_recent_emails(since_date: Optional[date] = None, full_sync: bool = False) -> Tuple[List[dict], date]:
    """Fetch job-related emails since *since_date* (or LOOKBACK_DAYS on full sync).

    Returns (emails, effective_since_date).
    """
    if not is_connected():
        raise ValueError(
            "Gmail not connected. Click 'Connect Gmail' on the dashboard and sign in "
            "(you can complete Okta/2FA in the browser)."
        )

    lookback_days = int(os.getenv("LOOKBACK_DAYS", "90"))
    if full_sync or since_date is None:
        effective_since = date.today() - timedelta(days=lookback_days)
    else:
        # 1-day buffer so same-day emails aren't missed (Gmail after: is date-only)
        effective_since = since_date - timedelta(days=1)

    date_filter = f"after:{effective_since.strftime('%Y/%m/%d')}"

    # Combine targeted job queries with OR, then AND with the date filter
    combined_job_query = " OR ".join(f"({q})" for q in JOB_SEARCH_QUERIES)
    query = f"({combined_job_query}) {date_filter}"

    service = get_gmail_service()
    emails = []
    seen_ids = set()
    page_token = None

    while True:
        response = (
            service.users()
            .messages()
            .list(userId="me", q=query, pageToken=page_token, maxResults=100)
            .execute()
        )

        for meta in response.get("messages", []):
            msg_id = meta["id"]
            if msg_id in seen_ids:
                continue
            seen_ids.add(msg_id)

            msg = (
                service.users()
                .messages()
                .get(userId="me", id=msg_id, format="full")
                .execute()
            )
            headers = msg.get("payload", {}).get("headers", [])
            subject = _header_value(headers, "Subject")
            sender = _header_value(headers, "From")
            date_header = _header_value(headers, "Date")

            try:
                email_date = parsedate_to_datetime(date_header).isoformat()
            except Exception:
                email_date = ""

            emails.append(
                {
                    "message_id": msg_id,
                    "subject": subject,
                    "from": sender,
                    "date": email_date,
                    "body": _extract_body(msg.get("payload", {})),
                }
            )

        page_token = response.get("nextPageToken")
        if not page_token:
            break

    return emails, effective_since


def is_configured() -> bool:
    return is_connected()
