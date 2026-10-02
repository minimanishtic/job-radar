"""startups.gallery job board, direct and free. No Apify.

startups.gallery is a Framer site. Its /jobs page server-renders only the newest ~20 cards; the
whole board (~15k jobs) lives in Framer CMS collections that the browser downloads as binary
`.framercms` chunks from framerusercontent.com. Pipeline:
  1. GET https://startups.gallery/jobs, list the site's page modules (`/sites/<id>/<name>.<hash>.mjs`).
  2. Each CMS module embeds its collection's chunk URLs and schema (field ids). We pick the
     collections we need by their field ids (jobs, companies, industries, stages, work type,
     cities, countries, investors) and decode the chunks (simple big-endian format, see _Reader).
  3. Filter jobs by posted date (day granular) and by title (business/ops roles), then enrich the
     top N with company data and with the full JD pulled from the ATS behind the posting link
     (Ashby page JSON, Greenhouse boards-api, Lever postings API, else JSON-LD on the page).
There is no per-job page on startups.gallery, so `url` is the ATS posting link. The gallery has no
keyword search; queries are matched against titles locally.
"""
from __future__ import annotations

import json
import logging
import re
import struct
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import requests

from radar.models import Job, parse_date, strip_html

NAME = "Startup Gallery"

log = logging.getLogger(__name__)
BASE = "https://startups.gallery"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
TIME_BUDGET_S = 170
PAUSE_S = 0.3

# Framer field ids (stable per collection). Jobs fields also have a heuristic fallback.
F_JOB = {"company": "UaBVYr_sv", "slug": "pMBAGP9Xv", "title": "x30uPVvm4", "location": "yzpREi0ff",
         "posted": "j5XDPEJFq", "link": "sS0DwZlHW"}
F_CO = {"name": "Hz5ybQT2W", "tagline": "WsET03WPN", "industry": "y7M4ep5P5", "work_type": "CkxeKhZwu",
        "founded": "z20ulDO4A", "city": "RHdIF6qRs", "country": "lCGUcnZDf", "website": "kemtNe6N0",
        "careers": "lyNonTfdX", "stage": "bktyFInvd", "funding": "SgzO8aOJc", "investors": "Jv2Yv1ghy",
        "slug": "WsTtzg_fe"}
# collection kind -> (field id that identifies it, field id holding its display name)
LOOKUPS = {"industry": "VM32Djuwz", "stage": "DvMZqd5kE", "work_type": "zf5XQVj5g",
           "city": "bIyCga9Tn", "country": "DQL2p9mBC", "investor": "MoVEucazv"}

ENG = re.compile(r"\b(engineer|engineering|developer|scientist|technician|machinist|electrician|"
                 r"designer|researcher|counsel|attorney|paralegal|accountant|recruiter|sourcer|"
                 r"intern|internship|nurse|physician|clinician|pharmac\w*|welder|mechanic|"
                 r"assembler|driver|architect|devops|sre|qa)\b", re.I)
BIZ = re.compile(r"\b(head of|chief|director|vp|vice president|general manager|gm|country manager|"
                 r"managing director|operations|bizops|business|strategy|strategic|growth|founder|"
                 r"founding|commercial|revenue|expansion|launch|market lead|city lead|category|"
                 r"chief of staff|special projects|partnerships|program lead)\b", re.I)


# ---------------------------------------------------------------- framercms decoding
class _Reader:
    """Decoder for Framer CMS chunk files: u32 item count, then per item u16 field count and
    (u32-len utf8 key, u8 type tag, value) pairs. Type tags mirror Framer's runtime reader."""

    def __init__(self, b: bytes):
        self.b, self.p = b, 0

    def _u(self, fmt: str, n: int):
        v = struct.unpack(fmt, self.b[self.p:self.p + n])[0]
        self.p += n
        return v

    def _s(self) -> str:
        n = self._u(">I", 4)
        v = self.b[self.p:self.p + n].decode("utf-8", "replace")
        self.p += n
        return v

    def value(self):
        t = self._u(">B", 1)
        if t == 0:
            return None
        if t == 1:                       # array
            return [self.value() for _ in range(self._u(">H", 2))]
        if t == 2:                       # boolean
            return self._u(">B", 1) != 0
        if t in (3, 5, 6, 12):           # color, enum, file, string
            return self._s()
        if t == 4:                       # date, epoch ms
            return self._u(">q", 8)
        if t in (7, 10):                 # link, responsive image (JSON)
            s = self._s()
            try:
                return json.loads(s)
            except ValueError:
                return s
        if t == 8:                       # number
            return self._u(">d", 8)
        if t == 9:                       # object
            return {self._s(): self.value() for _ in range(self._u(">H", 2))}
        if t == 11:                      # rich text: pointer or inline string
            return self._u(">I", 4) if self._u(">b", 1) == 0 else self._s()
        if t == 13:                      # vector set item
            return self._u(">I", 4)
        raise ValueError(f"unknown framercms type {t} at {self.p}")

    def items(self) -> list[dict]:
        out = []
        for _ in range(self._u(">I", 4)):
            out.append({self._s(): self.value() for _ in range(self._u(">H", 2))})
        return out


