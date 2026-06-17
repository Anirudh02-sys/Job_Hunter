import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from ollama_extractor import extract_job_details, is_ollama_available
from search_queries import get_ats_domains

ATS_DOMAINS = get_ats_domains()

# Subject-based patterns to extract company name:
# "Thank you for applying to COMPANY" / "your application was sent to COMPANY" etc.
SUBJECT_COMPANY_PATTERNS = [
    r"applying to\s+(.+?)(?:\s*[!.,]|\s+for\s|\s*$)",
    r"applied to\s+(.+?)(?:\s*[!.,]|\s+for\s|\s*$)",
    r"application (?:to|at)\s+(.+?)(?:\s*[!.,]|\s+for\s|\s*$)",
    r"application was sent to\s+(.+?)(?:\s*[!.,]|\s*$)",
    r"interest in\s+(.+?)(?:\s*[!.,]|\s+for\s|\s*$)",
    r"applying (?:with|at)\s+(.+?)(?:\s*[!.,]|\s+for\s|\s*$)",
    r"applying for (?:a )?(?:job )?(?:at|with)\s+(.+?)(?:\s*[!.,]|\s*$)",
]

# Order matters: "applied" is checked FIRST so that confirmations aren't misclassified
# as "interview" just because the body says "next steps"
RULES: List[Tuple[str, List[str], bool]] = [
    # (status, keywords, subject_only)
    # Applied — body keywords (role often only in body, e.g. Apple)
    (
        "applied",
        [
            "received your resume",
            "we just received your resume",
            "we received your resume",
        ],
        False,
    ),
    # Applied — subject keywords
    (
        "applied",
        [
            "thank you for applying",
            "thanks for applying",
            "thank you for your interest",
            "thank you from",
            "thanks for your interest",
            "thanks for your application",
            "application received",
            "application confirmation",
            "we received your application",
            "we've received your application",
            "we have received your application",
            "successfully submitted application",
            "successfully submitted",
            "your application was sent",
            "received your application",
            "keep track of your application",
            "thank you for your application to",
        ],
        True,
    ),
    # Rejected — check full body
    (
        "rejected",
        [
            "unfortunately",
            "regret to inform",
            "not moving forward",
            "not to move forward",
            "decided not to move forward",
            "will not be moving forward",
            "won't be moving forward",
            "decided not to proceed",
            "not be proceeding",
            "other candidates",
            "pursue other candidates",
            "decided to move forward with other",
            "not selected",
            "position has been filled",
            "no longer under consideration",
            "after careful review",
            "unable to move forward",
            "not able to move forward",
            "we will not be",
            "we are unable to offer",
            "we have decided to",
        ],
        False,
    ),
    # Offer — check full body
    (
        "offer",
        [
            "pleased to offer",
            "offer letter",
            "excited to offer",
            "extend an offer",
            "formally offer you",
            "we'd like to offer",
            "like to extend",
        ],
        False,
    ),
    # Interview — strong signals only (avoid boilerplate like "interview process")
    (
        "interview",
        [
            "schedule an interview",
            "schedule your interview",
            "interview invitation",
            "invite you to interview",
            "invite you to a phone",
            "invite you to speak",
            "invite you to chat",
            "phone screen with",
            "phone screen on",
            "coding challenge",
            "technical screen",
            "virtual onsite",
            "onsite interview",
            "take-home assignment",
            "take-home challenge",
            "hackerrank",
            "codesignal",
            "would like to schedule",
            "like to schedule a call",
            "schedule a call with",
            "meet with our team on",
            "next step is a",
            "moving you to the next stage",
        ],
        False,
    ),
]


@dataclass
class Classification:
    is_job_email: bool
    event_type: Optional[str]
    company: Optional[str]
    role: Optional[str]
    req_id: Optional[str] = None


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower())


