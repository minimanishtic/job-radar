"""Wellfound (AngelList Talent) via Apify actor memo23/wellfound-jobs-scraper.

Keyword mode: a comma-separated list of roles; each becomes Wellfound's own
`/role/<slug>` search (full description included at no extra charge).
`maxAgeMinutes` restricts to fresh jobs (skipped jobs are not charged).
Cost observed: ~$0.001/job + $0.01 start.
"""
from __future__ import annotations

from radar.apify import run_actor
from radar.models import Job, parse_date, strip_html

NAME = "Wellfound"
ACTOR = "memo23/wellfound-jobs-scraper"


def build_input(cfg: dict) -> dict:
    queries = [q.replace(",", " ") for q in (cfg.get("queries") or [])]
    per_url = max(10, int(cfg.get("max_items", 150)) // max(1, len(queries)))
    return {
        "keyword": ", ".join(queries),
        "maxItems": per_url,  # cap per role search URL
        "sort": "newest",
        "maxAgeMinutes": max(1, int(cfg.get("lookback_days", 1))) * 1440,
        "jobType": "any",
        "includeNoSalary": True,
        "enrichCompanyProfile": False,
        "enrichJobDetail": False,
    }


def _salary(item: dict) -> str:
    comp = item.get("compensation")
    if comp:
        return str(comp)
    lo, hi = item.get("compensationMin"), item.get("compensationMax")
    if lo or hi:
        return f"{item.get('compensationCurrency') or ''} {lo or ''}-{hi or ''}".strip()
    return ""


def normalize(item: dict) -> Job | None:
    title = (item.get("jobTitle") or "").strip()
    url = (item.get("jobUrl") or "").strip()
    if not title or not url.startswith("http"):
        return None
    locs = item.get("locations") or []
    remote_locs = item.get("acceptedRemoteLocations") or []
    location = "; ".join(locs)
    if item.get("remote"):
        location = (location + " | Remote" + (f" ({', '.join(remote_locs)})" if remote_locs else "")).strip(" |")
    desc = item.get("jobDescription") or item.get("jobDescriptionSnippet") or ""
    if "<" in desc and ">" in desc:
        desc = strip_html(desc)
    meta = {k: v for k, v in {
        "stage": item.get("companyStageLabel") or item.get("companyStage") or item.get("companyLatestRoundType"),
        "size": item.get("companySizeBand"),
        "funding": item.get("companyTotalRaised"),
        "industry": ", ".join(item.get("marketTags") or []) or item.get("jobIndustry"),
        "tagline": item.get("companyHighConcept"),
        "equity": item.get("equity") or (item.get("hasEquity") or None),
        "remote_kind": item.get("remoteKind"),
        "accepted_remote_locations": remote_locs or None,
        "yc": item.get("companyIsYcFunded") or None,
        "badges": item.get("allBadgeLabels") or None,
        "company_url": item.get("companyUrl"),
    }.items() if v}
    return Job(
        source=NAME,
        title=title,
        company=(item.get("companyName") or "").strip(),
        url=url,
        location=location,
        remote=bool(item.get("remote")) if item.get("remote") is not None else None,
        posted_at=parse_date(item.get("postedAt") or item.get("postedAtUnix")),
        description=desc.strip(),
        salary=_salary(item),
        apply_url=item.get("applyUrl") or "",
        company_meta=meta,
    )


def fetch(cfg: dict) -> list[Job]:
    items = run_actor(ACTOR, build_input(cfg), max_items=int(cfg.get("max_items", 150)) * 2)
    seen, out = set(), []
    for j in (normalize(i) for i in items):
        if j and j.url not in seen:
            seen.add(j.url)
            out.append(j)
    return out
