import json
from pathlib import Path

from radar.sources import wellfound

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "wellfound.json").read_text())
CFG = {"queries": ["Chief of Staff", "Head of Operations"], "lookback_days": 1, "max_items": 150}


def test_normalize_fixture():
    jobs = [wellfound.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Wellfound" and j.title and j.company
        assert j.url.startswith("https://wellfound.com/jobs/")
    assert sum(1 for j in jobs if j.posted_at) >= 0.9 * len(jobs)
    assert sum(1 for j in jobs if len(j.description) > 200) >= 0.8 * len(jobs)
    assert any(j.remote for j in jobs) and any(j.salary for j in jobs)


def test_normalize_rejects_missing():
    assert wellfound.normalize({"jobTitle": "X"}) is None


def test_build_input():
    i = wellfound.build_input(CFG)
    assert i["keyword"] == "Chief of Staff, Head of Operations"
    assert i["maxAgeMinutes"] == 1440 and i["sort"] == "newest"
