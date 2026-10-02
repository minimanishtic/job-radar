"""Gates that decide whether a job is eligible at all: role family, seniority, location, JD clauses.

Each gate returns (ok, reason). Rejection reasons are logged so the filter can be audited.
"""
from __future__ import annotations

import re

from .models import Job

# ---------------------------------------------------------------- role family

FAMILIES = [
    # (family, weight 0-30, pattern)  first match wins, order matters
    ("Business Head", 30, r"\b(business|category|bu|vertical|p&l|pnl|revenue)\s+head\b|\bhead\b.{0,25}\b(business|category|categories|vertical|p&l)\b"
                          r"|\bgeneral manager\b|\bgm\b|\bcountry (manager|head|lead|director)\b|\bhead of (india|apac|asia)\b"
                          r"|\b(avp|vp|vice president|director)\b.{0,20}\b(business|category|categories|vertical)\b|\bbusiness (lead|leader)\b"
                          r"|\b(managing director|md)\b.{0,15}\b(india|apac|asia)\b|\bcategory (lead|director)\b"),
    ("BizOps", 26,        r"\b(head|director|vp|vice president|lead)\b.{0,25}\b(business operations|bizops|biz ops|strategy|strategy (&|and) operations|operations|ops)\b"
                          r"|\b(business operations|bizops|strategy (&|and) operations|strategy & ops|strat ?ops)\b.{0,15}\b(head|director|lead)\b"
                          r"|\bchief operating officer\b|\bcoo\b|\bchief business officer\b|\bcbo\b"),
    ("Chief of Staff", 22, r"\bchief of staff\b|\bfounder'?s'? office\b|\bfounders office\b|\boffice of the (ceo|founder)\b"),
    ("Growth", 18,        r"\b(head|director|vp|vice president)\b.{0,15}\bgrowth\b|\bgrowth (head|lead|director)\b"),
    ("AI Ops", 18,        r"\bai (transformation|strategy|operations|adoption|enablement)\b|\b(automation|ai|gtm|growth) systems\b"),
    ("Ops/Strategy (mid)", 12, r"\b(business operations|strategy (&|and) operations|bizops|category manager|operations manager|strategy manager)\b"),
]
_FAM = [(f, w, re.compile(p, re.I)) for f, w, p in FAMILIES]

# Titles that are never the target, whatever else they contain.
_TITLE_BLOCK = re.compile(
    r"\b(engineer|engineering|developer|scientist|data analyst|intern|internship|trainee|fresher|apprentice|"
    r"assistant|coordinator|recruiter|talent acquisition|accountant|nurse|physician|teacher|tutor|"
    r"driver|technician|cashier|clerk|receptionist|executive assistant|sales executive|account executive|"
    r"store|restaurant|hotel|resort|property|plant|warehouse|branch|site|factory|construction|hospital|clinic|"
    r"pharmacy|retail store|dealership|franchise owner|campus|school|walk-?in|garage|workshop|"
    r"inn|hilton|marriott|radisson|hyatt|accor|ihg|sheraton|novotel|taj|oberoi|hospitality|f&b|food and beverage|"
    r"rooms division|casino|cruise)\b", re.I)
# Functional heads (HR, finance, plant, legal...) share words like "GM"/"Head" but are not business roles.
_FUNCTIONAL = re.compile(
    r"\b(human resources?|hr|hrbp|people|industrial relations|corporate affairs|policy|legal|finance|financial|accounts|accounting|"
    r"tax|taxation|audit|compliance|procurement|purchase|sourcing|quality|production|manufacturing|maintenance|admin|"
    r"administration|facilities|treasury|payroll|it|cyber|security|engineering|r&d|regulatory|medical|clinical|credit|"
    r"underwriting|collections|risk|information technology|software|data|revops|revenue operations|marketing operations|customer success|technical|network|devops|security operations|clinical operations|machining|tooling|fabrication|mechanical|electrical|civil|investor relations|design|product design|content|editorial|legal)\b", re.I)
# "associate"/"analyst" alone are junior; "associate director"/"associate vice president" are fine.
_JUNIOR = re.compile(r"\b(associate|analyst|junior|jr\.?|entry level|executive)\b(?!\s+(director|vice president|vp|general manager))", re.I)
_SENIOR_HINT = re.compile(r"\b(head|director|vp|vice president|chief|general manager|gm|lead|principal|senior manager|avp)\b", re.I)


