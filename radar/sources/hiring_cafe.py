"""Hiring Cafe (hiring.cafe / hiringcafe.com).

No free endpoint: /api/search-jobs sits behind a Cloudflare challenge and also
needs a signed app token, even inside a real browser. So we use Apify.

Primary actor: blackfalcondata/hiringcafe-scraper ($0.00115/job + $0.005 start).
We pass one hiring.cafe search URL per query (startUrls). The actor follows the
URL's searchState exactly, so we control it:
  * searchQuery = the phrase (hiring.cafe ignores jobTitleQuery in the URL)
  * locations = India with flexible_regions anywhere_in_continent/anywhere_in_world,
    so remote roles open to Asia/worldwide are included
  * dateFetchedPastNDays = a loose pre-filter on *fetch* date (not post date)
The actor's own postedWithinDays then filters on the estimated *posted* date and
sorts newest first. It fetches full descriptions (~90% non-empty in testing).

Fallback actor: memo23/apify-hiring-cafe-scraper ($0.00125/job), same URLs.
Its descriptions are often refused by Cloudflare (~55-60% filled in testing),
so it is only used if the primary fails. normalize() handles both output shapes.
"""
from __future__ import annotations

import json
import logging
import urllib.parse
from datetime import datetime, timedelta, timezone

from radar.apify import ApifyError, run_actor
from radar.models import Job, parse_date, strip_html

NAME = "Hiring Cafe"
ACTOR = "blackfalcondata/hiringcafe-scraper"
FALLBACK_ACTOR = "memo23/apify-hiring-cafe-scraper"

log = logging.getLogger(__name__)

_INDIA = {
    "formatted_address": "India",
    "types": ["country"],
    "geometry": {"location": {"lat": "20.5937", "lon": "78.9629"}},
    "id": "user_country",
    "address_components": [{"long_name": "India", "short_name": "IN", "types": ["country"]}],
    "options": {"flexible_regions": ["anywhere_in_continent", "anywhere_in_world"]},
}


def search_url(query: str, fetched_days: int, india: bool = True) -> str:
    state: dict = {"searchQuery": query, "dateFetchedPastNDays": fetched_days}
    if india:
        state["locations"] = [_INDIA]
    return "https://hiring.cafe/?searchState=" + urllib.parse.quote(json.dumps(state, separators=(",", ":")))


def _urls(cfg: dict) -> list[str]:
    days = max(1, int(cfg.get("lookback_days", 1)))
    fetched = days + 2  # fetch date >= post date; small slack for re-crawls
    urls = [search_url(q, fetched) for q in cfg.get("queries") or []]
    if cfg.get("global_search"):  # optional: no location (US-heavy; for visa/relocation hunting)
        urls += [search_url(q, fetched, india=False) for q in cfg.get("queries") or []]
    return urls


def build_input(cfg: dict) -> dict:
    return {
        "startUrls": [{"url": u} for u in _urls(cfg)],
        "postedWithinDays": max(1, int(cfg.get("lookback_days", 1))),
        "sortBy": "date",
        "maxResults": int(cfg.get("max_items", 400)),
        "includeDetails": True,
        "deliverWithoutDescription": True,  # keep the job even if the JD fetch times out
        "descriptionFormat": "all",
    }


