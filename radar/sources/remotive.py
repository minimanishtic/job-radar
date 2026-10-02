"""Remotive, via its free public surfaces. No Apify.

Situation as of Oct 2026:
  * https://remotive.com/api/remote-jobs is a Cloudflare-cached static snapshot of only ~16-20
    jobs. `search` / `category` / `limit` are ignored (every variant returns the same file).
    Remotive delays these jobs by 24h and asks callers to keep it to 4 requests a day or fewer.
  * https://remotive.com/remote-jobs/feed (RSS) is a similar ~17-job snapshot.
  * Everything else on remotive.com (site, per-category feeds, internal APIs) sits behind a
    Cloudflare JS challenge.
So this adapter unions the two free snapshots, drops engineering categories, and returns
whatever is inside the lookback window. Expect 0-3 relevant jobs a day.
Apify alternatives were checked and rejected: canadesk/remotive-jobs pads its dataset with
~1000 "dummy-N" rows, which are billed per row; the others cost $0.006-0.016 per job.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

from radar.models import Job, parse_date, strip_html

NAME = "Remotive"

log = logging.getLogger(__name__)
API = "https://remotive.com/api/remote-jobs"
RSS = "https://remotive.com/remote-jobs/feed"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"}
ENG_CATEGORIES = {"software development", "devops", "devops / sysadmin", "qa", "quality assurance",
                  "data", "data and analytics", "artificial intelligence", "information technology",
                  "writing", "customer service", "design", "medical", "teaching"}


def _rss_date(s: str):
    try:
        return parsedate_to_datetime(s).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def normalize(item: dict) -> Job | None:
    """Accepts a Remotive API job dict, or an RSS <item> converted to the same keys."""
    title = (item.get("title") or "").strip()
    company = (item.get("company_name") or "").strip()
    url = item.get("url") or ""
    if not title or not company or not url.startswith("https://"):
        return None
    pub = item.get("publication_date")
    posted = parse_date(pub) or (_rss_date(pub) if isinstance(pub, str) else None)
    loc = item.get("candidate_required_location") or ""
    meta = {k: v for k, v in {
        "category": item.get("category"),
        "job_type": item.get("job_type"),
        "tags": item.get("tags"),
    }.items() if v}
    return Job(
        source=NAME,
        title=title,
        company=company,
        url=url,
        location=f"Remote ({loc})" if loc else "Remote",
        remote=True,
        posted_at=posted,
        description=strip_html(item.get("description") or ""),
        salary=item.get("salary") or "",
        apply_url="",
        company_meta=meta,
    )


def _rss_items(xml: str) -> list[dict]:
    out = []
    for block in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def tag(name):
            m = re.search(rf"<{name}>(.*?)</{name}>", block, re.S)
            if not m:
                return ""
            v = m.group(1).strip()
            cd = re.match(r"<!\[CDATA\[(.*)\]\]>$", v, re.S)
            return cd.group(1) if cd else v
        out.append({
            "id": tag("jobId"), "title": tag("title"), "company_name": tag("company"),
            "url": tag("link"), "candidate_required_location": tag("location"),
            "job_type": tag("type"), "category": tag("category"),
            "publication_date": tag("pubDate"), "description": tag("description"),
        })
    return out


def fetch(cfg: dict) -> list[Job]:
    lookback = max(1, int(cfg.get("lookback_days", 1)))
    max_items = int(cfg.get("max_items", 200))
    raw: dict[str, dict] = {}
    errors = []
    try:
        r = requests.get(API, headers=HEADERS, timeout=30)
        r.raise_for_status()
        for j in r.json().get("jobs") or []:
            raw[str(j.get("id"))] = j
    except (requests.RequestException, ValueError) as e:
        errors.append(f"api: {e}")
    try:
        r = requests.get(RSS, headers=HEADERS, timeout=30)
        r.raise_for_status()
        for j in _rss_items(r.text):
            raw.setdefault(str(j.get("id")), j)
    except requests.RequestException as e:
        errors.append(f"rss: {e}")
    if errors and not raw:
        raise RuntimeError("remotive: " + "; ".join(errors))

    # +1 day: the feed is published 24h late, so "posted yesterday" shows up today.
    since = datetime.now(timezone.utc) - timedelta(days=lookback + 1)
    out = []
    for item in raw.values():
        if (item.get("category") or "").strip().lower() in ENG_CATEGORIES:
            continue
        j = normalize(item)
        if j and (j.posted_at is None or j.posted_at >= since):
            out.append(j)
    log.info("remotive: %d raw, %d kept", len(raw), len(out))
    return out[:max_items]