def role_family(job: Job) -> tuple[str, int] | None:
    t = job.title or ""
    if _TITLE_BLOCK.search(t) or _FUNCTIONAL.search(t):
        return None
    if _JUNIOR.search(t) and not re.search(r"\b(associate|assistant) (director|vice president|vp|general manager)\b", t, re.I):
        return None
    for fam, w, rx in _FAM:
        if rx.search(t):
            return fam, w
    return None


# ---------------------------------------------------------------- experience

_YEARS = re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(\d{1,2})?\s*\+?\s*(?:years|yrs)", re.I)


def experience_range(text: str) -> tuple[int, int] | None:
    """Smallest 'N+ years' / 'N-M years' requirement in the JD (first 3 hits)."""
    hits = []
    for m in list(_YEARS.finditer(text or ""))[:3]:
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo + 5
        if 1 <= lo <= 30 and lo <= hi:
            hits.append((lo, hi))
    return min(hits) if hits else None


# ---------------------------------------------------------------- location

INDIA = re.compile(
    r"\b(india|bharat|bengaluru|bangalore|gurgaon|gurugram|noida|greater noida|delhi|ncr|new delhi|faridabad|ghaziabad|"
    r"mumbai|navi mumbai|thane|pune|hyderabad|secunderabad|chennai|kolkata|ahmedabad|gandhinagar|vadodara|baroda|surat|rajkot|"
    r"jaipur|udaipur|chandigarh|mohali|panchkula|ludhiana|amritsar|kochi|cochin|trivandrum|thiruvananthapuram|kozhikode|"
    r"coimbatore|madurai|mysore|mysuru|mangalore|mangaluru|hubli|indore|bhopal|nagpur|nashik|aurangabad|lucknow|kanpur|"
    r"varanasi|prayagraj|allahabad|gorakhpur|dehradun|patna|ranchi|jamshedpur|bhubaneswar|cuttack|raipur|guwahati|"
    r"visakhapatnam|vizag|vijayawada|goa|panaji|"
    r"maharashtra|karnataka|tamil nadu|telangana|andhra pradesh|kerala|gujarat|rajasthan|uttar pradesh|haryana|punjab|"
    r"madhya pradesh|west bengal|bihar|odisha|jharkhand|assam|uttarakhand|chhattisgarh)\b", re.I)
# Indian job portals: a location there is India unless it names a foreign country.
INDIA_PORTALS = {"Naukri", "IIMJobs", "Instahyre"}
FOREIGN = re.compile(r"\b(usa|united states|us|uk|united kingdom|canada|australia|new zealand|germany|france|netherlands|"
                     r"ireland|singapore|dubai|uae|abu dhabi|saudi|riyadh|qatar|doha|kuwait|oman|bahrain|malaysia|"
                     r"europe|poland|japan|hong kong|london|new york|san francisco|toronto|sydney|melbourne|overseas|abroad|"
                     r"africa|nigeria|kenya|south africa|egypt|ghana|tanzania|uganda|ethiopia|zambia|mozambique|"
                     r"nepal|bangladesh|sri lanka|maldives|indonesia|vietnam|thailand|philippines|china|korea|"
                     r"italy|spain|switzerland|sweden|denmark|norway|finland|belgium|austria|portugal|mexico|brazil)\b", re.I)
REMOTE = re.compile(r"\b(remote|work from home|wfh|anywhere|distributed|worldwide|global)\b", re.I)
# Remote, but fenced to a region that excludes India.
REMOTE_FENCED = re.compile(
    r"remote[^.\n]{0,25}\b(us|u\.s\.|usa|united states|canada|north america|uk|united kingdom|europe|eu|emea|"
    r"latam|latin america|americas|germany|france|spain|netherlands|australia|nz|est|pst|cet)\b(?![^.\n]{0,25}\b(india|apac|asia|worldwide|anywhere|global))"
    r"|\b(us|usa|uk|eu|emea|canada|europe|americas|latam)\s*[-–(,]?\s*(only\s+)?remote\b", re.I)
