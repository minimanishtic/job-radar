"""Startup.jobs via Apify actor shahidirfan/Startup-Jobs-Scraper.

Why Apify: every startup.jobs URL (site, API, RSS) sits behind a Cloudflare JS challenge,
and the Algolia backend is proxied through the site, so there is no free direct path.

Actor choice (tested Oct 2026):
  * shahidirfan/Startup-Jobs-Scraper ($0.001/job + $0.00005/start, ~2-5 s/run). Uses the
    site's listing API. Gives posted_at / published_at_unix, company, salary,
    workplace_type and country. Results come back newest first, BUT it returns REMOTE jobs
    only: the `location` input is ignored and startUrl filters such as `since=` are dropped.
    It gives NO job description.
  * dakheera47/startup-jobs-scraper ($0.0005/job) does give full JDs, but no posting date,
    no company name ("View company profile"), relevance-sorted, and its Algolia `filters`
    input returned 0 hits for every date filter tried. Rejected.
The actor takes one keyword per run, so fetch() runs one per query (in parallel threads) and
filters by published date locally. Cost ~ queries x per_query x $0.001 (12 x 12 = ~$0.15/day).
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from radar import apify
from radar.apify import run_actor
from radar.models import Job, parse_date

NAME = "Startup.jobs"
ACTOR = "shahidirfan/Startup-Jobs-Scraper"

log = logging.getLogger(__name__)


def build_input(cfg: dict, query: str | None = None) -> dict:
    queries = list(cfg.get("queries") or [])
    q = query if query is not None else (queries[0] if queries else "")
    lookback = max(1, int(cfg.get("lookback_days", 1)))
    per_q = max(8, int(cfg.get("max_items", 150)) // max(1, len(queries)))
    # newest-first, so a small page covers a 1-day window; widen a bit for longer lookbacks
    per_q = min(50, per_q + 4 * (lookback - 1))
    return {"keyword": q, "location": "Remote", "results_wanted": per_q, "max_pages": 2}


def normalize(item: dict) -> Job | None:
    title = (item.get("title") or "").strip()
    company = (item.get("company") or "").strip()
    url = item.get("url") or item.get("apply_link") or ""
    if not title or not company or not url.startswith("https://"):
        return None
    posted = parse_date(item.get("published_at_unix")) or parse_date(item.get("posted_at"))
    where = ", ".join(p.get("name", "") for p in item.get("location_parts") or [] if p.get("name"))
    wt = (item.get("workplace_type") or "").lower()
    loc = item.get("location") or ""
    if where and where.lower() not in loc.lower():
        loc = f"{loc} ({where})" if loc else where
    salary = item.get("salary") or ""
    if salary and item.get("salary_interval"):
        salary = f"{salary} / {item['salary_interval']}"
    meta = {k: v for k, v in {
        "employment_type": item.get("employment_type") or item.get("job_type"),
        "experience": item.get("experience_bucket"),
        "tags": ", ".join(item.get("tags") or []) or None,
        "country": item.get("country"),
        "company_slug": item.get("company_slug"),
    }.items() if v}
    return Job(
        source=NAME,
        title=title,
        company=company,
        url=url,
        location=loc,
        remote=True if wt == "remote" else (False if wt in ("onsite", "on-site") else None),
        posted_at=posted,
        description="",  # actor does not return JDs; startup.jobs pages are Cloudflare-gated
        salary=salary,
        apply_url="",
        company_meta=meta,
    )


def fetch(cfg: dict) -> list[Job]:
    queries = list(cfg.get("queries") or [])
    if not queries:
        return []
    since = datetime.now(timezone.utc) - timedelta(days=max(1, int(cfg.get("lookback_days", 1))))
    errors, items = [], {}

    def one(q):
        return q, run_actor(ACTOR, build_input(cfg, q), timeout_s=150, max_items=200)

    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(one, q) for q in queries]
        for f in futs:
            try:
                q, got = f.result()
            except Exception as e:  # one failed keyword should not sink the source
                errors.append(str(e)[:120])
                continue
            for it in got:
                items.setdefault(str(it.get("id") or it.get("url")), it)
    if errors and not items:
        raise RuntimeError("startup_jobs: all actor runs failed: " + " | ".join(errors[:3]))
    out = []
    for it in items.values():
        j = normalize(it)
        if j and (j.posted_at is None or j.posted_at >= since):
            out.append(j)
    log.info("startup_jobs: %d raw, %d in window", len(items), len(out))
    return out[: int(cfg.get("max_items", 150))]