def build_fallback_input(cfg: dict) -> dict:
    urls = _urls(cfg)
    return {
        "startUrls": urls,  # memo23 wants plain strings
        "maxItems": max(10, int(cfg.get("max_items", 400)) // max(1, len(urls))),  # applies per URL
        "enrichDescription": True,
    }


# ---------------------------------------------------------------- normalize


def _money(lo, hi, cur, freq) -> str:
    if not (lo or hi):
        return ""
    fmt = lambda v: f"{v:,.0f}" if isinstance(v, (int, float)) else str(v)
    rng = f"{fmt(lo)}-{fmt(hi)}" if lo and hi and lo != hi else fmt(lo or hi)
    return " ".join(x for x in (cur or "", rng, f"/{freq}" if freq else "") if x).strip()


def _remote(workplace: str | None, worldwide) -> bool | None:
    w = (workplace or "").lower()
    if not w:
        return True if worldwide else None
    return w == "remote"


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def _normalize_blackfalcon(item: dict) -> Job | None:
    title = (item.get("title") or "").strip()
    url = (item.get("portalUrl") or "").strip()
    if not title or not url.startswith("http"):
        return None
    desc = item.get("description") or ""
    if not desc and item.get("descriptionHtml"):
        desc = strip_html(item["descriptionHtml"])
    if len(desc) < 200 and item.get("requirementsSummary"):  # thin JD: append HC's AI summary
        desc = (desc + "\n\nRequirements (Hiring Cafe summary): " + item["requirementsSummary"]).strip()
    salary = item.get("salaryRange") or _money(item.get("salaryMin"), item.get("salaryMax"),
                                               item.get("salaryCurrency"), item.get("salaryFrequency"))
    loc = item.get("location") or (item.get("locationNormalized") or {}).get("display") or ""
    if item.get("workplaceType") == "Remote" and "remote" not in loc.lower():
        loc = f"{loc} (Remote)".strip()
    meta = _clean({
        "visa_sponsorship": item.get("visaSponsorship"),
        "relocation": item.get("relocationAssistance"),
        "worldwide_ok": item.get("isWorkplaceWorldwideOk"),
        "workplace_countries": item.get("workplaceCountries"),
        "workplace_type": item.get("workplaceType"),
        "seniority": item.get("seniorityLevel"),
        "min_yoe": item.get("minYearsExperience"),
        "min_mgmt_yoe": item.get("minManagementYears"),
        "role_type": item.get("roleType"),
        "job_category": item.get("jobCategory"),
        "stage": item.get("companyFundingType") or item.get("companyOrganizationType"),
        "size": item.get("companyEmployeeCount") or item.get("companySizeBucket"),
        "industry": ", ".join(item.get("companyIndustries") or []) or item.get("companySector"),
        "funding": _clean({
            "type": item.get("companyFundingType"),
            "amount": item.get("companyFundingAmount"),
            "year": item.get("companyFundingYear"),
            "investors": item.get("companyFundingInvestors"),
        }) or None,
        "hq_country": item.get("companyHqCountry"),
        "founded": item.get("companyYearFounded"),
        "tagline": item.get("companyTagline"),
        "website": item.get("companyWebsite"),
        "requirements_summary": item.get("requirementsSummary"),
        "repost": item.get("isRepost") or None,
    })
    return Job(
        source=NAME,
        title=title,
        company=(item.get("companyName") or item.get("company") or "").strip(),
        url=url,
        location=loc,
        remote=_remote(item.get("workplaceType"), item.get("isWorkplaceWorldwideOk")),
        posted_at=parse_date(item.get("postedDate")),
        description=desc.strip(),
        salary=salary,
        apply_url=item.get("applyUrl") or "",
        company_meta=meta,
    )


def _normalize_memo23(item: dict) -> Job | None:
    ji = item.get("job_information") or {}
    v = item.get("v5_processed_job_data") or {}
    co = item.get("enriched_company_data") or {}
    title = (ji.get("title") or ji.get("job_title_raw") or "").strip()
    rid = item.get("requisition_id")  # short id used by hiring.cafe/job/<id> (verified)
    if not title or not rid:
        return None
    desc = ji.get("descriptionText") or strip_html(ji.get("description") or "")
    if len(desc) < 200 and v.get("requirements_summary"):
        desc = (desc + "\n\nRequirements (Hiring Cafe summary): " + v["requirements_summary"]).strip()
    freq = v.get("listed_compensation_frequency") or ""
    key = (freq or "yearly").lower().replace(" ", "-")
    salary = _money(v.get(f"{key}_min_compensation"), v.get(f"{key}_max_compensation"),
                    v.get("listed_compensation_currency"), freq if v.get(f"{key}_min_compensation") else "")
    loc = v.get("formatted_workplace_location") or ""
    if v.get("workplace_type") == "Remote" and "remote" not in loc.lower():
        loc = f"{loc} (Remote)".strip()
    meta = _clean({
        "visa_sponsorship": v.get("visa_sponsorship"),
        "relocation": v.get("relocation_assistance"),
        "worldwide_ok": v.get("is_workplace_worldwide_ok"),
        "workplace_countries": v.get("workplace_countries"),
        "workplace_type": v.get("workplace_type"),
        "seniority": v.get("seniority_level"),
        "min_yoe": v.get("min_industry_and_role_yoe"),
        "min_mgmt_yoe": v.get("min_management_and_leadership_yoe"),
        "role_type": v.get("role_type"),
        "job_category": v.get("job_category"),
        "stage": co.get("latest_funding_type") or co.get("organization_type"),
        "size": co.get("nb_employees"),
        "industry": ", ".join(co.get("industries") or []) or v.get("company_sector_and_industry"),
        "funding": _clean({
            "type": co.get("latest_funding_type"),
            "amount": co.get("latest_funding_amount"),
            "year": co.get("latest_funding_year"),
            "investors": co.get("latest_funding_investors"),
        }) or None,
        "hq_country": co.get("hq_country"),
        "founded": co.get("year_founded"),
        "tagline": co.get("tagline") or v.get("company_tagline"),
        "website": co.get("homepage_uri") or v.get("company_website"),
        "requirements_summary": v.get("requirements_summary"),
    })
    return Job(
        source=NAME,
        title=title,
        company=(v.get("company_name") or co.get("name") or "").strip(),
        url=f"https://hiring.cafe/job/{rid}",
        location=loc,
        remote=_remote(v.get("workplace_type"), v.get("is_workplace_worldwide_ok")),
        posted_at=parse_date(v.get("estimated_publish_date_millis") or v.get("estimated_publish_date")),
        description=desc.strip(),
        salary=salary,
        apply_url=item.get("apply_url") or "",
        company_meta=meta,
    )


def normalize(item: dict) -> Job | None:
    """Accepts either actor's item shape."""
    if "v5_processed_job_data" in item or "job_information" in item:
        return _normalize_memo23(item)
    return _normalize_blackfalcon(item)


# -------------------------------------------------------------------- fetch


def fetch(cfg: dict) -> list[Job]:
    max_items = int(cfg.get("max_items", 400))
    try:
        items = run_actor(ACTOR, build_input(cfg), max_items=max_items * 2)
        fresh_filter = False  # primary already filtered on posted date
    except ApifyError as e:
        log.warning("Hiring Cafe primary actor failed (%s); trying %s", e, FALLBACK_ACTOR)
        items = run_actor(FALLBACK_ACTOR, build_fallback_input(cfg), max_items=max_items * 2)
        fresh_filter = True  # memo23 only filters on fetch date
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(cfg.get("lookback_days", 1))) + 1)
    seen, out = set(), []
    for job in (normalize(i) for i in items):
        if not job or job.url in seen:
            continue
        if fresh_filter and job.posted_at and job.posted_at < cutoff:
            continue
        seen.add(job.url)
        out.append(job)
    return out
