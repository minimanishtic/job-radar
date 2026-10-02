"""Welcome to the Jungle via Apify actor clearpath/welcome-to-the-jungle-jobs-api.

The actor takes one `query` per run, so fetch() runs it once per query
(start fee is only $0.00005). Cost observed: ~$0.003/job with full details,
the priciest of this group, so keep max_items modest.
"""
from __future__ import annotations

import logging

from radar.apify import ApifyError, run_actor
from radar.models import Job, parse_date, strip_html

NAME = "Welcome to the Jungle"
ACTOR = "clearpath/welcome-to-the-jungle-jobs-api"

log = logging.getLogger(__name__)
_WINDOWS = (1, 3, 7, 14, 30)
_REMOTE = {"fulltime": True, "no": False, "partial": False, "punctual": False}


def _window(days: int) -> str:
    for w in _WINDOWS:
        if days <= w:
            return str(w)
    return "30"


def build_input(cfg: dict, query: str | None = None) -> dict:
    """Input for one query (defaults to the first in cfg)."""
    queries = list(cfg.get("queries") or [])
    q = query if query is not None else (queries[0] if queries else "")
    per_q = max(5, int(cfg.get("max_items", 150)) // max(1, len(queries)))
    return {
        "query": q,
        "searchOnlyInJobTitle": True,
        "location": "Worldwide",
        "sortBy": "date",
        "datePosted": _window(int(cfg.get("lookback_days", 1))),
        "maxItems": per_q,
        "includeDetails": True,
        "websiteCountry": "en",
    }


def _location(item: dict) -> str:
    parts = []
    for o in item.get("offices") or []:
        bits = [o.get("city"), o.get("country_code")]
        s = ", ".join(b for b in bits if b) or (o.get("address") or "")
        if s and s not in parts:
            parts.append(s)
    return "; ".join(parts)


def _salary(item: dict) -> str:
    lo, hi = item.get("salaryMin"), item.get("salaryMax")
    if not (lo or hi):
        return ""
    per = item.get("salaryPeriod") or ""
    return f"{item.get('salaryCurrency') or ''} {lo or ''}-{hi or ''} {per}".strip()


def normalize(item: dict) -> Job | None:
    title = (item.get("name") or "").strip()
    url = (item.get("url") or "").strip()
    if not title or not url.startswith("http"):
        return None
    sections = [item.get("summary") or "", item.get("description") or "", item.get("profile") or ""]
    desc = "\n\n".join(strip_html(s) for s in sections if s).strip()
    meta = {k: v for k, v in {
        "industry": item.get("organizationIndustry") or ", ".join(item.get("sectors") or []),
        "size": item.get("organizationEmployees"),
        "revenue": item.get("organizationRevenue"),
        "founded": item.get("organizationCreationYear"),
        "contract_type": item.get("contractType"),
        "experience": item.get("experienceLevel"),
        "language": item.get("language"),
        "remote_policy": item.get("remote"),
        "hq_country": (item.get("organizationHeadquarter") or {}).get("country_code"),
        "company_website": item.get("organizationWebsite"),
    }.items() if v}
    return Job(
        source=NAME,
        title=title,
        company=(item.get("organizationName") or "").strip(),
        url=url,
        location=_location(item),
        remote=_REMOTE.get(item.get("remote") or ""),
        posted_at=parse_date(item.get("publishedAt")),
        description=desc,
        salary=_salary(item),
        apply_url=item.get("applyUrl") or "",
        company_meta=meta,
    )


def fetch(cfg: dict) -> list[Job]:
    seen, out = set(), []
    for q in cfg.get("queries") or []:
        try:
            items = run_actor(ACTOR, build_input(cfg, q))
        except ApifyError as e:  # one bad query should not kill the portal
            log.warning("WTTJ query %r failed: %s", q, e)
            continue
        for j in (normalize(i) for i in items):
            if j and j.url not in seen:
                seen.add(j.url)
                out.append(j)
    return out
