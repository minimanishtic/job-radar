import json
from pathlib import Path

from radar.sources import builtin

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "builtin.json").read_text())
CFG = {"queries": ["Chief of Staff", "Head of Business Operations"], "lookback_days": 1, "max_items": 150}


def test_normalize_fixture():
    jobs = [builtin.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Built In" and j.title and j.company
        assert j.url.startswith("https://builtin.com/job/")
        assert "<" not in j.description[:50]
    assert sum(1 for j in jobs if j.posted_at) >= 0.9 * len(jobs)
    assert sum(1 for j in jobs if len(j.description) > 200) >= 0.9 * len(jobs)
    assert any(j.remote for j in jobs)


def test_normalize_rejects_missing():
    assert builtin.normalize({"title": "X"}) is None


def test_build_input():
    i = builtin.build_input(CFG)
    assert i["searchQueries"] == CFG["queries"] and i["postedWithinDays"] == "1" and i["fetchDescription"]
    assert builtin.build_input({**CFG, "lookback_days": 5})["postedWithinDays"] == "7"
