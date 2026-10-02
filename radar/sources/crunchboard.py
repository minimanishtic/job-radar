"""Crunchboard (TechCrunch's job board, hosted on JobBoard.io), direct RSS.

STATUS (probed 2026-10-02): the board appears DEFUNCT.
  * www.crunchboard.com/{jobs.rss, robots.txt, sitemap.xml, api/v1/jobs} return a 301 to
    https://www.jobboard.io (the vendor's homepage). jobs.rss on crunchboard.jobboard.io
    redirects to jobboard.io/currently-unavailable/.
  * www.crunchboard.com/ and /jobs give a Cloudflare JS challenge to plain HTTP clients. A real
    headless browser (apify/rag-web-browser) gets sent to the jobboard.io marketing page.
  * There is no Apify actor for it.
fetch() still tries the standard JobBoard.io RSS feed, in case the board comes back. If the
response is a redirect to jobboard.io or a Cloudflare challenge, it raises, and the pipeline
logs the error and moves on. Recommend `crunchboard: {enabled: false}` in config.yaml.
"""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

from radar.models import Job, parse_date, strip_html

NAME = "Crunchboard"

log = logging.getLogger(__name__)
FEEDS = ["https://www.crunchboard.com/jobs.rss", "https://www.crunchboard.com/jobs/feed"]
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
           "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.5"}


def _date(v):
    if not v:
        return None
    try:
        return parsedate_to_datetime(v).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return parse_date(v)


def normalize(item: dict) -> Job | None:
    """`item`: one RSS <item> as a dict (title, link, company, location, pubDate, description)."""
    title = (item.get("title") or "").strip()
    company = (item.get("company") or "").strip()
    if title and not company and " at " in title:  # JobBoard.io titles often read "Role at Company"
        title, company = (s.strip() for s in title.rsplit(" at ", 1))
    url = item.get("link") or ""
    if not title or not company or not url.startswith("https://"):
        return None
    loc = item.get("location") or ""
    return Job(
        source=NAME,
        title=title,
        company=company,
        url=url,
        location=loc,
        remote=True if "remote" in loc.lower() else None,
        posted_at=_date(item.get("pubDate")),
        description=strip_html(item.get("description") or ""),
        salary=item.get("salary") or "",
        apply_url="",
        company_meta={},
    )


def parse_rss(xml: str) -> list[dict]:
    out = []
    for block in re.findall(r"<item>(.*?)</item>", xml, re.S):
        rec = {}
        for tag in ("title", "link", "pubDate", "description", "company", "location", "salary",
                    "job_listing:company", "job_listing:location"):
            m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", block, re.S)
            if m:
                v = m.group(1).strip()
                cd = re.match(r"<!\[CDATA\[(.*)\]\]>$", v, re.S)
                rec[tag.split(":")[-1]] = html.unescape(cd.group(1) if cd else v)
        out.append(rec)
    return out


def fetch(cfg: dict) -> list[Job]:
    since = datetime.now(timezone.utc) - timedelta(days=max(1, int(cfg.get("lookback_days", 1))))
    last_err = "no feed tried"
    for feed in FEEDS:
        try:
            r = requests.get(feed, headers=HEADERS, timeout=25, allow_redirects=False)
        except requests.RequestException as e:
            last_err = f"{feed}: {e}"
            continue
        loc = r.headers.get("location", "")
        if r.status_code in (301, 302, 303, 307, 308):
            last_err = f"{feed} redirects to {loc or '?'} (board looks shut down)"
            continue
        if r.status_code != 200 or "<rss" not in r.text[:500]:
            last_err = f"{feed}: HTTP {r.status_code} ({'Cloudflare challenge' if 'Just a moment' in r.text else 'not RSS'})"
            continue
        queries = [q.lower() for q in cfg.get("queries") or []]
        out = []
        for it in parse_rss(r.text):
            j = normalize(it)
            if not j or (j.posted_at and j.posted_at < since):
                continue
            words = {w for q in queries for w in q.split() if len(w) > 3}
            if queries and not any(w in j.title.lower() for w in words):
                continue
            out.append(j)
        return out[: int(cfg.get("max_items", 100))]
    raise RuntimeError(f"crunchboard unavailable: {last_err}")
