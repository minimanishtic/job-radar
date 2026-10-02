"""IIMJobs.com via Apify actor data_daemon/iimjobs-jobs-scraper.

All queries go in one run (`queries` array, de-duplicated by the actor).
Server-side filters: postedWithinDays, experience 8-15 yrs.
Pricing: $0.002 per job + $0.002 per full description => $0.004/job with JD.
IIMJobs volume for senior roles is small (a handful per query per day), so the
JD is kept on by default; set cfg["include_description"] = False to halve cost.
"""
from __future__ import annotations

import math

from radar.apify import run_actor
from radar.models import Job, strip_html
from radar.sources._reldate import parse_posted

NAME = "IIMJobs"
ACTOR = "data_daemon/iimjobs-jobs-scraper"

MIN_EXP, MAX_EXP = 8, 15


def build_input(cfg: dict) -> dict:
    queries = list(cfg.get("queries") or ["Business Head"])
    max_items = int(cfg.get("max_items", 200))
    return {
        "site": "iimjobs",
        "queries": queries,
        "postedWithinDays": max(1, int(cfg.get("lookback_days", 1) or 1)),
        "minExperience": MIN_EXP,
        "maxExperience": MAX_EXP,
        "includeDescription": bool(cfg.get("include_description", True)),
        "maxJobsPerQuery": max(20, math.ceil(max_items / len(queries))),
        "maxJobs": max_items,
    }


def _salary(item: dict) -> str:
    if item.get("salaryHidden"):
        return ""
    lo = item.get("salaryMin") or item.get("minSalary")
    hi = item.get("salaryMax") or item.get("maxSalary")
    if lo or hi:
        return f"₹{lo or '?'}-{hi or '?'} LPA"
    s = item.get("salary")
    return str(s) if s and not isinstance(s, (dict, list)) else ""


def normalize(item: dict) -> Job | None:
    title = (item.get("title") or "").strip()
    url = (item.get("url") or "").strip()
    if not title or not url.startswith("http"):
        return None
    url = url.replace("http://", "https://", 1)
    company = item.get("company") or {}
    if isinstance(company, str):
        company = {"name": company}

    locs = [l for l in (item.get("locations") or []) if l and l != "Others"]
    if item.get("otherLocation"):
        locs.append(item["otherLocation"])

    parts = []
    lo, hi = item.get("experienceMinYears"), item.get("experienceMaxYears")
    if lo is not None or hi is not None:
        parts.append(f"Experience: {lo}-{hi} Yrs")
    desc = item.get("description") or strip_html(item.get("descriptionHtml") or "")
    if desc:
        parts.append(strip_html(desc) if "<" in desc else desc.strip())
    if item.get("skills"):
        parts.append("Skills: " + ", ".join(str(x) for x in item["skills"] if x))

    meta = {}
    if company.get("ambitionBoxRating"):
        meta["rating"] = company["ambitionBoxRating"]
    if company.get("domain"):
        meta["domain"] = company["domain"]
    if company.get("confidential"):
        meta["confidential"] = True
    rec = item.get("recruiter") or {}
    if rec.get("designation"):
        meta["recruiter"] = f"{rec.get('name', '')} ({rec['designation']})".strip()
    if item.get("applicants") is not None:
        meta["applicants"] = item["applicants"]

    return Job(
        source=NAME,
        title=title,
        company=(company.get("name") or "").strip(),
        url=url,
        location=", ".join(str(x) for x in locs if x),
        remote=bool(item["remote"]) if item.get("remote") is not None else None,
        posted_at=parse_posted(item.get("postedAt") or item.get("createdAt") or item.get("postedOn")),
        description="\n".join(parts),
        salary=_salary(item),
        apply_url="",
        company_meta=meta,
    )


def fetch(cfg: dict) -> list[Job]:
    return [j for j in map(normalize, run_actor(ACTOR, build_input(cfg), max_items=cfg["max_items"])) if j]
