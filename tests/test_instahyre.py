import json
from pathlib import Path

from radar.sources import instahyre

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "instahyre.json").read_text())


def test_normalize_fixture():
    jobs = [instahyre.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Instahyre" and j.title and j.company
        assert j.url.startswith("https://www.instahyre.com/job-")
        assert j.description
    # Instahyre has no posting date: only monitor-mode NEW rows get a first-seen stamp
    for item, j in zip(ITEMS, jobs):
        assert (j.posted_at is not None) == (item.get("changeType") == "NEW")
    assert sum(1 for j in jobs if j.posted_at) >= 5


def test_removed_and_missing_dropped():
    assert instahyre.normalize({**ITEMS[0], "changeType": "REMOVED"}) is None
    assert instahyre.normalize({"title": "X"}) is None


def test_experience_floor():
    assert not instahyre._senior_enough({"experienceMax": 2})
    assert instahyre._senior_enough({"experienceMax": 9})
    assert instahyre._senior_enough({})


def test_build_input():
    i = instahyre.build_input({"queries": [], "lookback_days": 1, "max_items": 150})
    assert i["monitorMode"] == "changes_only" and i["stateName"]
    assert len(i["keywords"]) <= 10 and i["maxItems"] == 500  # actor hard limit
