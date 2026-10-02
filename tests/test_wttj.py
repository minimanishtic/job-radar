import json
from pathlib import Path

from radar.sources import wttj

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "wttj.json").read_text())
CFG = {"queries": ["Chief of Staff", "Head of Growth"], "lookback_days": 1, "max_items": 150}


def test_normalize_fixture():
    jobs = [wttj.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Welcome to the Jungle" and j.title and j.company
        assert j.url.startswith("https://www.welcometothejungle.com/")
        assert "<" not in j.description[:50] and j.location
    assert sum(1 for j in jobs if j.posted_at) >= 0.9 * len(jobs)
    assert sum(1 for j in jobs if len(j.description) > 200) >= 0.9 * len(jobs)
    assert any(j.remote for j in jobs)


def test_normalize_rejects_missing():
    assert wttj.normalize({"name": "X"}) is None


def test_build_input():
    i = wttj.build_input(CFG, "Head of Growth")
    assert i["query"] == "Head of Growth" and i["datePosted"] == "1" and i["includeDetails"]
    assert i["searchOnlyInJobTitle"] and i["sortBy"] == "date"
