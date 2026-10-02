import json
from pathlib import Path

from radar.sources import iimjobs

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "iimjobs.json").read_text())
CFG = {"queries": ["Business Head", "Chief of Staff"], "lookback_days": 1, "max_items": 200}


def test_normalize_fixture():
    jobs = [iimjobs.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "IIMJobs" and j.title and j.company
        assert j.url.startswith("https://www.iimjobs.com/")
        assert j.description and "<" not in j.description[:50]
    assert sum(1 for j in jobs if j.posted_at) >= 0.8 * len(jobs)
    assert "Others" not in jobs[2].location and "Patalganga" in jobs[2].location


def test_normalize_rejects_missing():
    assert iimjobs.normalize({"title": "X"}) is None


def test_build_input():
    i = iimjobs.build_input(CFG)
    assert i["queries"] == CFG["queries"] and i["postedWithinDays"] == 1
    assert (i["minExperience"], i["maxExperience"]) == (8, 15)
    assert i["includeDescription"] is True and i["maxJobs"] == 200