def decode_chunk(b: bytes) -> list[dict]:
    return _Reader(b).items()


def _chunk_urls(module_js: str) -> list[str]:
    urls = []
    for name, mod in re.findall(r"new URL\(`\./([A-Za-z0-9_-]+-chunk-[A-Za-z0-9_-]+\.framercms)`,\s*`"
                                r"(https://framerusercontent\.com/modules/[^`]+)`\)", module_js):
        base = mod.rsplit("/", 1)[0].replace("/modules/", "/cms/")
        u = f"{base}/{name}"
        if u not in urls:
            urls.append(u)
    return urls


# ---------------------------------------------------------------- job field helpers
def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def _link(v) -> str:
    if isinstance(v, dict):
        v = v.get("url") or v.get("href") or ""
    v = (v or "").strip().strip('"')
    return v if v.startswith("http") else ""


def _infer_job_fields(it: dict) -> dict:
    """Fallback when Framer field ids change: guess roles from values."""
    m = {}
    sys_keys = {"id", "createdAt", "updatedAt", "nextItemId", "previousItemId"}
    strs = {k: v for k, v in it.items() if k not in sys_keys and isinstance(v, str)}
    for k, v in it.items():
        if k in sys_keys:
            continue
        if isinstance(v, int) and not isinstance(v, bool) and v > 1e12:
            m["posted"] = k
        elif _link(v) and "link" not in m and (not isinstance(v, str) or v.startswith(('"', "http"))):
            m["link"] = k
    slug_k = next((k for k, v in strs.items() if re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)+", v)), None)
    if slug_k:
        m["slug"] = slug_k
        slug = strs[slug_k]
        rest = {k: v for k, v in strs.items() if k not in (slug_k, m.get("link"))}
        co = next((k for k, v in rest.items() if slugify(v) and slug.startswith(slugify(v) + "-")), None)
        if co:
            m["company"] = co
            rest.pop(co)
        ti = max((k for k, v in rest.items() if slugify(v) and slugify(v) in slug),
                 key=lambda k: len(rest[k]), default=None)
        if ti:
            m["title"] = ti
            rest.pop(ti)
        if rest:
            m["location"] = next(iter(rest))
    return m


def _raw_job(it: dict, fields: dict) -> dict:
    return {
        "id": it.get("id"),
        "title": (it.get(fields.get("title", "")) or "").strip(),
        "company": (it.get(fields.get("company", "")) or "").strip(),
        "slug": it.get(fields.get("slug", "")) or "",
        "location": (it.get(fields.get("location", "")) or "").strip(),
        "posted_ms": it.get(fields.get("posted", "")),
        "link": _link(it.get(fields.get("link", ""))),
    }


# ---------------------------------------------------------------- normalize (pure)
def normalize(item: dict) -> Job | None:
    title = (item.get("title") or "").strip()
    company = (item.get("company") or "").strip()
    url = (item.get("link") or "").strip()
    if not title or not company or not url.startswith("https://"):
        return None
    co = item.get("company_info") or {}
    ats = item.get("ats") or {}
    location = item.get("location") or ats.get("location") or ""
    workplace = (ats.get("workplace") or "").lower()
    remote = None
    if workplace == "remote" or re.search(r"\bremote\b", location, re.I):
        remote = True
    elif workplace in ("onsite", "on-site", "hybrid"):
        remote = False
    meta = {k: v for k, v in {
        "stage": co.get("stage"),
        "funding": co.get("funding"),
        "investors": ", ".join(co.get("investors") or []) or None,
        "industry": co.get("industry"),
        "founded": co.get("founded"),
        "hq": ", ".join(x for x in (co.get("city"), co.get("country")) if x) or None,
        "work_type": co.get("work_type"),
        "website": co.get("website"),
        "tagline": co.get("tagline"),
        "gallery_url": f"{BASE}/companies/{co['slug']}" if co.get("slug") else None,
        "department": ats.get("department"),
        "employment_type": ats.get("employment_type"),
        "workplace": ats.get("workplace"),
        "ats": ats.get("source"),
    }.items() if v}
    posted = parse_date(item.get("posted_ms")) or parse_date(ats.get("published_at"))
    return Job(
        source=NAME,
        title=title,
        company=company,
        url=url,
        location=location,
        remote=remote,
        posted_at=posted,
        description=strip_html(ats.get("description_html") or ""),
        salary=ats.get("salary") or "",
        apply_url=ats.get("apply_url") or "",
        company_meta=meta,
    )


# ---------------------------------------------------------------- ATS enrichment
def _ashby(S: requests.Session, url: str) -> dict:
    r = S.get(url, timeout=20)
    r.raise_for_status()
    i = r.text.find("window.__appData = ")
    if i < 0:
        return {}
    data, _ = json.JSONDecoder().raw_decode(r.text[i + len("window.__appData = "):])
    p = data.get("posting") or {}
    wp = p.get("workplaceType") or ("Remote" if p.get("isRemote") else None)
    return {"source": "ashby", "description_html": p.get("descriptionHtml") or "",
            "salary": p.get("scrapeableCompensationSalarySummary") or p.get("compensationTierSummary") or "",
            "location": " / ".join([p.get("locationName") or ""] + list(p.get("secondaryLocationNames") or [])).strip(" /"),
            "workplace": wp, "department": p.get("departmentName"),
            "employment_type": p.get("employmentType"), "published_at": p.get("publishedDate"),
            "apply_url": url.rstrip("/") + "/application"}


def _greenhouse(S: requests.Session, board: str, jid: str) -> dict:
    r = S.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}", timeout=20)
    r.raise_for_status()
    d = r.json()
    import html as _h
    return {"source": "greenhouse", "description_html": _h.unescape(d.get("content") or ""),
            "location": (d.get("location") or {}).get("name") or "",
            "department": ", ".join(x.get("name", "") for x in d.get("departments") or []) or None,
            "published_at": d.get("first_published") or d.get("updated_at"),
            "apply_url": d.get("absolute_url") or ""}


