"""The Hub (thehub.io), Nordic startup job board. Direct JSON API, free. No Apify.

The Nuxt front end talks to a public JSON API under https://thehub.io/api:
  * GET /api/v2/jobs?countryCode=<DK|SE|NO|FI|IS|EU>&sorting=newJobs&limit=500&page=1
    returns {total, pages, docs[]}; `limit` up to 500 is honoured, so one call per market covers
    the board (~1.4k active jobs). With no countryCode the API returns a small default set
    (mostly remote roles). List docs carry no date and no JD.
  * GET /api/jobs/single/<id> returns the full job: HTML description, publishedAt, salary
    (enum + monthlySalaryRange etc.), equity, external apply link, company size/founded/about.
Keyword search on the API is strict and sparse, so we list every market and match titles
locally. Job ids are Mongo ObjectIds, whose first 4 bytes are the creation time; that lets us
skip old jobs before calling the detail endpoint. The posting date we report is publishedAt.
The API needs a browser-like User-Agent; a bare one can hang.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from radar.models import Job, parse_date, strip_html

NAME = "The Hub"

log = logging.getLogger(__name__)
BASE = "https://thehub.io"
API = f"{BASE}/api"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": f"{BASE}/jobs",
}
MARKETS = ("DK", "SE", "NO", "FI", "IS", "EU", None)   # None = API default (remote-heavy)
CURRENCY = {"DK": "DKK", "SE": "SEK", "NO": "NOK", "FI": "EUR", "IS": "ISK", "EU": "EUR"}
TIME_BUDGET_S = 170
PAUSE_S = 0.3
CREATED_SLACK_DAYS = 30   # a job may be created (drafted) well before it is published
DROP_KEYS = ("email", "phone", "companyCountries", "share", "questions", "vouchWidgetSrc", "vouchEmbedAttr")

ENG = re.compile(r"\b(engineer|engineering|developer|scientist|technician|designer|researcher|"
                 r"counsel|accountant|recruiter|intern|internship|student|nurse|devops|qa)\b", re.I)
BIZ = re.compile(r"\b(head of|chief|director|vp|vice president|general manager|gm|country manager|"
                 r"managing director|operations|coo|cco|ceo|bizops|business|strategy|strategic|growth|"
                 r"founder|founding|commercial|revenue|expansion|launch|market lead|city lead|category|"
                 r"chief of staff|special projects|partnerships|c-level)\b", re.I)


def oid_time(job_id: str) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(job_id[:8], 16), tz=timezone.utc)
    except (TypeError, ValueError):
        return None


def _salary(item: dict) -> str:
    cur = CURRENCY.get(item.get("countryCode") or "", "")
    for key, per in (("yearlySalaryRange", "year"), ("monthlySalaryRange", "month"),
                     ("hourlySalaryRange", "hour")):
        r = item.get(key) or {}
        if r.get("min") or r.get("max"):
            lo, hi = r.get("min"), r.get("max")
            rng = f"{lo:,}-{hi:,}" if lo and hi and lo != hi else f"{lo or hi:,}"
            return f"{cur} {rng} / {per}".strip()
    s = item.get("salary")
    if not s or s in ("undisclosed", "competitive") or re.search(r"_(range|rate)$", str(s)):
        return ""
    return str(s)


def normalize(item: dict) -> Job | None:
    title = (item.get("title") or "").strip()
    co = item.get("company") or {}
    company = (co.get("name") or "").strip()
    jid = item.get("id")
    if not title or not company or not jid:
        return None
    loc = item.get("location") or {}
    location = loc.get("address") or ", ".join(x for x in (loc.get("locality"), loc.get("country")) if x)
    if item.get("isRemote") and "remote" not in location.lower():
        location = f"{location} (Remote)".strip()
    equity = item.get("equity")
    meta = {k: v for k, v in {
        "size": co.get("numberOfEmployees"),
        "founded": co.get("founded"),
        "website": co.get("website"),
        "about": (co.get("whatWeDo") or "")[:500] or None,
        "hub_url": f"{BASE}/startups/{co['key']}" if co.get("key") else None,
        "market": item.get("countryCode"),
        "equity": equity if equity and equity not in ("undisclosed", "none") else None,
        "expires": item.get("expirationDate"),
        "featured": True if item.get("isFeatured") else None,
    }.items() if v}
    return Job(
        source=NAME,
        title=title,
        company=company,
        url=f"{BASE}/jobs/{jid}",
        location=location,
        remote=True if item.get("isRemote") else (False if item.get("isRemote") is False else None),
        posted_at=parse_date(item.get("publishedAt")) or parse_date(item.get("approvedAt")),
        description=strip_html(item.get("description") or ""),
        salary=_salary(item),
        apply_url=item.get("link") or "",
        company_meta=meta,
    )


def fetch(cfg: dict) -> list[Job]:
    lookback = max(1, int(cfg.get("lookback_days", 1)))
    max_items = int(cfg.get("max_items", 200))
    phrases = [q.lower() for q in cfg.get("queries") or []]
    t0 = time.time()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=lookback)
    S = requests.Session()
    S.headers.update(HEADERS)

    docs: dict[str, dict] = {}
    ok = 0
    for cc in MARKETS:
        page, pages = 1, 1
        while page <= pages and page <= 5:
            params = {"sorting": "newJobs", "limit": 500, "page": page}
            if cc:
                params["countryCode"] = cc
            time.sleep(PAUSE_S)
            try:
                r = S.get(f"{API}/v2/jobs", params=params, timeout=(10, 40))
                r.raise_for_status()
                d = r.json()
            except (requests.RequestException, ValueError) as e:
                log.warning("thehub: list %s p%d failed: %s", cc, page, e)
                break
            ok += 1
            for it in d.get("docs") or []:
                docs.setdefault(it["id"], it)
            pages = int(d.get("pages") or 1)
            page += 1
    if not ok:
        raise RuntimeError("thehub: every list request failed")

    def keep(it: dict) -> bool:
        t = (it.get("title") or "").lower()
        if any(p in t for p in phrases):
            return True
        return bool(BIZ.search(t)) and not ENG.search(t)

    def rank(it: dict) -> tuple:
        t = (it.get("title") or "").lower()
        return ((oid_time(it["id"]) or now) >= cutoff, any(p in t for p in phrases),
                bool(re.search(r"head|chief|director|general manager|vp|lead|c-level|coo|cco", t)),
                it["id"])

    slack = now - timedelta(days=lookback + CREATED_SLACK_DAYS)
    cands = [it for it in docs.values() if (oid_time(it["id"]) or now) >= slack and keep(it)]
    cands.sort(key=rank, reverse=True)
    out = []
    for it in cands:
        if len(out) >= max_items or time.time() - t0 > TIME_BUDGET_S:
            break
        time.sleep(PAUSE_S)
        try:
            r = S.get(f"{API}/jobs/single/{it['id']}", timeout=(10, 25))
            r.raise_for_status()
            full = r.json()
        except (requests.RequestException, ValueError) as e:
            log.debug("thehub: detail %s failed: %s", it["id"], e)
            continue
        for k in DROP_KEYS:
            full.pop(k, None)
        published = parse_date(full.get("publishedAt")) or parse_date(full.get("approvedAt"))
        if published and published < cutoff:
            continue
        j = normalize(full)
        if j:
            out.append(j)
    log.info("thehub: %d listed, %d candidates, %d returned (<=%dd)", len(docs), len(cands), len(out), lookback)
    return out
