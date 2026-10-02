"""Y Combinator jobs (Work at a Startup), direct and free. No Apify.

The listings are public but spread over three surfaces, so fetch() combines them:
  1. workatastartup.com/jobs/search?q=<query>: keyword search, top 30 by relevance.
     Returns ids and companies but no dates.
  2. ycombinator.com/jobs/role/<role>[/<loc>]: curated role pages (operations, sales,
     marketing, India, remote). Each posting has a relative age ("4 days") and its YC URL.
     These pages also calibrate an id cutoff: job ids only go up, so any id at or below
     one we already know is older than the window can be skipped.
  3. ycombinator.com/companies/<slug>/jobs gives the age and YC URL for search hits,
     and ycombinator.com/companies/<slug>/jobs/<hash-slug> gives the JD, the exact
     datePosted (JSON-LD), visa note, team size and batch.
All pages are Inertia apps: the data sits in a `data-page` JSON attribute.
"""
from __future__ import annotations

import html
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from radar.models import Job, parse_date

NAME = "Y Combinator"

log = logging.getLogger(__name__)
YC = "https://www.ycombinator.com"
WAAS = "https://www.workatastartup.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
# Non-engineering role pages on ycombinator.com, used for discovery and age calibration.
ROLE_PAGES = [
    "/jobs/role/operations", "/jobs/role/operations/india", "/jobs/role/operations/remote",
    "/jobs/role/sales-manager", "/jobs/role/sales-manager/remote",
    "/jobs/role/marketing", "/jobs/role/marketing/remote",
    "/jobs/location/india", "/jobs/location/remote",
]
# Work-at-a-Startup role listings (30 jobs each, undated) used as extra search hits.
WAAS_ROLE_PAGES = ["/jobs/l/operations", "/jobs/l/sales-manager", "/jobs/l/marketing", "/jobs/l/finance"]
SKIP_ROLES = {"eng", "design", "science"}
TIME_BUDGET_S = 160
PAUSE_S = 0.35


# ---------------------------------------------------------------- helpers
def age_days(s: str | None) -> float | None:
    """'4 days' / 'about 1 month' / 'over 1 year' / 'less than a minute' -> days."""
    if not s:
        return None
    s = s.lower()
    m = re.search(r"(\d+)\s*(minute|hour|day|month|year)", s)
    if not m:
        if any(w in s for w in ("minute", "second", "hour")):
            return 0.0
        return None
    n, unit = int(m.group(1)), m.group(2)
    return n * {"minute": 1 / 1440, "hour": 1 / 24, "day": 1, "month": 30, "year": 365}[unit]


def _page_props(text: str) -> dict:
    m = re.search(r'data-page="([^"]+)"', text)
    if not m:
        return {}
    return json.loads(html.unescape(m.group(1))).get("props") or {}


