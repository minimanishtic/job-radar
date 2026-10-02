"""Instahyre.com via Apify actor getascraper/instahyre-jobs-scraper.

Instahyre's public feed is ~13k jobs, overwhelmingly tech. We restrict it to the
two management job functions that actually hold senior biz roles
(General Management / Strategy ~110 jobs, Operations Management ~310 jobs) and
let the actor keyword-filter locally (max 10 keywords, substring match over
title/skills/company blurb - so loose it matched 397 of ~423 jobs; the experience
floor in fetch() and the pipeline's scorer do the real filtering).

Instahyre exposes NO posting date anywhere (list or detail API). Freshness comes
from the actor's monitor mode: `changes_only` with a stable stateName emits only
jobs NEW (or UPDATED) since the previous run. normalize() stamps NEW rows with
their scrape time as posted_at ("first seen"); SNAPSHOT rows get None; REMOVED
rows are dropped. The first scheduled run emits the whole matching set once
(~400 jobs, ~$0.42); after that only new postings (~$0.001 each).

Cost: ~$0.00096/job + $0.00009/detail (description + experience range).
Note: only some function slugs are accepted by the actor - e.g.
corporate-development / other-general-management make the run fail with HTTP 400.
"""
from __future__ import annotations

from radar.apify import run_actor
from radar.models import Job, strip_html
from radar.sources._reldate import parse_posted

NAME = "Instahyre"
ACTOR = "getascraper/instahyre-jobs-scraper"

FUNCTION_SLUGS = ["general-management-strategy", "operations-management"]
# Actor caps keywords at 10; short seniority stems match more than full phrases.
KEYWORDS = ["Head", "Chief", "General Manager", "Founder", "Strategy", "Growth",
            "Country Manager", "Director", "Vice President", "Business"]
MIN_EXP_CEILING = 8   # drop rows whose experience range tops out below this
STATE_NAME = "job-radar-instahyre"
MAX_ITEMS_FLOOR = 500  # actor rejects maxItems > 500


def build_input(cfg: dict) -> dict:
    return {
        "jobFunctionSlugs": FUNCTION_SLUGS,
        "keywords": KEYWORDS,
        "keywordMatch": "any",
        "includeDetails": True,
        # Must exceed the full matching set (~400 today): if the output is
        # truncated the actor does NOT advance its state, so the same rows
        # would come back as NEW every day. cfg max_items is only a floor here.
        "maxItems": max(int(cfg.get("max_items", 150)), MAX_ITEMS_FLOOR),
        "maxPages": 30,                       # 2 functions ~= 21 pages of 20
        "monitorMode": "changes_only",
        "stateName": STATE_NAME,
        "emitBaseline": True,
        "includeUnchanged": False,
    }


def normalize(item: dict) -> Job | None:
    if str(item.get("changeType") or "").upper() == "REMOVED":
        return None
    title = (item.get("title") or item.get("candidateTitle") or "").strip()
    url = (item.get("publicUrl") or "").strip()
    if not url and item.get("jobId"):
        url = f"https://www.instahyre.com/job-{item['jobId']}/"
    if not title or not url.startswith("http"):
        return None
    url = url.replace("http://", "https://", 1)

    parts = []
    lo, hi = item.get("experienceMin"), item.get("experienceMax")
    if lo is not None or hi is not None:
        parts.append(f"Experience: {lo}-{hi} Yrs")
    if item.get("description"):
        parts.append(strip_html(item["description"]))
    if item.get("skills"):
        parts.append("Skills: " + ", ".join(item["skills"]))

    meta = {}
    for src, dst in (("employeeCount", "size"), ("companyFounded", "founded"),
                     ("companyTagline", "tagline"), ("jobCategory", "category")):
        if item.get(src):
            meta[dst] = item[src]
    if item.get("isAgencyPosted"):
        meta["posted_by"] = f"agency ({item.get('recruiterCompanyName', '')})".replace(" ()", "")

    first_seen = str(item.get("changeType") or "").upper() == "NEW"
    return Job(
        source=NAME,
        title=title,
        company=(item.get("companyName") or item.get("recruiterCompanyName") or "").strip(),
        url=url,
        location=item.get("locationsRaw") or ", ".join(item.get("locations") or []),
        remote=item.get("isRemote"),
        posted_at=parse_posted(item.get("firstSeenAt") or item.get("scrapedAt")) if first_seen else None,
        description="\n".join(parts),
        salary="",
        apply_url="",
        company_meta=meta,
    )


def _senior_enough(item: dict) -> bool:
    hi = item.get("experienceMax")
    return hi is None or hi >= MIN_EXP_CEILING


def fetch(cfg: dict) -> list[Job]:
    run_input = build_input(cfg)
    items = run_actor(ACTOR, run_input, max_items=run_input["maxItems"], timeout_s=1500)  # baseline scan is slow
    return [j for j in map(normalize, filter(_senior_enough, items)) if j]