def _lever(S: requests.Session, host: str, co: str, jid: str) -> dict:
    api = "https://api.eu.lever.co" if ".eu." in host else "https://api.lever.co"
    r = S.get(f"{api}/v0/postings/{co}/{jid}", timeout=20)
    r.raise_for_status()
    d = r.json()
    parts = [d.get("description") or ""]
    for lst in d.get("lists") or []:
        parts.append(f"<h3>{lst.get('text', '')}</h3><ul>{lst.get('content', '')}</ul>")
    parts.append(d.get("additional") or "")
    cats = d.get("categories") or {}
    sal = d.get("salaryRange") or {}
    salary = (f"{sal.get('currency', '')} {sal.get('min', 0):,}-{sal.get('max', 0):,} / {sal.get('interval', '')}"
              if sal.get("min") else "")
    return {"source": "lever", "description_html": "\n".join(parts), "salary": salary.strip(),
            "location": cats.get("location") or "", "workplace": d.get("workplaceType"),
            "department": cats.get("team") or cats.get("department"),
            "employment_type": cats.get("commitment"), "published_at": d.get("createdAt"),
            "apply_url": d.get("applyUrl") or ""}


def _jsonld(S: requests.Session, url: str) -> dict:
    r = S.get(url, timeout=20)
    r.raise_for_status()
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', r.text, re.S):
        try:
            d = json.loads(block)
        except ValueError:
            continue
        for x in d if isinstance(d, list) else [d]:
            if isinstance(x, dict) and x.get("@type") == "JobPosting":
                return {"source": "jsonld", "description_html": x.get("description") or "",
                        "published_at": x.get("datePosted")}
    return {}


def enrich_ats(S: requests.Session, link: str, careers: str = "") -> dict:
    u = urlparse(link)
    host, parts = u.netloc.lower(), [p for p in u.path.split("/") if p]
    if host == "jobs.ashbyhq.com" and len(parts) >= 2:
        return _ashby(S, link)
    if "greenhouse.io" in host and "jobs" in parts:
        i = parts.index("jobs")
        if i >= 1 and i + 1 < len(parts):
            return _greenhouse(S, parts[i - 1], parts[i + 1])
    if "lever.co" in host and len(parts) >= 2:
        return _lever(S, host, parts[0], parts[1])
    gh = parse_qs(u.query).get("gh_jid")
    if gh and careers and "greenhouse.io" in careers:
        board = [p for p in urlparse(careers).path.split("/") if p]
        if board:
            try:
                return _greenhouse(S, board[0], gh[0])
            except (requests.RequestException, ValueError):
                pass
    return _jsonld(S, link)


