import base64
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

load_dotenv()

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
TOKEN_PATH = Path(__file__).resolve().parent / "token.json"
REDIRECT_URI = os.getenv("OAUTH_REDIRECT_URI", "http://localhost:5050/auth/callback")


def _get_client_id() -> str:
    return os.getenv("GOOGLE_CLIENT_ID") or os.getenv("CLIENT_ID") or ""


def _get_client_secret() -> str:
    return os.getenv("GOOGLE_CLIENT_SECRET") or os.getenv("CLIENT_SECRET") or ""


def has_client_config() -> bool:
    return bool(_get_client_id() and _get_client_secret())


def _client_config() -> dict:
    return {
        "web": {
            "client_id": _get_client_id(),
            "client_secret": _get_client_secret(),
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [REDIRECT_URI],
        }
    }


def create_auth_flow(state: Optional[str] = None) -> Flow:
    if not has_client_config():
        raise ValueError("GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET must be set in .env")
    return Flow.from_client_config(
        _client_config(),
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
        state=state,
    )


def load_credentials() -> Optional[Credentials]:
    if not TOKEN_PATH.exists():
        return None

    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        save_credentials(creds)

    if creds and creds.valid:
        return creds
    return None


def save_credentials(creds: Credentials) -> None:
    TOKEN_PATH.write_text(creds.to_json())


def is_connected() -> bool:
    return load_credentials() is not None


def get_gmail_service():
    creds = load_credentials()
    if not creds:
        raise ValueError("Gmail not connected. Click 'Connect Gmail' on the dashboard.")
    return build("gmail", "v1", credentials=creds)


def get_connected_email() -> Optional[str]:
    try:
        profile = get_gmail_service().users().getProfile(userId="me").execute()
        return profile.get("emailAddress")
    except Exception:
        return None