# In a JD, "global" is too common to mean anything; only explicit hire-anywhere phrasing counts.
WORLDWIDE_JD = re.compile(r"\b(work from anywhere in the world|anywhere in the world|hire (talent )?(from )?anywhere|"
                          r"open to (candidates|applicants) (from )?(anywhere|worldwide|any country)|remote[- ](first|only),? (globally|worldwide)|"
                          r"fully remote,? (globally|worldwide)|(based|located) anywhere)\b", re.I)
ANYWHERE = re.compile(r"\b(anywhere|worldwide|global(ly)?|all countries|any country|any location|apac|asia)\b", re.I)

# JD clauses that make an India-based applicant ineligible. Checked against description + location.
_NEG = [
    r"\b(no|not offering|unable to (offer|provide)|cannot (offer|provide)|can ?not offer|does not (offer|provide)|do not (offer|provide)|don'?t (offer|provide)|won'?t (offer|provide)|will not (offer|provide))\b[^.\n]{0,30}\b(visa )?sponsor(ship)?",
    r"\b(not|unable to|cannot|can'?t|won'?t|will not|do not|does not|don'?t|are not able to)\s+(be able to\s+)?sponsor\b",
    r"\bnot eligible for (visa |immigration )?sponsorship\b",
    r"\bwithout (the need for |requiring |requirement of )?(current or future )?(visa |employer |employment )?sponsorship\b",
    r"\b(now or in the future )?requir(e|es|ing) (visa |immigration |employer )?sponsorship\b[^.\n]{0,40}\b(not|ineligible|unable)\b",
    r"\bmust (be |have )?(legally )?(authori[sz]ed|eligible|permitted) to work in\b(?![^.\n]{0,30}\bindia\b)",
    r"\b(legal |valid |existing |full |unrestricted )?right to work in (the )?(uk|u\.k\.|us|u\.s\.|usa|united states|eu|europe|germany|france|netherlands|ireland|spain|canada|australia|singapore|uae)\b",
    r"\b(us|u\.s\.|american|uk|british|eu|canadian|australian|singapore(an)?) (citizen|citizenship|national|passport|green card holder)s?\b[^.\n]{0,25}\b(only|required|must|mandatory)\b",
    r"\b(only|must)\b[^.\n]{0,25}\b(us|u\.s\.|uk|eu|canadian|australian) (citizens|nationals|residents)\b",
    r"\bgreen card\b|\bsecurity clearance\b|\b(active|secret|top secret) clearance\b|\bitar\b",
    r"\b(eu|european|schengen) (work permit|work authori[sz]ation|citizenship|passport)\b[^.\n]{0,20}\b(required|mandatory|must)\b",
    r"\blocal candidates only\b|\bonly (local|in-state) candidates\b",
    r"\bmust (currently |already )?(be |)(reside|residing|live|living|be based|be located|located|based)\b[^.\n]{0,8}\b(in|within)\b(?![^.\n]{0,40}\b(india|apac|asia)\b)",
    r"\b(candidates|applicants) (must|should) (currently |already )?(reside|be based|be located|live)\b(?![^.\n]{0,40}\b(india|apac|asia)\b)",
    r"\b(only|exclusively) (open to|accepting|considering|hiring) (candidates|applicants|people|those)\b[^.\n]{0,30}\b(based|located|residing|living) in\b(?![^.\n]{0,40}\b(india|apac|asia)\b)",
    r"\b(unable|not able) to (consider|hire|accept) (candidates|applicants|anyone)\b[^.\n]{0,30}\boutside\b",
    r"\b(no|not offering|not providing) relocation\b[^.\n]{0,40}\b(visa|sponsor)",
]
_NEG_RX = [re.compile(p, re.I) for p in _NEG]

_POS = [
    r"\bvisa sponsorship (is )?(available|provided|offered|possible|supported)\b",
    r"\b(we|will|can|happy to|able to)\s+(provide |offer )?(visa )?sponsor\b",
    r"\b(offer|offers|provide|provides|including|include|includes|with)\b[^.\n]{0,20}\b(visa sponsorship|relocation (support|assistance|package|bonus|allowance))\b",
    r"\brelocation (support|assistance|package|bonus|allowance)\b(?![^.\n]{0,15}\b(not|unavailable)\b)",
    r"\b(relocate you|help you relocate|support (your )?relocation|relocation (is |will be )?(provided|covered|available|offered))\b",
    r"\b(open to|welcome|hiring) (candidates|applicants|talent|people) (from )?(anywhere|worldwide|globally|all over the world|any country)\b",
    r"\b(hire anywhere|fully distributed team across|remote[- ]first, (globally|worldwide))\b",
]
_POS_RX = [re.compile(p, re.I) for p in _POS]


