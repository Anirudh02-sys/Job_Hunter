import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

DB_PATH = str(Path(__file__).resolve().parent / "jobs.db")

STATUS_PRECEDENCE = {
    "pending_review": 0,
    "applied": 1,
    "interview": 2,
    "rejected": 3,
    "offer": 4,
}

ACTIVE_STATUSES = ("applied", "interview", "pending_review", "offer")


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
                req_id TEXT,
                application_key TEXT UNIQUE,
                status TEXT NOT NULL DEFAULT 'applied',
                pending_review INTEGER NOT NULL DEFAULT 0,
                last_event_date TEXT,
                first_seen TEXT NOT NULL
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
                thread_id TEXT,
                FOREIGN KEY (application_id) REFERENCES applications(id)
            );

            CREATE TABLE IF NOT EXISTS sync_metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS opportunities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_id TEXT UNIQUE,
                company TEXT NOT NULL,
                title TEXT NOT NULL,
                location TEXT,
                url TEXT,
                description TEXT,
                posted_at TEXT,
                fit_score INTEGER,
                matched_skills TEXT,
                skill_gaps TEXT,
                state TEXT NOT NULL DEFAULT 'new',
                first_seen TEXT NOT NULL
            );
            """
        )
        _migrate_applications(conn)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(events)").fetchall()}
        if "email_body" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN email_body TEXT")
        if "thread_id" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN thread_id TEXT")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sync_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )


def _migrate_applications(conn: sqlite3.Connection) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(applications)").fetchall()}
    if not cols:
        return

    if "req_id" not in cols:
        conn.execute("ALTER TABLE applications ADD COLUMN req_id TEXT")
    if "application_key" not in cols:
        conn.execute("ALTER TABLE applications ADD COLUMN application_key TEXT")
    if "pending_review" not in cols:
        conn.execute("ALTER TABLE applications ADD COLUMN pending_review INTEGER NOT NULL DEFAULT 0")

    rows = conn.execute(
        "SELECT id, company, role, application_key FROM applications WHERE application_key IS NULL"
    ).fetchall()
    for row in rows:
        company_key, role_key = _normalize_key(row["company"], row["role"])
        if role_key:
            key = _application_key(company_key, role_key, None)
        else:
            key = f"{company_key}|legacy:{row['id']}"
        conn.execute(
            "UPDATE applications SET application_key = ? WHERE id = ?",
            (key, row["id"]),
        )

    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_applications_key ON applications(application_key)"
    )


def _normalize_key(company: str, role: Optional[str]) -> Tuple[str, Optional[str]]:
    company_key = company.strip().lower()
    role_key = role.strip().lower() if role else None
    return company_key, role_key


def _application_key(company_key: str, role: Optional[str], req_id: Optional[str]) -> str:
    if req_id:
        return f"{company_key}|req:{req_id.strip().lower()}"
    if role:
        return f"{company_key}|role:{role.strip().lower()}"
    raise ValueError("role or req_id required for application_key")


def _ambiguous_key(company_key: str) -> str:
    return f"{company_key}|__ambiguous__"


def _compute_status(event_types: List[str], pending_review: bool) -> str:
    if pending_review and not any(
        STATUS_PRECEDENCE.get(t, 0) >= STATUS_PRECEDENCE["rejected"] for t in event_types
    ):
        return "pending_review"
    if not event_types:
        return "applied"
    return max(event_types, key=lambda t: STATUS_PRECEDENCE.get(t, 0))


def _get_active_applications(conn: sqlite3.Connection, company_key: str) -> List[sqlite3.Row]:
    return conn.execute(
        """
        SELECT id, company, role, req_id, status, pending_review
        FROM applications
        WHERE lower(company) = ? AND status IN ({})
        ORDER BY last_event_date DESC NULLS LAST, id DESC
        """.format(",".join("?" * len(ACTIVE_STATUSES))),
        (company_key, *ACTIVE_STATUSES),
    ).fetchall()


def _resolve_application_id(
    conn: sqlite3.Connection,
    company: str,
    role: Optional[str],
    req_id: Optional[str],
    now: str,
) -> Tuple[int, bool]:
    """Return (application_id, pending_review_flag)."""
    company_key, role_key = _normalize_key(company, role)
    company_display = company.strip()

    if req_id:
        key = _application_key(company_key, None, req_id)
        row = conn.execute(
            "SELECT id FROM applications WHERE application_key = ?", (key,)
        ).fetchone()
        if row:
            return row["id"], False
        cursor = conn.execute(
            """
            INSERT INTO applications
                (company, role, req_id, application_key, status, pending_review, last_event_date, first_seen)
            VALUES (?, ?, ?, ?, 'applied', 0, NULL, ?)
            """,
            (company_display, role, req_id, key, now),
        )
        return cursor.lastrowid, False

    if role_key:
        key = _application_key(company_key, role, None)
        row = conn.execute(
            "SELECT id FROM applications WHERE application_key = ?", (key,)
        ).fetchone()
        if row:
            return row["id"], False
        cursor = conn.execute(
            """
            INSERT INTO applications
                (company, role, req_id, application_key, status, pending_review, last_event_date, first_seen)
            VALUES (?, ?, NULL, ?, 'applied', 0, NULL, ?)
            """,
            (company_display, role.strip(), key, now),
        )
        return cursor.lastrowid, False

    active = _get_active_applications(conn, company_key)
    if len(active) == 1:
        return active[0]["id"], False

    if len(active) == 0:
        unroled_key = f"{company_key}|__unroled__"
        row = conn.execute(
            "SELECT id FROM applications WHERE application_key = ?", (unroled_key,)
        ).fetchone()
        if row:
            return row["id"], False
        cursor = conn.execute(
            """
            INSERT INTO applications
                (company, role, req_id, application_key, status, pending_review, last_event_date, first_seen)
            VALUES (?, NULL, NULL, ?, 'applied', 0, NULL, ?)
            """,
            (company_display, unroled_key, now),
        )
        return cursor.lastrowid, False

    pending_key = _ambiguous_key(company_key)
    row = conn.execute(
        "SELECT id FROM applications WHERE application_key = ?", (pending_key,)
    ).fetchone()
    if row:
        conn.execute(
            "UPDATE applications SET pending_review = 1, status = 'pending_review' WHERE id = ?",
            (row["id"],),
        )
        return row["id"], True

    cursor = conn.execute(
        """
        INSERT INTO applications
            (company, role, req_id, application_key, status, pending_review, last_event_date, first_seen)
        VALUES (?, NULL, NULL, ?, 'pending_review', 1, NULL, ?)
        """,
        (company_display, pending_key, now),
    )
    return cursor.lastrowid, True


def upsert_event(
    company: str,
    role: Optional[str],
    event_type: str,
    email_subject: str,
    email_from: str,
    email_date: str,
    message_id: str,
    email_body: str = "",
    req_id: Optional[str] = None,
    thread_id: str = "",
) -> bool:
    """Insert event if message_id is new. Returns True if inserted."""
    now = datetime.utcnow().isoformat()

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM events WHERE message_id = ?", (message_id,)
        ).fetchone()
        if existing:
            return False

        app_id, is_pending = _resolve_application_id(conn, company, role, req_id, now)

        conn.execute(
            """
            INSERT INTO events (application_id, type, email_subject, email_from, email_date, email_body, message_id, thread_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (app_id, event_type, email_subject, email_from, email_date, email_body[:2000], message_id, thread_id or None),
        )

        if role and not is_pending:
            conn.execute(
                "UPDATE applications SET role = ?, pending_review = 0 WHERE id = ? AND (role IS NULL OR role = '')",
                (role, app_id),
            )
        if req_id:
            conn.execute(
                "UPDATE applications SET req_id = ? WHERE id = ? AND (req_id IS NULL OR req_id = '')",
                (req_id, app_id),
            )

        app_row = conn.execute(
            "SELECT pending_review, application_key FROM applications WHERE id = ?", (app_id,)
        ).fetchone()
        is_ambiguous = app_row["application_key"].endswith("|__ambiguous__")

        event_types = [
            row["type"]
            for row in conn.execute(
                "SELECT type FROM events WHERE application_id = ?", (app_id,)
            ).fetchall()
        ]

        if is_ambiguous:
            status = "pending_review"
            pending_flag = 1
        else:
            pending_flag = 0
            status = _compute_status(event_types, False)
        latest_date = conn.execute(
            "SELECT MAX(email_date) AS d FROM events WHERE application_id = ?",
            (app_id,),
        ).fetchone()["d"]

        conn.execute(
            """
            UPDATE applications SET status = ?, last_event_date = ?, pending_review = ?
            WHERE id = ?
            """,
            (status, latest_date, pending_flag, app_id),
        )
        return True


