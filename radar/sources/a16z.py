"""a16z portfolio job board (jobs.a16z.com), direct and free. No Apify.

The board is no longer Consider-powered. It is a Next.js app (Convex backend), and the old
POST /api-boards/search-jobs endpoint is gone. What works:
  * GET /jobs?q=<query>&posted=<days> is server-rendered. The RSC payload carries
    `initialData` = {jobs[25], total, page, perPage, isDone}, already filtered by keyword
    and by "posted within N days".
  * Further pages come from the Next server action `loadMorePublicJobs`. Its action id
    changes on every deploy, so it is discovered at runtime from the page's JS chunks.
    If that fails we keep page 0 only.
  * The detail page /jobs/<company_slug>/<ats_posting_id>--<title-slug> renders the full
    JD in <div class="prose-job">. The slug must match, so it is rebuilt from the title.
Keyword search is fuzzy ("chief of staff" also matches "Chief Engineer"), so expect noise
for the downstream title filter.
"""
from __future__ import annotations

import json
import logging
import re
import time

import requests

from radar.models import Job, parse_date, strip_html

NAME = "a16z Jobs"

log = logging.getLogger(__name__)
BASE = "https://jobs.a16z.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
POSTED_WINDOWS = (1, 3, 7, 14, 30)
TIME_BUDGET_S = 170
PAUSE_S = 0.3
MAX_PAGES_PER_QUERY = 4
# Fuzzy search pulls in lots of engineering roles; drop those unless the title holds a query phrase.
ENG = re.compile(r"\b(engineer|engineering|developer|scientist|technician|machinist|electrician|"
                 r"inspector|researcher|designer|counsel|accountant|recruiter)\b", re.I)
BIZ = re.compile(r"\b(head|chief|director|vp|vice president|general manager|gm|lead|operations|"
                 r"business|strategy|growth|country|founder|bizops|revenue)\b", re.I)


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def job_url(item: dict) -> str:
    return f"{BASE}/jobs/{item['company_slug']}/{item['ats_posting_id']}--{slugify(item['title'])}"


def _salary(item: dict) -> str:
    if item.get("compensation_summary"):
        return str(item["compensation_summary"]).replace("$$", "$")
    lo, hi, cur, per = (item.get(k) for k in ("salary_min", "salary_max", "salary_currency", "salary_period"))
    if not lo and not hi:
        return ""
    rng = f"{lo:,}" if lo == hi or not hi else f"{lo or 0:,}-{hi:,}"
    return f"{cur or ''} {rng}{' / ' + per if per else ''}".strip()


def normalize(item: dict) -> Job | None:
    title = (item.get("title") or "").strip()
    company = (item.get("company_name") or "").strip()
    if not title or not company or not item.get("company_slug") or not item.get("ats_posting_id"):
        return None
    locs = item.get("locations") or ([item["location"]] if item.get("location") else [])
    remote = True if item.get("remote") else (False if item.get("remote") is False and not item.get("hybrid") else None)
    stage = item.get("company_stage") or (item.get("funding_stage") or {}).get("label")
    meta = {k: v for k, v in {
        "investors": "Andreessen Horowitz (a16z)",
        "stage": stage,
        "funding_stage": (item.get("funding_stage") or {}).get("label"),
        "size": item.get("company_band"),
        "industry": ", ".join(item.get("company_markets") or []) or None,
        "department": item.get("department") or item.get("role_category"),
        "workplace": item.get("workplace_type") or ("Hybrid" if item.get("hybrid") else None),
        "employment_type": item.get("employment_type"),
    }.items() if v}
    return Job(
        source=NAME,
        title=title,
        company=company,
        url=job_url(item),
        location=" / ".join(dict.fromkeys(locs)),
        remote=remote,
        posted_at=parse_date(item.get("posted_at")),
        description=strip_html(item.get("description_html") or ""),
        salary=_salary(item),
        apply_url=item.get("apply_url") or "",
        company_meta=meta,
    )


# ---------------------------------------------------------------- page parsing
def _rsc(html: str) -> str:
    out = []
    for m in re.finditer(r"self\.__next_f\.push\((\[.*?\])\)</script>", html, re.S):
        try:
            a = json.loads(m.group(1))
        except ValueError:
            continue
        if len(a) > 1 and isinstance(a[1], str):
            out.append(a[1])
    return "".join(out)


def _initial_data(html: str) -> dict:
    t = _rsc(html)
    i = t.find('{"initialData":')
    if i < 0:
        return {}
    obj, _ = json.JSONDecoder().raw_decode(t[i:])
    return obj.get("initialData") or {}


