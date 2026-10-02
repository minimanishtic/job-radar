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
    # Apps Script answers POST with a 302 to the result; requests follows it as GET.
    r = requests.post(os.environ["SHEET_WEBHOOK_URL"], json=payload, timeout=120)
    r.raise_for_status()
    body = r.text[:300]
    if '"ok":true' not in body.replace(" ", ""):
        raise RuntimeError(f"sheet push failed: {body}")
    print(f"sheet: {body}")