def classify_email(subject: str, body: str, sender: str) -> Classification:
    subject_norm = _normalize_text(subject)
    full_norm = _normalize_text(f"{subject} {body}")

    rejection_keywords = next(kws for status, kws, _ in RULES if status == "rejected")

    # Check rejection in full body first — some rejections have "Thank you for
    # your application" in the subject but rejection language in the body.
    is_rejection = any(kw in full_norm for kw in rejection_keywords)

    event_type = None
    if is_rejection:
        event_type = "rejected"
    else:
        for status, keywords, subject_only in RULES:
            if status == "rejected":
                continue  # already checked
            text_to_check = subject_norm if subject_only else full_norm
            if any(kw in text_to_check for kw in keywords):
                event_type = status
                break

    if not event_type:
        return Classification(is_job_email=False, event_type=None, company=None, role=None, req_id=None)

    company = _extract_company(subject, sender)
    role = _extract_role(subject, body, sender)
    req_id = _extract_req_id(subject, body)

    # Local LLM fills gaps when regex misses company/role/req_id
    if is_ollama_available():
        llm = extract_job_details(subject, body, sender)
        if llm:
            if llm.get("company") and (not company or company == "Unknown Company"):
                company = _clean_company_name(llm["company"]) or company
            if llm.get("role") and not role:
                role = llm["role"]
            if llm.get("req_id") and not req_id:
                req_id = llm["req_id"]

    return Classification(
        is_job_email=True,
        event_type=event_type,
        company=company,
        role=role,
        req_id=req_id,
    )


def _extract_company(subject: str, sender: str) -> str:
    # Strategy 1: Parse from subject ("applying to X", "application for X")
    for pattern in SUBJECT_COMPANY_PATTERNS:
        match = re.search(pattern, subject, re.IGNORECASE)
        if match:
            # Might have multiple groups (some patterns have optional groups)
            for g in match.groups():
                if g:
                    cleaned = _clean_company_name(g)
                    if cleaned and len(cleaned) > 1 and cleaned.lower() not in ("us", "the"):
                        return cleaned

    # Strategy 2: Named sender before angle brackets ("Tesla <noreply@tesla.com>")
    sender_name_match = re.search(r'^"?([^"<@]+)"?\s*<', sender)
    if sender_name_match:
        name = sender_name_match.group(1).strip().strip('"')
        name_lower = name.lower()
        skip_names = {"no-reply", "noreply", "do-not-reply", "donotreply",
                      "jobs-noreply", "team", "notification", "careers",
                      "indeed", "linkedin", "jobright job alert"}
        if name and name_lower not in skip_names and "@" not in name:
            # Skip names that are just ATS labels or contain ATS references
            if not any(d in name_lower for d in ["workday", "greenhouse", "icims", "@ icims"]):
                cleaned = _clean_company_name(name)
                if cleaned and len(cleaned) > 1:
                    return cleaned

    # Strategy 3: Parse company from subject "X Application Update" pattern
    update_match = re.search(
        r"^(.+?)(?:\s+Application\s+Update|\s+\|\s+Application)",
        subject, re.IGNORECASE,
    )
    if update_match:
        candidate = _clean_company_name(update_match.group(1))
        if candidate and len(candidate) > 1:
            return candidate

    # Strategy 4: For myworkday.com senders, the local part IS the company
    workday_match = re.search(r"([^<\s@]+)@myworkday\.com", sender, re.IGNORECASE)
    if workday_match:
        local = workday_match.group(1).lower()
        skip_locals = {"do-not-reply", "donotreply", "noreply", "no-reply"}
        if local not in skip_locals:
            return local.replace("-", " ").replace("_", " ").title()

    # Strategy 5: Domain-based (before @, after last dot)
    domain_match = re.search(r"@([^.>]+)", sender)
    if domain_match:
        domain_name = domain_match.group(1).lower()
        skip_domains = {"no-reply", "noreply", "hire", "mail", "notification",
                        "donotreply", "jobs-noreply", "autoreply", "us", "myworkday"}
        if domain_name not in skip_domains:
            return domain_name.replace("-", " ").title()

    # Strategy 6: Domain with subdomain (e.g. noreply@mail.amazon.jobs -> amazon)
    full_domain = re.search(r"@([^>]+)", sender)
    if full_domain:
        parts = full_domain.group(1).split(".")
        # Try middle parts (e.g. mail.amazon.jobs -> amazon)
        for part in parts:
            if part.lower() not in {"com", "io", "ai", "co", "net", "org", "mail",
                                     "jobs", "us", "no-reply", "noreply", "hire"}:
                return part.replace("-", " ").title()

    return "Unknown Company"


