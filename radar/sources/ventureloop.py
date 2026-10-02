"""VentureLoop (ventureloop.com), direct HTML listing and free.

The search form posts to job_search.php, which redirects to a page that loads the results
fragment over AJAX:
  GET /ventureloop/job_search_results.php?pageno=1&btn=1&kword="<phrase>"&jcat=%&dc=all&ldata=%&jt=1&d=50
  (kword spaces as "$$" or "+"; a quoted phrase gives an exact title match,
   while an unquoted one matches any word; jt=1 means search titles.)
Each row: date (MM-DD-YYYY), title, jobdetail link, company, VC, location; 25 per page, newest first.

Caveats (Oct 2026):
  * The anonymous board looks delayed or stale: the newest posting shown was 3 weeks old
    (09-10-2026 on 10-02-2026), and the "Posted today/week/month" filter (dc) returns 0. So
    with a 1-3 day lookback this source will usually return nothing. Dates are passed
    through as-is so the pipeline can decide.
  * jobdetail.php redirects anonymous users to careers_home.php (login wall), so there is
    NO description. Apify's lexis-solutions/ventureloop-scraper hits the same wall (3/4
    requests failed, 0 items) and costs $0.0039/job, so it is not used.
"""
from __future__ import annotations

import html
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from radar.models import Job

NAME = "VentureLoop"

log = logging.getLogger(__name__)
BASE = "https://www.ventureloop.com/ventureloop/"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
           "Referer": BASE + "job_search.php"}
ROW = re.compile(
    r"<tr[^>]*>\s*<td[^>]*>(?P<date>\d\d-\d\d-\d{4})</td>"
    r"\s*<td><a[^>]*href='(?P<href>jobdetail\.php\?[^']+)'[^>]*>(?P<title>[^<]*)</a>.*?</td>"
    r"\s*<td>(?:<a[^>]*href='(?P<chref>companyprofile\.php\?[^']+)'[^>]*>)?(?P<company>[^<]*)(?:</a>)?.*?</td>"
    r"\s*<td>(?:<a[^>]*>)?(?P<vc>[^<]*)(?:</a>)?.*?</td>"
    r"\s*<td[^>]*>(?P<loc>.*?)</td>\s*</tr>", re.S)
MAX_PAGES = 3


def parse_rows(fragment: str) -> list[dict]:
    out = []
    for m in ROW.finditer(fragment):
        d = m.groupdict()
        out.append({
            "date": d["date"],
            "title": html.unescape(d["title"]).strip(),
            "href": html.unescape(d["href"]),
            "company": html.unescape(d["company"]).strip(),
            "company_href": html.unescape(d["chref"] or ""),
            "vc": html.unescape(d["vc"]).strip(),
            "location": [html.unescape(x).strip() for x in re.split(r"(?i)<br\s*/?>", d["loc"]) if x.strip()],
        })
    return out


def _date(s: str):
    try:
        return datetime.strptime(s, "%m-%d-%Y").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def normalize(item: dict) -> Job | None:
    title, company, href = item.get("title"), item.get("company"), item.get("href") or ""
    if not title or not company or not href:
        return None
    locs = item.get("location") or []
    meta = {"investors": item["vc"]} if item.get("vc") else {}
    if item.get("company_href"):
        meta["profile"] = BASE + item["company_href"]
    return Job(
        source=NAME,
        title=title,
        company=company,
        url=href if href.startswith("https://") else BASE + href,
        location=" / ".join(locs),
        remote=True if any("remote" in l.lower() for l in locs) else None,
        posted_at=_date(item.get("date")),
        description="",  # detail pages need a login
        salary="",
        apply_url="",
        company_meta=meta,
    )


def fetch(cfg: dict) -> list[Job]:
    lookback = max(1, int(cfg.get("lookback_days", 1)))
    max_items = int(cfg.get("max_items", 100))
    since = datetime.now(timezone.utc) - timedelta(days=lookback)
    S = requests.Session()
    S.headers.update(HEADERS)
    items: dict[str, dict] = {}
    ok, newest = 0, None
    for q in cfg.get("queries") or []:
        phrase = '"' + q.replace("'", "").strip() + '"'
        for page in range(1, MAX_PAGES + 1):
            time.sleep(1.2)  # the site answers 429 when hit faster than about 1 request/s
            qs = ("pageno=%d&btn=1&kword=%s&jcat=%%25&dc=all&ldata=%%25&jt=1&d=50"
                  % (page, requests.utils.quote(phrase.replace(" ", "$$"), safe="$")))
            try:
                r = S.get(BASE + "job_search_results.php?" + qs, timeout=30)
                if r.status_code == 429:
                    time.sleep(8)
                    r = S.get(BASE + "job_search_results.php?" + qs, timeout=30)
                r.raise_for_status()
            except requests.RequestException as e:
                log.warning("ventureloop: %r p%d failed: %s", q, page, e)
                break
            ok += 1
            rows = parse_rows(r.text)
            for row in rows:
                items.setdefault(row["href"].split("&")[0], row)
                d = _date(row["date"])
                newest = max(newest, d) if newest and d else (d or newest)
            # newest first: stop paging once the page reaches past the window
            if len(rows) < 25 or not rows or (_date(rows[-1]["date"]) or since) < since:
                break
    if not ok:
        raise RuntimeError("ventureloop: every request failed")
    out = []
    for it in items.values():
        j = normalize(it)
        if j and (j.posted_at is None or j.posted_at >= since):
            out.append(j)
    log.info("ventureloop: %d rows, %d in window (newest row %s)", len(items), len(out),
             newest.date() if newest else None)
    return out[:max_items]