def _ld_posting(text: str) -> dict:
    for m in re.finditer(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', text, re.S):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("@type") == "JobPosting":
            return d
    return {}


def _md_to_text(s: str) -> str:
    s = re.sub(r"\*\*|__|`", "", s or "")
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"^#+\s*", "", s, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


# ---------------------------------------------------------------- normalize
def normalize(item: dict) -> Job | None:
    """`item` is the merged record fetch() builds (also what the fixture holds)."""
    title = (item.get("title") or "").strip()
    company = (item.get("companyName") or "").strip()
    if not title or not company:
        return None
    path = item.get("url") or ""
    if path.startswith("/"):
        url = YC + path
    elif path.startswith("http"):
        url = path
    elif item.get("id"):
        url = f"{WAAS}/jobs/{item['id']}"
    else:
        return None
    loc = item.get("location") or ""
    posted = parse_date(item.get("datePosted"))
    if not posted:
        d = age_days(item.get("createdAt"))
        if d is not None and d < 45:  # relative ages beyond a month are too coarse to be useful
            posted = datetime.now(timezone.utc) - timedelta(days=d)
    meta = {k: v for k, v in {
        "investors": "Y Combinator",
        "batch": item.get("companyBatch") or item.get("companyBatchName"),
        "one_liner": item.get("companyOneLiner"),
        "size": item.get("teamSize"),
        "industry": item.get("industry"),
        "visa": item.get("visa") or item.get("sponsorsVisa"),
        "min_experience": item.get("minExperience"),
        "job_type": item.get("jobType") or item.get("type"),
        "role": item.get("prettyRole") or item.get("role"),
    }.items() if v}
    return Job(
        source=NAME,
        title=title,
        company=company,
        url=url,
        location=loc,
        remote=True if "remote" in loc.lower() else None,
        posted_at=posted,
        description=_md_to_text(item.get("description") or ""),
        salary=item.get("salaryRange") or item.get("salary") or "",
        apply_url=f"{WAAS}/jobs/{item['id']}" if item.get("id") else "",
        company_meta=meta,
    )


# ---------------------------------------------------------------- fetch
def fetch(cfg: dict) -> list[Job]:
    lookback = max(1, int(cfg.get("lookback_days", 1)))
    max_items = int(cfg.get("max_items", 150))
    window = lookback + 1          # relative ages are rounded; keep a day of slack
    t0 = time.time()
    S = requests.Session()
    S.headers.update(HEADERS)

    def get(url: str, **kw) -> requests.Response | None:
        time.sleep(PAUSE_S)
        try:
            r = S.get(url, timeout=25, **kw)
        except requests.RequestException as e:
            log.warning("yc: %s %s", url, e)
            return None
        if r.status_code != 200:
            log.warning("yc: %s -> %s", url, r.status_code)
            return None
        return r

    cands: dict[int, dict] = {}     # id -> merged record
    known_old: list[int] = []      # ids whose age is known to exceed the window

    # 1) YC role pages: dated postings + calibration
    pages_ok = 0
    for p in ROLE_PAGES:
        r = get(YC + p)
        if not r:
            continue
        pages_ok += 1
        for jp in _page_props(r.text).get("jobPostings") or []:
            a = age_days(jp.get("createdAt"))
            if a is not None and a > window:
                known_old.append(jp["id"])
                continue
            if jp.get("role") in SKIP_ROLES:
                continue
            cands.setdefault(jp["id"], {}).update(jp)

    # 2) WAAS keyword search
    searches_ok = 0
    for q in cfg.get("queries") or []:
        r = get(f"{WAAS}/jobs/search", params={"q": q}, headers={"Accept": "application/json"})
        if not r:
            continue
        try:
            hits = r.json().get("jobs") or []
        except ValueError:
            continue
        searches_ok += 1
        for h in hits:
            rec = cands.setdefault(h["id"], {})
            for k, v in h.items():
                rec.setdefault(k, v)
    for p in WAAS_ROLE_PAGES:
        r = get(WAAS + p)
        if not r:
            continue
        for h in _page_props(r.text).get("jobs") or []:
            rec = cands.setdefault(h["id"], {})
            for k, v in h.items():
                rec.setdefault(k, v)
    if not pages_ok and not searches_ok:
        raise RuntimeError("yc: every listing request failed")

    cutoff = max(known_old) if known_old else 0
    # 3) resolve age + YC URL for search hits via the company jobs page
    need = [i for i, rec in cands.items() if "createdAt" not in rec and i > cutoff]
    by_company: dict[str, list[int]] = {}
    for i in sorted(need, reverse=True):
        slug = cands[i].get("companySlug")
        if slug:
            by_company.setdefault(slug, []).append(i)
    for slug, ids in by_company.items():
        if time.time() - t0 > TIME_BUDGET_S * 0.5:
            log.warning("yc: time budget hit while resolving companies")
            break
        r = get(f"{YC}/companies/{slug}/jobs")
        if not r:
            continue
        for jp in _page_props(r.text).get("jobPostings") or []:
            if jp.get("id") in cands:
                cands[jp["id"]].update(jp)

    # 4) keep fresh ones, newest first, then pull detail pages
    fresh = []
    for i, rec in cands.items():
        a = age_days(rec.get("createdAt"))
        if a is None or a > window or i <= cutoff:
            continue
        fresh.append(rec)
    fresh.sort(key=lambda r: r["id"], reverse=True)
    fresh = fresh[:max_items]

    out: list[Job] = []
    for rec in fresh:
        if rec.get("url") and time.time() - t0 < TIME_BUDGET_S:
            r = get(YC + rec["url"])
            if r:
                props = _page_props(r.text)
                job, comp = props.get("job") or {}, props.get("company") or {}
                ld = _ld_posting(r.text)
                rec["description"] = job.get("description") or ""
                rec["datePosted"] = ld.get("datePosted")
                rec["visa"] = job.get("visa") or rec.get("visa")
                rec["teamSize"] = comp.get("team_size")
                tags = comp.get("tags") or []
                rec["industry"] = ", ".join(tags) if isinstance(tags, list) else tags
        j = normalize(rec)
        if j:
            out.append(j)
    log.info("yc: %d candidates, %d fresh, %d jobs, cutoff id %s", len(cands), len(fresh), len(out), cutoff)
    return out
