"""Optional local LLM extraction via Ollama (runs on-device, no email leaves machine)."""

import json
import os
import re
from typing import Optional

try:
    import requests
except ImportError:
    requests = None

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "phi3")
OLLAMA_ENABLED = os.getenv("USE_OLLAMA", "1").lower() in ("1", "true", "yes")
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "30"))


def is_ollama_available() -> bool:
    if not OLLAMA_ENABLED or requests is None:
        return False
    try:
        resp = requests.get(f"{OLLAMA_URL}/api/tags", timeout=2)
        return resp.status_code == 200
    except requests.RequestException:
        return False


def extract_job_details(subject: str, body: str, sender: str) -> Optional[dict]:
    """Extract company, role, req_id from email text. Returns None if Ollama unavailable."""
    if not is_ollama_available():
        return None

    text = f"Subject: {subject}\nFrom: {sender}\n\n{(body or '')[:4000]}"
    prompt = (
        "Extract job application details from this recruiting email.\n"
        'Return ONLY valid JSON with keys: "company", "role", "req_id".\n'
        "Use null for unknown fields. req_id is a requisition/job ID like R12345 or 200654501.\n"
        "Do not include explanation text.\n\n"
        f"Email:\n{text}"
    )

    try:
        resp = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "format": "json",
                "stream": False,
            },
            timeout=OLLAMA_TIMEOUT,
        )
        resp.raise_for_status()
        raw = resp.json().get("response", "")
        data = json.loads(raw)
        return {
            "company": _clean_str(data.get("company")),
            "role": _clean_str(data.get("role")),
            "req_id": _clean_req_id(data.get("req_id")),
        }
    except (requests.RequestException, json.JSONDecodeError, KeyError, TypeError):
        return None


def _clean_str(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("null", "none", "unknown", "n/a"):
        return None
    return text


def _clean_req_id(value) -> Optional[str]:
    text = _clean_str(value)
    if not text:
        return None
    match = re.search(r"(?:R\d{4,}|\d{6,})", text, re.IGNORECASE)
    return match.group(0).upper() if match else text
