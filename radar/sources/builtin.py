"""Built In (builtin.com) via Apify actor solidcode/builtin-scraper.

One run takes every query (`searchQueries` array). Cost observed: ~$0.00095/job
(+ $0.00005 start). Built In is US-centric, but also lists UK/EU/remote roles.
"""
from __future__ import annotations

from radar.apify import run_actor
from radar.models import Job, parse_date, strip_html

NAME = "Built In"
ACTOR = "solidcode/builtin-scraper"

_WINDOWS = (1, 3, 7, 30)  # values the actor accepts for postedWithinDays


def _window(days: int) -> str:
    for w in _WINDOWS:
        if days <= w:
            return str(w)
    return "30"


def build_input(cfg: dict) -> dict:
    queries = list(cfg.get("queries") or [])
    per_q = max(10, int(cfg.get("max_items", 150)) // max(1, len(queries)))
    return {
        "searchQueries": queries[:50],
        "postedWithinDays": _window(int(cfg.get("lookback_days", 1))),
        "remoteMode": "any",
        "maxResultsPerQuery": per_q,
        "fetchDescription": True,  # full JD + apply URL
    }


def normalize(item: dict) -> Job | None:
    title = (item.get("title") or "").strip()
    url = (item.get("jobUrl") or "").strip()
    if not title or not url.startswith("http"):
        return None
    if url.startswith("http://"):
        url = "https://" + url[len("http://"):]
    desc = item.get("description") or strip_html(item.get("descriptionHtml") or "")
    salary = item.get("salaryText") or ""
    if not salary and item.get("salaryMin"):
        salary = f"{item.get('salaryCurrency') or ''} {item['salaryMin']}-{item.get('salaryMax') or ''}".strip()
    wt = (item.get("workplaceType") or "").lower()
    remote = True if item.get("isRemote") or wt == "remote" else (False if wt else None)
    meta = {k: v for k, v in {
        "industry": item.get("companyIndustry"),
        "seniority": item.get("experienceLevel"),
        "workplace": item.get("workplaceType"),
        "company_url": item.get("companyUrl"),
    }.items() if v}
    return Job(
        source=NAME,
        title=title,
        company=(item.get("company") or "").strip(),
        url=url,
        location=item.get("location") or "",
        remote=remote,
        posted_at=parse_date(item.get("postedDate")),
        description=desc.strip(),
        salary=salary,
        apply_url=item.get("applyUrl") or "",
        company_meta=meta,
    )


def fetch(cfg: dict) -> list[Job]:
    items = run_actor(ACTOR, build_input(cfg), max_items=int(cfg.get("max_items", 150)) * 2)
    jobs = [j for j in (normalize(i) for i in items) if j]
    seen, out = set(), []
    for j in jobs:
        if j.url not in seen:
            seen.add(j.url)
            out.append(j)
    return out
