"""0-100 score, weighted like the playbook's prioritisation formula.

  Role fit        30  title family + seniority (Business Head lane is 60% of effort)
  Urgency         25  how fresh the posting is (fresh = fewer applicants, faster reply)
  Comp            20  disclosed pay vs the ₹30L fixed floor
  Eligibility     15  India > global remote > visa/relocation > abroad-unclear
  Company quality 10  VC-backed / funded / target segment; tiny unfunded shops lose points
  + up to 5 bonus for warm-path companies (PW/Unacademy diaspora).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from .filters import comp_band, experience_range
from .models import Job, norm

ELIG = {"India": 15, "Remote": 12, "Visa/Relocation": 11, "Abroad-unclear": 3}

VC_SOURCES = {"Y Combinator", "a16z Jobs", "Wellfound", "VentureLoop", "Startup.jobs"}

SEGMENT = re.compile(r"\b(edtech|education|learning|upskilling|skilling|consumer|d2c|quick ?commerce|q-?commerce|e-?commerce|"
                     r"marketplace|fintech|payments|lending|saas|b2b|ai|subscription|retail tech|logistics)\b", re.I)

# Warm doors named in the playbook / memory. Normalized via models.norm.
WARM = {norm(c) for c in [
    "Zepto", "Blinkit", "Cred", "Meesho", "Scaler", "InterviewBit", "Eruditus", "Emeritus", "Groww", "Razorpay",
    "PhysicsWallah", "Physics Wallah", "PW", "Unacademy", "Swiggy", "Zomato", "Eternal", "Flipkart", "upGrad",
    "Simplilearn", "Vedantu", "BYJU'S", "Testbook", "Adda247", "Masters' Union", "Tetr", "SuperHyre",
]}


def score(job: Job, family_weight: int, now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    reasons = []

    # Role fit (30)
    role = float(family_weight)
    t = job.title.lower()
    if re.search(r"\b(head|director|vp|vice president|chief|general manager|gm|country manager)\b", t):
        role = min(30, role + 2)
    elif re.search(r"\bmanager\b", t) and not re.search(r"\bgeneral manager\b", t):
        role *= 0.6
        reasons.append("manager-level title")
    if re.search(r"\b(sales|business development|bd|bizdev)\b", t):
        role *= 0.7
        reasons.append("sales/BD-led role")
    exp = experience_range(job.description)
    if exp:
        lo, _hi = exp
        if lo > 16:
            role *= 0.5
            reasons.append(f"asks {lo}+ yrs")
        elif lo < 5:
            role *= 0.6
            reasons.append(f"junior band ({lo}+ yrs)")

    # Urgency (25)
    if job.posted_at:
        age_h = (now - job.posted_at).total_seconds() / 3600
        urg = 25 if age_h <= 24 else 20 if age_h <= 48 else 14 if age_h <= 72 else 8 if age_h <= 24 * 7 else 2
    else:
        urg = 12
        reasons.append("post date unknown")

    # Comp (20)
    band = comp_band(job.salary)
    comp = {"ok": 20, "unknown": 11, "low": 0}[band]
    if band == "ok":
        reasons.append(f"pay {job.salary[:30]}")

    # Eligibility (15)
    elig = ELIG.get(job.loc_tag, 0)

    # Company quality (10)
    q = 5
    meta = " ".join(str(v) for v in job.company_meta.values()).lower()
    if set(job.sources) & VC_SOURCES or re.search(r"series [a-e]|seed|venture|backed|funded|unicorn|yc\b|y combinator", meta):
        q += 3
    if SEGMENT.search(f"{meta} {job.description[:1500]}"):
        q += 2
    size = job.company_meta.get("size") or job.company_meta.get("employees")
    if size and re.match(r"^\s*(1|2|5)\s*[-–]\s*(10|5|9)\b", str(size)):
        q -= 5
        reasons.append("tiny company")

    warm = 5 if norm(job.company) in WARM else 0
    if warm:
        reasons.insert(0, "warm path company")

    total = role + urg + comp + elig + q + warm
    if job.loc_tag == "Abroad-unclear":
        total *= 0.75  # abroad with no visa signal: keep, but it must be exceptional to make Today
        reasons.append("abroad, visa unknown")
    job.reasons = reasons + job.reasons
    return round(min(100.0, total), 1)
