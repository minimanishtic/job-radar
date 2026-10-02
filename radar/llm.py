"""Optional AI review of shortlisted jobs. Runs only if ANTHROPIC_API_KEY is set.

For each job it answers two questions from the full JD:
  1. Can an India-based candidate realistically be hired? (catches visa/domicile clauses the regex missed)
  2. How well does the role fit this candidate's profile (0-10), in one line?
"""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .models import Job

PROFILE = (Path(__file__).resolve().parent.parent / "profile.md").read_text()

SYSTEM = f"""You screen job postings for one candidate. Be strict: a job only deserves a high fit score if this candidate would plausibly get an interview.

CANDIDATE PROFILE
{PROFILE}

ELIGIBILITY RULES (location and work authorization ONLY; never judge skills or fit here)
- Any role located in India is "eligible". Visa and relocation are irrelevant for India roles.
- Remote roles open to India, APAC, or worldwide are "eligible".
- "ineligible" ONLY when the JD explicitly says one of: no visa sponsorship; must already be authorized to work in / be a citizen or permanent resident of a non-India country; must already reside or be located in a region that excludes India; security clearance required. Quote that clause in eligibility_reason.
- A role abroad whose JD says nothing about visas or residency is "unclear", NOT ineligible. Being on-site abroad is not by itself a reason for "ineligible".
- A role abroad that offers visa sponsorship or relocation is "eligible".

FIT SCORE (0-10)
10 = the candidate's wedge exactly (P&L/business/category ownership, turnaround, 0-to-1 launches, ops leadership, AI-enabled efficiency) at Head/Director/GM level.
5 = adjacent (pure ops coordination, sales leadership, narrow growth-marketing).
0-2 = wrong function (engineering, paid-media specialist, finance/accounting, HR), wrong level, or needs domain credentials he lacks
(e.g. civil engineering degree, CA, medical licence).

Keep both reasons under 30 words. Refer to the person as "the candidate"."""

SCHEMA = {
    "type": "object",
    "properties": {
        "eligibility": {"type": "string", "enum": ["eligible", "ineligible", "unclear"]},
        "eligibility_reason": {"type": "string"},
        "fit": {"type": "integer"},
        "fit_reason": {"type": "string"},
    },
    "required": ["eligibility", "eligibility_reason", "fit", "fit_reason"],
    "additionalProperties": False,
}


USAGE = {"in": 0, "out": 0, "calls": 0}
_LOCK = threading.Lock()


def enabled() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def review(jobs: list[Job], model: str, effort: str = "low", workers: int = 6) -> dict[str, dict]:
    """Return {job.key: verdict}. Failures are skipped (job keeps its rule score)."""
    import anthropic

    client = anthropic.Anthropic()
    out_cfg = {"format": {"type": "json_schema", "schema": SCHEMA}}
    if "haiku" not in model:  # Haiku 4.5 rejects the effort parameter
        out_cfg["effort"] = effort

    def one(job: Job):
        user = (f"TITLE: {job.title}\nCOMPANY: {job.company}\nLOCATION: {job.location} (remote={job.remote})\n"
                f"SALARY: {job.salary or 'not stated'}\nCOMPANY INFO: {json.dumps(job.company_meta)[:600]}\n\n"
                f"JOB DESCRIPTION:\n{job.description or '(no description available)'}")
        try:
            resp = client.messages.create(
                model=model,
                max_tokens=2000,
                system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_config=out_cfg,
            )
            with _LOCK:
                USAGE["in"] += resp.usage.input_tokens + (resp.usage.cache_read_input_tokens or 0)
                USAGE["out"] += resp.usage.output_tokens
                USAGE["calls"] += 1
            if resp.stop_reason == "refusal":
                return job.key, None
            text = next(b.text for b in resp.content if b.type == "text")
            v = json.loads(text)
            v["fit"] = max(0, min(10, int(v["fit"])))
            return job.key, v
        except anthropic.RateLimitError:
            return job.key, None
        except (anthropic.APIStatusError, anthropic.APIConnectionError, StopIteration, ValueError, KeyError) as e:
            print(f"  llm: {job.company} / {job.title}: {type(e).__name__}: {str(e)[:120]}")
            return job.key, None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return {k: v for k, v in pool.map(one, jobs) if v}