def get_all_applications() -> List[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.company, a.role, a.req_id, a.status, a.pending_review,
                   a.last_event_date, a.first_seen,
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


def group_applications_by_company(applications: Optional[List[dict]] = None) -> List[dict]:
    apps = applications if applications is not None else get_all_applications()
    groups: Dict[str, dict] = {}
    for app in apps:
        company = app["company"]
        if company not in groups:
            groups[company] = {
                "company": company,
                "applications": [],
                "latest_update": "",
                "role_count": 0,
            }
        groups[company]["applications"].append(app)
        groups[company]["role_count"] += 1
        if (app.get("last_event_date") or "") > groups[company]["latest_update"]:
            groups[company]["latest_update"] = app.get("last_event_date") or ""

    grouped = list(groups.values())
    grouped.sort(key=lambda g: g["latest_update"], reverse=True)
    return grouped


def _role_from_subject(subject: str) -> Optional[str]:
    if not subject:
        return None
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
            SELECT id, type, email_subject, email_from, email_date, email_body, message_id, thread_id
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
            """
            SELECT id, company, role, req_id, status, pending_review,
                   last_event_date, first_seen
            FROM applications WHERE id = ?
            """,
            (app_id,),
        ).fetchone()
        return dict(row) if row else None


def update_role(app_id: int, role: str) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT company, role, req_id FROM applications WHERE id = ?", (app_id,)
        ).fetchone()
        if not row:
            return False

        role = role.strip() or None
        company_key, _ = _normalize_key(row["company"], role)
        req_id = row["req_id"]

        if role and not req_id:
            new_key = _application_key(company_key, role, None)
            conflict = conn.execute(
                "SELECT id FROM applications WHERE application_key = ? AND id != ?",
                (new_key, app_id),
            ).fetchone()
            if conflict:
                return False
            conn.execute(
                """
                UPDATE applications
                SET role = ?, application_key = ?, pending_review = 0,
                    status = CASE WHEN status = 'pending_review' THEN 'applied' ELSE status END
                WHERE id = ?
                """,
                (role, new_key, app_id),
            )
        else:
            conn.execute(
                """
                UPDATE applications
                SET role = ?, pending_review = 0,
                    status = CASE WHEN status = 'pending_review' THEN 'applied' ELSE status END
                WHERE id = ?
                """,
                (role, app_id),
            )
        return True