# ---------------------------------------------------------------- fetch
def _load_collections(S: requests.Session) -> dict[str, list[dict]]:
    r = S.get(f"{BASE}/jobs", timeout=30)
    r.raise_for_status()
    mods = sorted(set(re.findall(r"https://framerusercontent\.com/sites/[A-Za-z0-9]+/[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.mjs",
                                 r.text)))
    want = {"jobs": F_JOB["link"], "companies": F_CO["name"], **LOOKUPS}
    cols: dict[str, list[dict]] = {}
    fallback_jobs: list[str] = []
    for m in mods:
        if re.search(r"/(framer|react|motion|rolldown-runtime|script_main)\.", m):
            continue
        try:
            js = S.get(m, timeout=30).text
        except requests.RequestException:
            continue
        urls = _chunk_urls(js)
        if not urls:
            continue
        kind = next((k for k, fid in want.items() if f"{fid}:{{isNullable" in js), None)
        if kind is None and "type:m.Link" in js and "type:m.Date" in js and len(urls) > len(fallback_jobs):
            fallback_jobs = urls
        if kind is None or kind in cols:
            continue
        items = []
        for u in urls:
            items += decode_chunk(S.get(u, timeout=60).content)
        cols[kind] = items
    if "jobs" not in cols and fallback_jobs:
        log.warning("startups.gallery: jobs field ids changed; using heuristic collection")
        cols["jobs"] = [x for u in fallback_jobs for x in decode_chunk(S.get(u, timeout=60).content)]
    return cols


def _company_index(cols: dict) -> dict[str, dict]:
    names = {k: {it["id"]: it.get(fid) for it in cols.get(k, [])} for k, fid in LOOKUPS.items()}
    out = {}
    for c in cols.get("companies", []):
        name = (c.get(F_CO["name"]) or "").strip()
        if not name:
            continue
        info = {
            "name": name,
            "tagline": c.get(F_CO["tagline"]),
            "industry": names["industry"].get(c.get(F_CO["industry"])),
            "stage": names["stage"].get(c.get(F_CO["stage"])),
            "work_type": names["work_type"].get(c.get(F_CO["work_type"])),
            "city": names["city"].get(c.get(F_CO["city"])),
            "country": names["country"].get(c.get(F_CO["country"])),
            "investors": [n for n in (names["investor"].get(i) for i in c.get(F_CO["investors"]) or []) if n],
            "founded": c.get(F_CO["founded"]),
            "funding": c.get(F_CO["funding"]),
            "website": _link(c.get(F_CO["website"])),
            "careers": _link(c.get(F_CO["careers"])),
            "slug": c.get(F_CO["slug"]),
        }
        out[name.lower()] = {k: v for k, v in info.items() if v}
    return out


def fetch(cfg: dict) -> list[Job]:
    lookback = max(1, int(cfg.get("lookback_days", 1)))
    max_items = int(cfg.get("max_items", 200))
    phrases = [q.lower() for q in cfg.get("queries") or []]
    t0 = time.time()
    S = requests.Session()
    S.headers.update(HEADERS)

    cols = _load_collections(S)
    if not cols.get("jobs"):
        raise RuntimeError("startups.gallery: jobs collection not found")
    sample = cols["jobs"][0]
    fields = F_JOB if all(F_JOB[k] in sample for k in ("title", "company", "link")) else _infer_job_fields(sample)
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff_ms = int((today - timedelta(days=lookback)).timestamp() * 1000)
    jobs = [_raw_job(it, fields) for it in cols["jobs"]]
    recent = [j for j in jobs if j["title"] and j["link"] and (j["posted_ms"] or 0) >= cutoff_ms]

    def keep(j: dict) -> bool:
        t = j["title"].lower()
        return any(p in t for p in phrases) or (bool(BIZ.search(t)) and not ENG.search(t))

    def rank(j: dict) -> tuple:
        t = j["title"].lower()
        return (any(p in t for p in phrases), bool(re.search(r"head|chief|director|general manager|vp|lead", t)),
                j["posted_ms"] or 0)

    pool = sorted((j for j in recent if keep(j)), key=rank, reverse=True)[:max_items]
    companies = _company_index(cols)
    out = []
    for j in pool:
        co = companies.get(j["company"].lower(), {})
        j["company_info"] = co
        if time.time() - t0 < TIME_BUDGET_S:
            time.sleep(PAUSE_S)
            try:
                j["ats"] = enrich_ats(S, j["link"], co.get("careers", ""))
            except (requests.RequestException, ValueError) as e:
                log.debug("startups.gallery: JD fetch failed for %s: %s", j["link"], e)
        job = normalize(j)
        if job:
            out.append(job)
    log.info("startups.gallery: %d jobs total, %d in %dd, %d business-like, %d returned",
             len(jobs), len(recent), lookback, sum(1 for j in recent if keep(j)), len(out))
    return out
