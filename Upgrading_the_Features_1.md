Apologies for the issue with the file link. Here is the complete architecture and implementation plan directly in plain text so you can copy and paste it right into your notes:

---

# Job Application Tracker: Architecture & Implementation Plan

This document outlines the structured roadmap to upgrade the local Gmail-based job application tracker. The primary goals are correctly handling multi-role concurrency at single companies, extracting exact semantics without compromising privacy, and rendering a clean, dense interface.

## Phase 1: Database Schema Pivot (Composite Keys)

The core vulnerability of the current system is relying on `company_name` or `threadId` as a sole identifier, which leads to overwritten application statuses when multiple roles or disjointed email threads occur.

* **Action:** Update `db.py` to use a composite key mapping: `Company Name + Role Title` (or `Req ID` if present).
* **Result:** An application for an "AI Engineer - Core ML" role remains logically separated from an "AI Engineer - Search" application at the same company, even if automated replies originate from a single ATS email address.

## Phase 2: Local AI Extraction Engine

Replacing brittle regex with local, on-device inference ensures robust data extraction from highly variable ATS emails, specifically tailored for Apple Silicon.

* **Engine Setup:** Deploy **Ollama** locally. It utilizes the unified memory architecture natively.
* **Model Selection:** Pull `phi3` or `llama3:8b`. These quantized models provide excellent JSON structural compliance without inducing system swap or heavy thermal loads.
* **Code Refactor (`classifier.py`):** Hook into the local REST API to dynamically parse email bodies.

```python
import requests
import json

def extract_job_details(email_body):
    prompt = f"""
    Extract the company name, job role, and Requisition ID.
    Return ONLY a JSON object: "company", "role", "req_id". 
    Email: {email_body}
    """
    response = requests.post("http://localhost:11434/api/generate", json={
        "model": "phi3",
        "prompt": prompt,
        "format": "json",
        "stream": False
    })
    return json.loads(response.json()['response'])

```

## Phase 3: Fallback Heuristics & Sync Logic

Not all emails contain role details (e.g., generic mass-rejection emails). The sync engine needs defensive logic to handle these edge cases gracefully.

* **Action:** Update `email_client.py` and `app.py` to evaluate incomplete parsed records.
* **Heuristic Rules:**
1. If an email status update contains no specific role, count active (non-rejected) entries for that company.
2. If only one active entry exists, apply the status update to it.
3. If multiple active entries exist, flag the status as "Pending Manual Review" in the UI.



## Phase 4: High-Signal-to-Noise Dashboard Refactor

The transition to tracking multiple roles per company necessitates a redesign of the `templates/` directory. To maintain a strict, high-signal-to-noise ratio, the layout will shift from a flat table to a nested list view.

> **UI Design Principles:**
> Avoid bulky card grids or heavy CSS frameworks. Use a minimalist, highly readable hierarchy where companies serve as collapsible headers, and individual roles nest cleanly below them with clear, color-coded status tags.

* **Backend Prep:** Group records by `company_name` before passing context to Jinja2.
* **Frontend Layout Example:** * **Amazon**
* └ AI Engineer (Core ML) — *Interview*
* └ Senior Software Engineer — *Rejected*