def _clean_company_name(name: str) -> str:
    # Remove common suffixes
    name = re.sub(
        r"\s*(careers|recruiting|talent|hr|jobs|hiring team|team|"
        r"human resources|workday|notifications?|emerging|worldwide)\s*$",
        "", name, flags=re.IGNORECASE,
    )
    # Remove leading "a job at" type prefixes
    name = re.sub(r"^(?:a\s+)?(?:job\s+)?(?:at|with)\s+", "", name, flags=re.IGNORECASE)
    # Remove leading/trailing punctuation and whitespace
    name = name.strip().strip(",.:;!-–—|").strip()
    # Remove false positives
    bad_starts = ("thank", "anirudh", "your", "the ", "hi ", "dear ")
    if any(name.lower().startswith(b) for b in bad_starts):
        return ""
    # Filter out person names used as subjects (e.g. "Anirudh Krishnan")
    if name.lower() in ("anirudh krishnan", "anirudh"):
        return ""
    # Truncate overly long company names (likely includes role info)
    if len(name) > 40:
        # Try to cut at common separators
        for sep in [" for ", " - ", " | ", " — "]:
            if sep in name.lower():
                name = name[:name.lower().index(sep)]
                break
        else:
            name = name[:40].rsplit(" ", 1)[0]
    return name.title() if name else ""


def _extract_role(subject: str, body: str, sender: str) -> Optional[str]:
    text = f"{subject} {body}"
    patterns = [
        # Apple: "received your resume for the following role: Software Engineer..."
        r"received your resume for the following role:\s*(.+?)(?:\s+\d{5,}|\s*\.|\s*$)",
        r"following role:\s*(.+?)(?:\s+\d{5,}|\s*\.|\s*$)",
        # Uber: "application for Software Engineer"
        r"application for\s+(.+?)(?:\s+opportunity|\s+at\s+|\s*$)",
        # 1X: "applying to 1X! (AI Researcher)"
        r"applying to .+?\((.+?)\)",
        # Workday: "| R2621700 Data Scientist - Agentic AI / ML role"
        r"\|\s*(?:R\d+\s+)?(.+?)(?:\s+role)?\s*$",
        r"application\s+for\s+(.+?)\s+at\s+",
        r":\s+(.+?)(?:\s*[-–]\s*\d+)?\s*$",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            role = match.group(1).strip().strip("-–|:").strip()
            # Filter out non-role content
            if len(role) < 5 or len(role) > 80:
                continue
            if _looks_like_company(role):
                continue
            # Skip things that are clearly not roles
            role_lower = role.lower()
            skip_phrases = ["applying", "applied", "thank you", "application",
                           "your interest", "keep track", "received"]
            if any(p in role_lower for p in skip_phrases):
                continue
            return role
    return None


def _extract_req_id(subject: str, body: str) -> Optional[str]:
    text = f"{subject} {body}"
    patterns = [
        r"\b(R\d{4,})\b",
        r"requisition(?:\s+id)?[:\s#]+([A-Z0-9-]+)",
        r"req(?:uisition)?[:\s#]+([A-Z0-9-]+)",
        r"job\s+id[:\s#]+([A-Z0-9-]+)",
        r"following role:\s*.+?\s+(\d{6,})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1).upper()
    return None


def _looks_like_company(text: str) -> bool:
    company_indicators = ["inc", "corp", "llc", "ltd", "gmbh"]
    return any(ind in text.lower() for ind in company_indicators)