def jd_flags(text: str) -> tuple[list[str], list[str]]:
    """Return (blocking clauses found, supportive clauses found) as short snippets."""
    neg, pos = [], []
    for rx in _NEG_RX:
        m = rx.search(text)
        if m:
            neg.append(_snip(text, m))
    for rx in _POS_RX:
        m = rx.search(text)
        if m:
            pos.append(_snip(text, m))
    return neg, pos


def _snip(text: str, m: re.Match) -> str:
    a, b = max(0, m.start() - 20), min(len(text), m.end() + 20)
    return re.sub(r"\s+", " ", text[a:b]).strip()


def location_tag(job: Job) -> tuple[str | None, str]:
    """Classify eligibility for an India-based candidate.

    Returns (tag, reason). tag None means rejected.
    Tags: India | Remote | Visa/Relocation | Abroad-unclear
    """
    loc = job.location or ""
    desc = job.description or ""
    blob = f"{loc}\n{desc}"
    neg, pos = jd_flags(blob)
    meta_visa = str(job.company_meta.get("visa_sponsorship", "")).lower()
    if meta_visa in ("true", "yes", "1"):
        pos.append("portal flag: visa sponsorship")
    elif meta_visa in ("false", "no", "0"):
        neg.append("portal flag: no visa sponsorship")

    in_india = bool(INDIA.search(loc))
    remote = bool(job.remote) or bool(REMOTE.search(loc))
    foreign = bool(FOREIGN.search(loc))

    if job.source in INDIA_PORTALS:
        if foreign:
            # Overseas jobs on Indian portals are overwhelmingly immigration-agent listings.
            return None, f"overseas listing on {job.source} (agent spam pattern)"
        return ("Remote" if remote and not in_india else "India"), "India portal"
    if in_india:
        return "India", "India location"
    if neg:
        return None, f"JD blocks: {neg[0]}"
    # "Remote" plus a named foreign place (e.g. "Remote; San Francisco", "Denmark") usually means remote within
    # that country. Only call it global remote if the place is empty or explicitly worldwide/APAC.
    if remote and REMOTE_FENCED.search(blob) and not (INDIA.search(desc) or ANYWHERE.search(loc)):
        return None, "remote fenced to a non-India region"
    place = REMOTE.sub("", loc)
    place = re.sub(r"[^A-Za-z]+", " ", place).strip()
    if remote and place and not (ANYWHERE.search(loc) or WORLDWIDE_JD.search(desc)):
        remote = False
    if remote:
        if pos:
            return "Visa/Relocation" if any("sponsor" in p.lower() or "reloc" in p.lower() for p in pos) else "Remote", pos[0]
        return "Remote", "remote, no region fence found"
    if pos:
        return "Visa/Relocation", pos[0]
    if not loc.strip() and not desc.strip():
        return "Abroad-unclear", "no location or JD"
    return "Abroad-unclear", f"abroad ({loc[:40]}), JD silent on visa"


# ---------------------------------------------------------------- comp

_LPA = re.compile(r"(\d{1,3}(?:\.\d)?)\s*(?:-|–|to)?\s*(\d{1,3}(?:\.\d)?)?\s*(?:lpa|lakhs?|lacs?|l\b)", re.I)
_USD = re.compile(r"[$€£]\s?(\d{2,3})(?:,\d{3}|k)\s*(?:-|–|to)?\s*[$€£]?\s?(\d{2,3})?(?:,\d{3}|k)?", re.I)


def comp_band(salary: str) -> str:
    """'ok' (meets ₹30L / ~$60k), 'low' (clearly below), 'unknown'."""
    s = salary or ""
    m = _LPA.search(s)
    if m:
        hi = float(m.group(2) or m.group(1))
        return "ok" if hi >= 30 else "low" if hi < 24 else "unknown"
    m = _USD.search(s)
    if m:
        hi = int(m.group(2) or m.group(1))
        return "ok" if hi >= 60 else "low"
    return "unknown"
