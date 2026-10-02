"""Push the day's rows to the Google Sheet through the Apps Script web app (apps_script/Code.gs)."""
from __future__ import annotations

import os

import requests

from .models import Job


def row(j: Job, today: str) -> dict:
    others = {s: u for s, u in j.extra_links.items() if u and u != j.url}
    return {
        "date": today,
        "score": j.score,
        "title": j.title,
        "company": j.company,
        "tag": j.loc_tag,
        "location": (j.location or ("Remote" if j.remote else ""))[:80],
        "family": j.family,
        "posted": j.posted_at.date().isoformat() if j.posted_at else "",
        "salary": (j.salary or "")[:60],
        "source": " + ".join(j.sources) or j.source,
        "url": j.url,
        "link_label": f"Open on {j.source}",
        "more_links": " | ".join(f"{s}: {u}" for s, u in others.items()),
        "apply_url": j.apply_url if j.apply_url and j.apply_url != j.url else "",
        "why": "; ".join(j.reasons)[:400],
        "key": j.key,
    }


def post_webhook(payload: dict) -> str:
    """Apps Script runs doPost on the POST, then 302s to a one-time URL holding the result.
    Follow that hop by hand with a clean GET (auto-follow re-sends headers and can hang)."""
    ua = {"User-Agent": "curl/8.7.1"}  # Google's echo hop 404s for the default python-requests UA
    r = requests.post(os.environ["SHEET_WEBHOOK_URL"], json=payload, timeout=180, allow_redirects=False, headers=ua)
    if r.status_code in (301, 302, 303) and r.headers.get("Location"):
        r = requests.get(r.headers["Location"], timeout=120, headers=ua)
    r.raise_for_status()
    return r.text[:300]


def push(today: str, today_rows: list[Job], backlog: list[Job], runlog: dict) -> None:
    payload = {
        "secret": os.environ["SHEET_SECRET"],
        "date": today,
        "today": [row(j, today) for j in today_rows],
        "backlog": [row(j, today) for j in backlog],
        "runlog": {
            "date": today,
            "fetched": runlog["stats"].get("fetched", 0),
            "today": runlog["stats"].get("today", 0),
            "backlog": runlog["stats"].get("backlog", 0),
            "apify_usd": runlog["apify_usd"],
            "per_source": ", ".join(f"{s['source']}={s['fetched']}" + (" ERR" if s["error"] else "") for s in runlog["sources"]),
            "errors": " | ".join(f"{s['source']}: {s['error']}" for s in runlog["sources"] if s["error"])[:500],
            "funnel": ", ".join(f"{k}={v}" for k, v in runlog["stats"].items()),
        },
    }
    body = post_webhook(payload)
    if '"ok":true' not in body.replace(" ", ""):
        raise RuntimeError(f"sheet push failed: {body}")
    print(f"sheet: {body}")
