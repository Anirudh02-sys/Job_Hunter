"""Build Gmail search queries from search_config.json."""

import json
from pathlib import Path
from typing import List, Optional

CONFIG_PATH = Path(__file__).resolve().parent / "search_config.json"
LOCAL_CONFIG_PATH = Path(__file__).resolve().parent / "search_config.local.json"


def load_search_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        config = json.load(f)

    if LOCAL_CONFIG_PATH.exists():
        with open(LOCAL_CONFIG_PATH, encoding="utf-8") as f:
            local = json.load(f)
        config = _merge_config(config, local)

    return config


def _merge_config(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, list) and isinstance(merged.get(key), list):
            merged[key] = list(dict.fromkeys(merged[key] + value))
        elif isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged


def _quote_phrase(phrase: str) -> str:
    return f'"{phrase}"' if " " in phrase else phrase


def _or_group(prefix: str, items: List[str], chunk_size: int = 10) -> List[str]:
    if not items:
        return []
    queries = []
    for i in range(0, len(items), chunk_size):
        chunk = items[i : i + chunk_size]
        inner = " OR ".join(chunk)
        queries.append(f"{prefix}:({inner})")
    return queries


def build_gmail_queries(config: Optional[dict] = None) -> List[str]:
    """Turn search_config.json into Gmail API query fragments (OR'd by caller)."""
    config = config or load_search_config()
    queries: List[str] = []

    queries.extend(_or_group("from", config.get("ats_domains", [])))
    queries.extend(_or_group("from", config.get("corporate_domains", [])))

    all_subjects: List[str] = []
    for phrases in config.get("subject_phrases", {}).values():
        all_subjects.extend(phrases)
    if all_subjects:
        # Chunk subject phrases so individual clauses stay readable
        for i in range(0, len(all_subjects), 12):
            chunk = all_subjects[i : i + 12]
            inner = " OR ".join(_quote_phrase(p) for p in chunk)
            queries.append(f"subject:({inner})")

    senders = config.get("sender_keywords", [])
    if senders:
        sender_part = " OR ".join(senders)
        for combo in config.get("sender_subject_combos", []):
            queries.append(f"from:({sender_part}) subject:({combo})")

    queries.extend(config.get("job_board_queries", []))
    queries.extend(config.get("composite_queries", []))

    return queries


def get_ats_domains() -> List[str]:
    return load_search_config().get("ats_domains", [])


def get_corporate_domains() -> List[str]:
    return load_search_config().get("corporate_domains", [])