def get_stats() -> dict:
    apps = get_all_applications()
    return {
        "total": len(apps),
        "applied": sum(1 for a in apps if a["status"] == "applied"),
        "interview": sum(1 for a in apps if a["status"] == "interview"),
        "rejected": sum(1 for a in apps if a["status"] == "rejected"),
        "offer": sum(1 for a in apps if a["status"] == "offer"),
        "pending_review": sum(1 for a in apps if a["status"] == "pending_review"),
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


def cleanup_test_data() -> dict:
    """Remove dev/test events accidentally inserted during development."""
    with get_conn() as conn:
        deleted_events = conn.execute(
            """
            DELETE FROM events
            WHERE message_id LIKE 'test%'
               OR (email_subject IN ('s', 'generic', 'generic reject') AND email_from = 'f')
            """
        ).rowcount

        orphan_apps = conn.execute(
            """
            DELETE FROM applications
            WHERE id NOT IN (SELECT DISTINCT application_id FROM events)
               OR company IN ('TestCo', 'TestCo2')
               OR (company = 'Amazon' AND role IN ('SDE II', 'SDE III'))
               OR (company = 'Meta' AND role IN ('Eng A', 'Eng B', 'Engineer A', 'Engineer B', 'Role Alpha', 'Role Beta'))
            """
        ).rowcount

        return {"deleted_events": deleted_events, "deleted_applications": orphan_apps}


def upsert_opportunities(rows: List[dict]) -> int:
    """Insert newly discovered opportunities; refresh fit data on existing ones."""
    now = datetime.utcnow().isoformat()
    inserted = 0
    with get_conn() as conn:
        for row in rows:
            existing = conn.execute(
                "SELECT id FROM opportunities WHERE external_id = ?",
                (row["external_id"],),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE opportunities
                    SET fit_score = ?, matched_skills = ?, skill_gaps = ?
                    WHERE id = ?
                    """,
                    (
                        row.get("fit_score"),
                        row.get("matched_skills"),
                        row.get("skill_gaps"),
                        existing["id"],
                    ),
                )
                continue
            conn.execute(
                """
                INSERT INTO opportunities
                    (external_id, company, title, location, url, description,
                     posted_at, fit_score, matched_skills, skill_gaps, state, first_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?)
                """,
                (
                    row["external_id"],
                    row["company"],
                    row["title"],
                    row.get("location", ""),
                    row.get("url", ""),
                    row.get("description", ""),
                    row.get("posted_at", ""),
                    row.get("fit_score"),
                    row.get("matched_skills"),
                    row.get("skill_gaps"),
                    now,
                ),
            )
            inserted += 1
    return inserted


def get_opportunities(include_dismissed: bool = False) -> List[dict]:
    with get_conn() as conn:
        where = "" if include_dismissed else "WHERE state != 'dismissed'"
        rows = conn.execute(
            f"""
            SELECT id, external_id, company, title, location, url,
                   fit_score, matched_skills, skill_gaps, state, posted_at, first_seen
            FROM opportunities
            {where}
            ORDER BY fit_score DESC NULLS LAST, first_seen DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def set_opportunity_state(opp_id: int, state: str) -> bool:
    if state not in ("new", "saved", "applied", "dismissed"):
        return False
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE opportunities SET state = ? WHERE id = ?", (state, opp_id)
        )
        return cur.rowcount > 0


def get_stale_applications(days: int = 10) -> List[dict]:
    """Active applications whose latest email is older than *days* — follow-up candidates."""
    cutoff = (datetime.utcnow() - timedelta(days=days)).isoformat()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.company, a.role, a.status, a.last_event_date,
                   (SELECT email_from FROM events WHERE application_id = a.id
                    ORDER BY email_date DESC LIMIT 1) as last_from
            FROM applications a
            WHERE a.status IN ('applied', 'interview')
              AND a.last_event_date IS NOT NULL
              AND a.last_event_date < ?
            ORDER BY a.last_event_date ASC
            """,
            (cutoff,),
        ).fetchall()
        result = []
        for row in rows:
            app = dict(row)
            try:
                last = datetime.fromisoformat(app["last_event_date"].replace("Z", "+00:00"))
                app["days_stale"] = (datetime.now(last.tzinfo) - last).days
            except (ValueError, AttributeError):
                app["days_stale"] = None
            result.append(app)
        return result
