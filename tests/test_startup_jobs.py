import json
from pathlib import Path

from radar.sources import startup_jobs

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "startup_jobs.json").read_text())
CFG = {"queries": ["Chief of Staff", "Business Head"], "lookback_days": 1, "max_items": 150}


def test_normalize_fixture():
    jobs = [startup_jobs.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Startup.jobs" and j.title and j.company
        assert j.url.startswith("https://startup.jobs/")
    assert all(j.posted_at for j in jobs)
    assert any(j.salary for j in jobs)


def test_build_input():
    inp = startup_jobs.build_input(CFG, "Chief of Staff")
    assert inp["keyword"] == "Chief of Staff" and inp["location"] == "Remote"
    assert 8 <= inp["results_wanted"] <= 50