def _description(html: str) -> str:
    i = html.find('<div class="prose-job">')
    if i < 0:
        return ""
    j = html.find("</article>", i)
    return strip_html(html[i:j if j > 0 else i + 60000])


def _find_action_id(S: requests.Session, page_html: str) -> str | None:
    for c in sorted(set(re.findall(r'/_next/static/chunks/[A-Za-z0-9_.-]+\.js', page_html))):
        try:
            js = S.get(BASE + c, timeout=20).text
        except requests.RequestException:
            continue
        m = re.search(r'createServerReference\)\("([0-9a-f]{20,})"[^)]{0,200}?"loadMorePublicJobs"', js)
        if m:
            return m.group(1)
    return None


def _window(days: int) -> int:
    for w in POSTED_WINDOWS:
        if days <= w:
            return w
    return POSTED_WINDOWS[-1]


def fetch(cfg: dict) -> list[Job]:
    lookback = max(1, int(cfg.get("lookback_days", 1)))
    max_items = int(cfg.get("max_items", 200))
    posted = _window(lookback)
    t0 = time.time()
    S = requests.Session()
    S.headers.update(HEADERS)
    items: dict[str, dict] = {}
    action_id: str | None = None
    action_tried = False
    ok = 0

    for q in cfg.get("queries") or []:
        if len(items) >= max_items * 2 or time.time() - t0 > TIME_BUDGET_S * 0.4:
            break
        time.sleep(PAUSE_S)
        try:
            r = S.get(f"{BASE}/jobs", params={"q": q, "posted": posted}, timeout=30)
            r.raise_for_status()
            r.encoding = "utf-8"
            data = _initial_data(r.text)
        except (requests.RequestException, ValueError) as e:
            log.warning("a16z: query %r failed: %s", q, e)
            continue
        ok += 1
        for it in data.get("jobs") or []:
            items.setdefault(it["id"], it)
        page, done = data.get("page", 0), data.get("isDone", True)
        per = data.get("perPage", 25)
        while not done and page + 1 < MAX_PAGES_PER_QUERY and time.time() - t0 < TIME_BUDGET_S * 0.4:
            if not action_tried:
                action_tried = True
                action_id = _find_action_id(S, r.text)
                if not action_id:
                    log.warning("a16z: loadMorePublicJobs action id not found; page 0 only")
            if not action_id:
                break
            time.sleep(PAUSE_S)
            body = [{"q": q, "postedWithinDays": posted, "sort": "recent"}, {"page": page + 1, "limit": per}]
            try:
                rr = S.post(f"{BASE}/jobs", data=json.dumps(body), timeout=30, headers={
                    "Next-Action": action_id, "Accept": "text/x-component",
                    "Content-Type": "text/plain;charset=UTF-8"})
                rr.raise_for_status()
                rr.encoding = "utf-8"  # text/x-component comes without a charset
                line = next((ln for ln in rr.text.splitlines() if ln.startswith("1:")), "")
                more = json.loads(line[2:]) if line else {}
            except (requests.RequestException, ValueError) as e:
                log.warning("a16z: load-more failed for %r: %s", q, e)
                break
            got = more.get("jobs") or []
            for it in got:
                items.setdefault(it["id"], it)
            page, done = page + 1, more.get("isDone", True) or not got
    if not ok:
        raise RuntimeError("a16z: every search request failed")

    phrases = [q.lower() for q in cfg.get("queries") or []]

    def rank(it: dict) -> tuple:
        t = (it.get("title") or "").lower()
        exact = any(p in t for p in phrases)
        return (exact, bool(BIZ.search(t)), it.get("posted_at") or "")

    pool = [it for it in items.values()
            if not ENG.search(it.get("title") or "") or any(p in (it.get("title") or "").lower() for p in phrases)]
    ordered = sorted(pool, key=rank, reverse=True)[:max_items]
    out = []
    for it in ordered:
        if not it.get("description_html") and time.time() - t0 < TIME_BUDGET_S:
            time.sleep(PAUSE_S)
            try:
                d = S.get(job_url(it), timeout=25)
                if d.status_code == 200:
                    d.encoding = "utf-8"
                    it["description_html"] = _description(d.text)
            except requests.RequestException:
                pass
        j = normalize(it)
        if j:
            out.append(j)
    log.info("a16z: %d unique, %d returned (posted<=%dd)", len(items), len(out), posted)
    return out
