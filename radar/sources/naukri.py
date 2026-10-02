"""Naukri.com via Apify actor valig/naukri-jobs-scraper.

The actor takes ONE keyword string per run (comma-joining several keywords makes
Naukri return unrelated junk), so fetch() runs it once per query. Each run is
cheap: ~$0.0009 start + $0.00036 per job, description snippet included.

Notes:
- Naukri reposts the same job once per city with a new id, so a query's results
  are often heavily duplicated; the pipeline's company+title key collapses them.
- `description.full` from the search API is often a ~300-char excerpt, not the
  whole JD; we append `description.short` (the highlights) to it.
- Sort is relevance: with a 1-day window everything is already fresh, and the
  freshness sort ranks loose keyword matches ("Financial Controller" for
  "Business Head") first.
"""
from __future__ import annotations

import re
from datetime import timedelta

from radar.apify import run_actor
from radar.models import Job, strip_html
from radar.sources._reldate import parse_posted

NAME = "Naukri"
ACTOR = "valig/naukri-jobs-scraper"

_JOB_AGES = (1, 3, 7, 15, 30)
EXPERIENCE_YEARS = 10          # Naukri keeps jobs whose exp range contains this


def _job_age(days: int) -> str:
    return str(next((a for a in _JOB_AGES if a >= max(1, int(days or 1))), 30))


def _per_query_limit(cfg: dict) -> int:
    n = max(1, len(cfg.get("queries") or [""]))
    # x2 headroom: multi-city reposts eat a large share of each query's results
    return max(30, 2 * int(cfg.get("max_items", 200)) // n)


def build_input(cfg: dict, query: str | None = None) -> dict:
    """Input for one run. Pass `query`; defaults to the first configured query."""
    if query is None:
        query = (cfg.get("queries") or ["Business Head"])[0]
    return {
        "keywords": query,
        "jobAge": _job_age(cfg.get("lookback_days", 1)),
        "sort": "r",
        "experience": EXPERIENCE_YEARS,
        "limit": _per_query_limit(cfg),
    }


def build_inputs(cfg: dict) -> list[dict]:
    return [build_input(cfg, q) for q in (cfg.get("queries") or ["Business Head"])]


def _posted(item: dict):
    """createdDate is epoch ms (UTC); createdDateText is IST wall-clock."""
    dt = parse_posted(item.get("createdDate"))
    if dt:
        return dt
    dt = parse_posted(item.get("createdDateText") or item.get("footerPlaceholderLabel"))
    if dt and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", str(item.get("createdDateText") or "")):
        dt -= timedelta(hours=5, minutes=30)
    return dt


def normalize(item: dict) -> Job | None:
    title = (item.get("title") or "").strip()
    url = (item.get("url") or "").strip()
    if not title or not url.startswith("http"):
        return None
    url = url.replace("http://", "https://", 1)
    company = item.get("company") or {}
    if isinstance(company, str):
        company = {"name": company}

    locs = [l.get("label", "") if isinstance(l, dict) else str(l) for l in item.get("locations") or []]
    wfh = str(item.get("wfhType") or "")

    desc = item.get("description") or {}
    if isinstance(desc, str):
        desc = {"full": desc}
    parts = []
    exp = (item.get("experience") or {}).get("text") if isinstance(item.get("experience"), dict) else item.get("experience")
    if exp:
        parts.append(f"Experience: {exp}")
    if desc.get("full"):
        parts.append(strip_html(desc["full"]))
    if desc.get("short"):
        parts.append(strip_html(desc["short"].replace("|", "\n")))
    skills = item.get("skills") or {}
    if isinstance(skills, dict):
        sk = (skills.get("preferred") or []) + (skills.get("other") or [])
        if sk:
            parts.append("Skills: " + ", ".join(sk))

    sal = item.get("salary") or {}
    salary = sal.get("label", "") if isinstance(sal, dict) else str(sal)
    if salary.strip().lower() in ("not disclosed", ""):
        salary = ""
    elif "lac" in salary.lower() and "₹" not in salary:
        salary = "₹" + salary.replace("Lacs", "LPA").replace("Lac", "LPA")

    meta = {}
    if item.get("industry"):
        meta["industry"] = item["industry"]
    ab = ((item.get("ambitionBox") or {}).get("companyInfo") or {})
    if ab.get("AggregateRating"):
        meta["rating"] = ab["AggregateRating"]
        meta["reviews"] = ab.get("ReviewsCount", "")
    if item.get("consultant"):
        meta["posted_by"] = "consultant"
    if company.get("hiringFor"):
        meta["hiring_for"] = company["hiringFor"]

    return Job(
        source=NAME,
        title=title,
        company=(company.get("name") or "").strip(),
        url=url,
        location=", ".join(l for l in locs if l),
        remote=True if wfh == "2" else (False if wfh == "0" else None),
        posted_at=_posted(item),
        description="\n".join(parts),
        salary=salary,
        apply_url="",
        company_meta=meta,
    )


def fetch(cfg: dict) -> list[Job]:
    seen: set[str] = set()
    jobs: list[Job] = []
    for run_input in build_inputs(cfg):
        for item in run_actor(ACTOR, run_input, max_items=run_input["limit"]):
            jid = str(item.get("id") or item.get("url"))
            if jid in seen:
                continue
            seen.add(jid)
            j = normalize(item)
            if j:
                jobs.append(j)
    return jobs
