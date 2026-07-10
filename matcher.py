"""Local resume <-> job description match scoring. No external services."""

import json
import re
from pathlib import Path
from typing import List, Optional, Tuple

RESUME_PATH = Path(__file__).resolve().parent / "resume.txt"

# Curated skill vocabulary for gap analysis. Multi-word skills first so they
# match before their single-word substrings.
SKILLS = [
    "machine learning", "deep learning", "natural language processing",
    "computer vision", "data engineering", "distributed systems",
    "system design", "unit testing", "ci/cd", "rest api", "restful",
    "microservices", "object oriented", "data structures", "algorithms",
    "python", "java", "c++", "javascript", "typescript", "golang", "rust",
    "scala", "kotlin", "swift", "sql", "nosql", "postgresql", "mysql",
    "mongodb", "redis", "elasticsearch", "kafka", "spark", "hadoop",
    "airflow", "dbt", "snowflake", "databricks", "tensorflow", "pytorch",
    "scikit-learn", "keras", "pandas", "numpy", "llm", "transformers",
    "langchain", "rag", "embeddings", "docker", "kubernetes", "terraform",
    "aws", "gcp", "azure", "linux", "git", "react", "node", "django",
    "flask", "fastapi", "graphql", "grpc", "html", "css", "spring",
    "hibernate", "selenium", "jenkins", "grafana", "prometheus", "etl",
    "tableau", "power bi", "excel", "matlab", "r", "sas", "hive", "presto",
]

_STOPWORDS = set(
    """a an and are as at be by for from has have in is it its of on or that
    the to was were will with you your we our their this those these
    who what which than then them they there here about into over under
    more most other some such no not only own same so too very can just
    should now during before after above below between both each few how
    all any because been being did do does doing down further had he her
    him his i if me my myself out s t up while why""".split()
)


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z][a-z+#./-]{1,}", text.lower())


def _content_words(text: str) -> set:
    return {w for w in _tokenize(text) if w not in _STOPWORDS and len(w) > 2}


def extract_skills(text: str) -> List[str]:
    text_lower = " " + re.sub(r"\s+", " ", text.lower()) + " "
    found = []
    for skill in SKILLS:
        # Word-boundary-ish match that tolerates skills with symbols (c++, ci/cd)
        pattern = r"(?<![a-z0-9])" + re.escape(skill) + r"(?![a-z0-9])"
        if re.search(pattern, text_lower):
            found.append(skill)
    return found


def load_resume_text() -> Optional[str]:
    if RESUME_PATH.exists():
        text = RESUME_PATH.read_text(encoding="utf-8", errors="replace").strip()
        return text or None
    return None


def score_match(resume_text: str, jd_text: str) -> Tuple[int, List[str], List[str]]:
    """Return (fit_score 0-100, matched_skills, missing_skills)."""
    jd_skills = extract_skills(jd_text)
    resume_skills = set(extract_skills(resume_text))

    matched = [s for s in jd_skills if s in resume_skills]
    missing = [s for s in jd_skills if s not in resume_skills]

    skill_score = len(matched) / len(jd_skills) if jd_skills else 0.5

    resume_words = _content_words(resume_text)
    jd_words = _content_words(jd_text)
    overlap_score = len(resume_words & jd_words) / len(jd_words) if jd_words else 0.0

    fit = round((0.65 * skill_score + 0.35 * overlap_score) * 100)
    return max(0, min(100, fit)), matched, missing


def score_opportunity(jd_text: str) -> Optional[dict]:
    """Score a JD against resume.txt. Returns None when no resume is present."""
    resume = load_resume_text()
    if not resume or not jd_text:
        return None
    fit, matched, missing = score_match(resume, jd_text)
    return {
        "fit_score": fit,
        "matched_skills": json.dumps(matched),
        "skill_gaps": json.dumps(missing[:12]),
    }
