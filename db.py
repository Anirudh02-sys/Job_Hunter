import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

DB_PATH = str(Path(__file__).resolve().parent / "jobs.db")

STATUS_PRECEDENCE = {
    "applied": 1,
    "interview": 2,
    "rejected": 3,
    "offer": 4,
}


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company TEXT NOT NULL,
                role TEXT,
                status TEXT NOT NULL DEFAULT 'applied',
                last_event_date TEXT,
                first_seen TEXT NOT NULL,
                UNIQUE(company, role)
            );

            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                application_id INTEGER NOT NULL,
                type TEXT NOT NULL,
                email_subject TEXT,
                email_from TEXT,
                email_date TEXT,
                email_body TEXT,
                message_id TEXT UNIQUE,
                FOREIGN KEY (application_id) REFERENCES applications(id)
            );

            CREATE TABLE IF NOT EXISTS sync_metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        # Migrate existing DBs
        cols = {row[1] for row in conn.execute("PRAGMA table_info(events)").fetchall()}
        if "email_body" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN email_body TEXT")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sync_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )


def _normalize_key(company: str, role: Optional[str]) -> Tuple[str, Optional[str]]:
    return company.strip().lower(), (role.strip() if role else None)


def _compute_status(event_types: List[str]) -> str:
    if not event_types:
        return "applied"
    return max(event_types, key=lambda t: STATUS_PRECEDENCE.get(t, 0))


def upsert_event(
    company: str,
    role: Optional[str],
    event_type: str,
    email_subject: str,
    email_from: str,
    email_date: str,
    message_id: str,
    email_body: str = "",
) -> bool:
    """Insert event if message_id is new. Returns True if inserted."""
    company_key, role_key = _normalize_key(company, role)
    now = datetime.utcnow().isoformat()

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM events WHERE message_id = ?", (message_id,)
        ).fetchone()
        if existing:
            return False

        if role_key:
            app = conn.execute(
                "SELECT id FROM applications WHERE lower(company) = ? AND lower(role) = ?",
                (company_key, role_key.lower()),
            ).fetchone()
        else:
            # No role: match any existing record for this company
            app = conn.execute(
                "SELECT id FROM applications WHERE lower(company) = ? ORDER BY id LIMIT 1",
                (company_key,),
            ).fetchone()

        if app:
            app_id = app["id"]
        else:
            cursor = conn.execute(
                """
                INSERT INTO applications (company, role, status, last_event_date, first_seen)
                VALUES (?, ?, ?, ?, ?)
                """,
                (company.strip(), role, event_type, email_date, now),
            )
            app_id = cursor.lastrowid

        conn.execute(
            """
            INSERT INTO events (application_id, type, email_subject, email_from, email_date, email_body, message_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (app_id, event_type, email_subject, email_from, email_date, email_body[:2000], message_id),
        )

        # Backfill role on application if we learned one later
        if role_key:
            conn.execute(
                "UPDATE applications SET role = ? WHERE id = ? AND (role IS NULL OR role = '')",
                (role, app_id),
            )

        event_types = [
            row["type"]
            for row in conn.execute(
                "SELECT type FROM events WHERE application_id = ?", (app_id,)
            ).fetchall()
        ]
        status = _compute_status(event_types)
        latest_date = conn.execute(
            "SELECT MAX(email_date) AS d FROM events WHERE application_id = ?",
            (app_id,),
        ).fetchone()["d"]

        conn.execute(
            """
            UPDATE applications SET status = ?, last_event_date = ?
            WHERE id = ?
            """,
            (status, latest_date, app_id),
        )
        return True


def get_all_applications() -> List[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.company, a.role, a.status, a.last_event_date, a.first_seen,
                   COUNT(e.id) as event_count,
                   MIN(e.email_date) as first_event_date,
                   (SELECT email_subject FROM events
                    WHERE application_id = a.id
                    ORDER BY email_date DESC LIMIT 1) as latest_subject
            FROM applications a
            LEFT JOIN events e ON e.application_id = a.id
            GROUP BY a.id
            ORDER BY a.last_event_date DESC NULLS LAST, a.first_seen DESC
            """
        ).fetchall()
        result = []
        for row in rows:
            app = dict(row)
            app["display_role"] = app["role"] or _role_from_subject(app.get("latest_subject") or "")
            result.append(app)
        return result


def _role_from_subject(subject: str) -> Optional[str]:
    """Extract a readable role hint from email subject when role field is empty."""
    if not subject:
        return None
    import re
    patterns = [
        r"application for\s+(.+?)(?:\s+at\s+|\s+opportunity|\s*$)",
        r"applying to .+?\((.+?)\)",
        r"\|\s*(?:R\d+\s+)?(.+?)(?:\s+role)?\s*$",
        r"for\s+(.+?)\s+at\s+",
        r"Your .+ Application:\s*(.+?)\s*$",
    ]
    for pattern in patterns:
        m = re.search(pattern, subject, re.IGNORECASE)
        if m:
            role = m.group(1).strip().strip("-–|:")
            if 4 < len(role) < 80:
                skip = ("applying", "thank you", "your application", "interest")
                if not any(s in role.lower() for s in skip):
                    return role
    return None


def get_events_for_application(app_id: int) -> List[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, type, email_subject, email_from, email_date, email_body, message_id
            FROM events
            WHERE application_id = ?
            ORDER BY email_date ASC
            """,
            (app_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def get_application(app_id: int) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, company, role, status, last_event_date, first_seen FROM applications WHERE id = ?",
            (app_id,),
        ).fetchone()
        return dict(row) if row else None


def update_role(app_id: int, role: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE applications SET role = ? WHERE id = ?",
            (role.strip() or None, app_id),
        )
        return cur.rowcount > 0


def get_stats() -> dict:
    apps = get_all_applications()
    return {
        "total": len(apps),
        "applied": sum(1 for a in apps if a["status"] == "applied"),
        "interview": sum(1 for a in apps if a["status"] == "interview"),
        "rejected": sum(1 for a in apps if a["status"] == "rejected"),
        "offer": sum(1 for a in apps if a["status"] == "offer"),
    }


def get_last_synced_at() -> Optional[datetime]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value FROM sync_metadata WHERE key = 'last_synced_at'"
        ).fetchone()
        if not row:
            return None
        try:
            return datetime.fromisoformat(row["value"])
        except ValueError:
            return None


def set_last_synced_at(when: Optional[datetime] = None) -> None:
    when = when or datetime.utcnow()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sync_metadata (key, value) VALUES ('last_synced_at', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (when.isoformat(),),
        )


def count_events() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
