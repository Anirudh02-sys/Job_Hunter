"""Pull open roles from public ATS endpoints (Greenhouse/Lever/Ashby).

These are the same jobs surfaced on LinkedIn, sourced from documented public
APIs instead of scraping. Watchlist lives in discovery_config.json.
"""

import json
import re
from pathlib import Path
from typing import List, Optional

try:
    import requests
except ImportError:
    requests = None

CONFIG_PATH = Path(__file__).resolve().parent / "discovery_config.json"

US_HINTS = [
    "united states", "usa", "u.s.", "us -", "- us", ", us", "us,", "(us)",
    "remote - us", "us remote", "north america", "america",
    "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga", "hi", "id",
    "il", "in", "ia", "ks", "ky", "la", "me", "md", "ma", "mi", "mn", "ms",
    "mo", "mt", "ne", "nv", "nh", "nj", "nm", "ny", "nc", "nd", "oh", "ok",
    "or", "pa", "ri", "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv",
    "wi", "wy",
    "new york", "san francisco", "seattle", "austin", "boston", "chicago",
    "los angeles", "denver", "atlanta", "miami", "dallas", "houston",
    "washington", "philadelphia", "san jose", "san diego", "portland",
    "palo alto", "mountain view", "sunnyvale", "menlo park", "cupertino",
    "redmond", "bellevue", "ann arbor", "detroit", "pittsburgh", "raleigh",
    "durham", "phoenix", "salt lake", "nashville", "charlotte", "minneapolis",
]

NON_US_HINTS = [
    "canada", "toronto", "vancouver", "montreal", "london", "uk", "united kingdom",
    "ireland", "dublin", "germany", "berlin", "munich", "france", "paris",
    "netherlands", "amsterdam", "india", "bangalore", "bengaluru", "hyderabad",
    "singapore", "japan", "tokyo", "australia", "sydney", "melbourne", "brazil",
    "mexico", "poland", "warsaw", "spain", "madrid", "barcelona", "israel",
    "tel aviv", "zurich", "switzerland", "sweden", "stockholm", "emea", "apac",
]


def load_discovery_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def _is_us_location(location: str) -> bool:
    loc = (location or "").lower()
    if not loc:
        return False
    if any(h in loc for h in NON_US_HINTS):
        return False
    if "remote" in loc and not any(h in loc for h in NON_US_HINTS):
        return True
    return any(h in loc for h in US_HINTS)


def _matches_keywords(title: str, config: dict) -> bool:
    t = title.lower()
    if any(kw in t for kw in config.get("exclude_keywords", [])):
        return False
    keywords = config.get("role_keywords", [])
    return any(kw in t for kw in keywords) if keywords else True


def _strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


def _fetch_greenhouse(slug: str) -> List[dict]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    jobs = []
    for job in resp.json().get("jobs", []):
        jobs.append(
            {
                "external_id": f"greenhouse:{slug}:{job['id']}",
                "title": job.get("title", ""),
                "location": (job.get("location") or {}).get("name", ""),
                "url": job.get("absolute_url", ""),
                "description": _strip_html(job.get("content", ""))[:8000],
                "posted_at": job.get("updated_at", ""),
            }
        )
    return jobs


def _fetch_lever(slug: str) -> List[dict]:
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    jobs = []
    for job in resp.json():
        categories = job.get("categories") or {}
        jobs.append(
            {
                "external_id": f"lever:{slug}:{job.get('id', '')}",
                "title": job.get("text", ""),
                "location": categories.get("location", ""),
                "url": job.get("hostedUrl", ""),
                "description": _strip_html(job.get("descriptionPlain") or job.get("description", ""))[:8000],
                "posted_at": str(job.get("createdAt", "")),
            }
        )
    return jobs


def _fetch_ashby(slug: str) -> List[dict]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    jobs = []
    for job in resp.json().get("jobs", []):
        jobs.append(
            {
                "external_id": f"ashby:{slug}:{job.get('id', '')}",
                "title": job.get("title", ""),
                "location": job.get("location", ""),
                "url": job.get("jobUrl", ""),
                "description": _strip_html(job.get("descriptionPlain") or "")[:8000],
                "posted_at": job.get("publishedAt", ""),
            }
        )
    return jobs


_FETCHERS = {
    "greenhouse": _fetch_greenhouse,
    "lever": _fetch_lever,
    "ashby": _fetch_ashby,
}


def discover_opportunities(config: Optional[dict] = None) -> dict:
    """Fetch watchlist companies, filter by keywords/US, return stats + rows."""
    if requests is None:
        raise RuntimeError("The 'requests' package is required: pip install requests")

    config = config or load_discovery_config()
    us_only = config.get("us_only", True)

    rows: List[dict] = []
    errors: List[str] = []
    scanned = 0

    for entry in config.get("watchlist", []):
        fetcher = _FETCHERS.get(entry.get("ats"))
        if not fetcher:
            errors.append(f"{entry.get('company')}: unknown ats '{entry.get('ats')}'")
            continue
        try:
            jobs = fetcher(entry["slug"])
        except Exception as e:
            errors.append(f"{entry.get('company')}: {e}")
            continue

        scanned += len(jobs)
        for job in jobs:
            if not _matches_keywords(job["title"], config):
                continue
            if us_only and not _is_us_location(job["location"]):
                continue
            job["company"] = entry["company"]
            rows.append(job)

    return {"opportunities": rows, "scanned": scanned, "errors": errors}
