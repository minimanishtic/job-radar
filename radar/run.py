"""Daily pipeline: fetch -> freshness -> gates -> dedup -> score -> AI review -> cap -> sheet.

Usage:
  python -m radar.run                 # full run, pushes to the sheet if SHEET_WEBHOOK_URL is set
  python -m radar.run --dry-run       # no sheet push, no state write
  python -m radar.run --only remotive,yc
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import sys
import time
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from concurrent.futures import ThreadPoolExecutor

from . import apify, filters, llm, sheet
from .models import Job, norm
from .score import score

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "seen.json"
OUT = ROOT / "output"
IST = timezone(timedelta(hours=5, minutes=30))


def load_seen() -> dict[str, str]:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_seen(seen: dict[str, str], today: str, keep_days: int = 60) -> None:
    cutoff = (datetime.fromisoformat(today) - timedelta(days=keep_days)).date().isoformat()
    seen = {k: v for k, v in seen.items() if v >= cutoff}
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(seen, sort_keys=True, indent=0))


def fetch_one(slug: str, scfg: dict, cfg: dict) -> tuple[list[Job], dict]:
    t0 = time.time()
    entry = {"source": slug, "fetched": 0, "error": ""}
    got: list[Job] = []
    try:
        mod = importlib.import_module(f"radar.sources.{slug}")
        got = mod.fetch({**scfg, "queries": cfg["queries"], "lookback_days": cfg["lookback_days"],
                         "max_items": scfg.get("max_items", 200)})
        for j in got:
            j.sources = [j.source]
        entry["fetched"] = len(got)
    except Exception as e:  # one broken portal must never kill the run
        entry["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        traceback.print_exc()
    entry["secs"] = round(time.time() - t0)
    print(f"[{slug}] {entry}", flush=True)
    return got, entry


def fetch_all(cfg: dict, only: set[str] | None) -> tuple[list[Job], list[dict]]:
    todo = [(s, c) for s, c in cfg["sources"].items() if c.get("enabled") and (not only or s in only)]
    jobs, log = [], []
    with ThreadPoolExecutor(max_workers=len(todo) or 1) as pool:
        for got, entry in pool.map(lambda sc: fetch_one(sc[0], sc[1], cfg), todo):
            jobs.extend(got)
            log.append(entry)
    return jobs, log


def merge(a: Job, b: Job) -> Job:
    """Keep the record with the richer JD; union sources; keep earliest post date."""
    keep, other = (a, b) if len(a.description) >= len(b.description) else (b, a)
    keep.sources = sorted(set(a.sources) | set(b.sources))
    dates = [d for d in (a.posted_at, b.posted_at) if d]
    keep.posted_at = min(dates) if dates else None
    keep.salary = keep.salary or other.salary
    keep.apply_url = keep.apply_url or other.apply_url
    keep.company_meta = {**other.company_meta, **keep.company_meta}
    keep.extra_links = getattr(a, "extra_links", {}) | getattr(b, "extra_links", {}) | {a.source: a.url, b.source: b.url}
    return keep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", default="")
    args = ap.parse_args(argv)

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    now = datetime.now(timezone.utc)
    today = now.astimezone(IST).date().isoformat()
    only = set(filter(None, args.only.split(","))) or None
    seen = load_seen()

    raw, srclog = fetch_all(cfg, only)
    stats = Counter(fetched=len(raw))
    rejects = defaultdict(list)

    # 1. Freshness: portals sometimes ignore their own date filter.
    max_age = timedelta(days=cfg["lookback_days"] + 1.5)
    fresh = []
    for j in raw:
        if j.posted_at and now - j.posted_at > max_age:
            stats["too_old"] += 1
            continue
        fresh.append(j)

    # 2. Gates: role family, location/JD eligibility, comp floor.
    passed = []
    for j in fresh:
        fam = filters.role_family(j)
        if not fam:
            stats["wrong_role"] += 1
            rejects["wrong_role"].append(f"{j.title} @ {j.company}")
            continue
        j.family, fam_w = fam
        exp = filters.experience_range(j.description)
        if exp and exp[0] < 5 and not re.search(r"\b(head|director|vp|vice president|chief|general manager)\b", j.title, re.I):
            stats["too_junior"] += 1
            rejects["too_junior"].append(f"{j.title} @ {j.company} ({exp[0]}+ yrs)")
            continue
        tag, why = filters.location_tag(j)
        if not tag:
            stats["location_blocked"] += 1
            rejects["location_blocked"].append(f"{j.title} @ {j.company} [{j.location}] -> {why}")
            continue
        j.loc_tag = tag
        if tag != "India":
            j.reasons.append(why)
        if filters.comp_band(j.salary) == "low":
            stats["comp_below_floor"] += 1
            rejects["comp_below_floor"].append(f"{j.title} @ {j.company} [{j.salary}]")
            continue
        j._fam_w = fam_w
        passed.append(j)

    # 3. Dedup across portals, then drop anything already sent on a previous day.
    by_key: dict[str, Job] = {}
    for j in passed:
        by_key[j.key] = merge(by_key[j.key], j) if j.key in by_key else j
    stats["cross_portal_dupes"] = len(passed) - len(by_key)
    new = [j for k, j in by_key.items() if k not in seen]
    stats["already_sent"] = len(by_key) - len(new)

    # 4. Rule score.
    for j in new:
        j.score = score(j, j._fam_w, now)
    new.sort(key=lambda j: j.score, reverse=True)

    # 5. AI review of the top slice (eligibility + fit). Rule score alone if no key.
    ai_cfg = cfg.get("ai", {})
    if llm.enabled() and ai_cfg.get("enabled", True):
        pool = new[: ai_cfg.get("review_top", 120)]
        verdicts = llm.review(pool, model=ai_cfg.get("model", "claude-opus-5"), effort=ai_cfg.get("effort", "low"))
        stats["ai_reviewed"] = len(verdicts)
        kept = []
        for j in new:
            v = verdicts.get(j.key)
            if v:
                if v["eligibility"] == "ineligible":
                    stats["ai_ineligible"] += 1
                    rejects["ai_ineligible"].append(f"{j.title} @ {j.company} -> {v['eligibility_reason']}")
                    continue
                if v["eligibility"] == "eligible" and j.loc_tag == "Abroad-unclear":
                    j.loc_tag = "Visa/Relocation"
                j.score = round(0.55 * j.score + 4.5 * v["fit"], 1)
                j.ai_fit = v["fit"]
                j.reasons.insert(0, f"AI fit {v['fit']}/10: {v['fit_reason']}")
            else:
                j.score = round(j.score * 0.8, 1)  # unreviewed jobs can't outrank reviewed ones on a tie
            kept.append(j)
        new = sorted(kept, key=lambda j: j.score, reverse=True)

    # 6. Cap with diversity: max 2 roles per company in Today.
    today_rows, backlog, per_co = [], [], Counter()
    abroad_cap, abroad_n = cfg.get("max_abroad_unclear_today", 10), 0
    for j in new:
        co = norm(j.company)[:12]  # prefix catches name variants of one employer
        weak_fit = getattr(j, "ai_fit", 10) <= cfg.get("ai", {}).get("min_fit_for_today", 3)
        abroad_full = j.loc_tag == "Abroad-unclear" and abroad_n >= abroad_cap
        if len(today_rows) < cfg["daily_cap"] and j.score >= cfg["min_score"] and per_co[co] < 2 and not weak_fit and not abroad_full:
            today_rows.append(j)
            per_co[co] += 1
            abroad_n += j.loc_tag == "Abroad-unclear"
        else:
            backlog.append(j)
    backlog = backlog[: cfg.get("backlog_cap", 150)]
    stats["today"], stats["backlog"] = len(today_rows), len(backlog)

    usd = round(sum(r["usd"] for r in apify.LAST_RUN.values()), 3)
    runlog_actors = {a: round(r["usd"], 4) for a, r in apify.LAST_RUN.items()}
    runlog = {"date": today, "ran_at": now.isoformat(), "stats": dict(stats), "sources": srclog, "apify_usd": usd, "apify_by_actor": runlog_actors,
              "ai_tokens": dict(llm.USAGE)}
    print(json.dumps(runlog, indent=1))

    OUT.mkdir(exist_ok=True)
    (OUT / f"{today}.json").write_text(json.dumps({
        "runlog": runlog,
        "today": [j.to_dict() for j in today_rows],
        "backlog": [j.to_dict() for j in backlog],
        "rejects": {k: v[:200] for k, v in rejects.items()},
    }, indent=1, default=str))

    if args.dry_run:
        return 0
    if os.environ.get("SHEET_WEBHOOK_URL"):
        sheet.push(today, today_rows, backlog, runlog)
    for j in today_rows + backlog:
        seen[j.key] = today
    save_seen(seen, today)
    return 0


if __name__ == "__main__":
    sys.exit(main())
