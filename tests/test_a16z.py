import json
from pathlib import Path

from radar.sources import a16z

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "a16z.json").read_text())


def test_normalize_fixture():
    jobs = [a16z.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "a16z Jobs" and j.title and j.company
        assert j.url.startswith("https://jobs.a16z.com/jobs/")
        assert "$$" not in j.salary and "â" not in j.salary
    assert all(j.posted_at for j in jobs)
    assert sum(1 for j in jobs if len(j.description) > 200) >= 0.8 * len(jobs)
    assert any(j.company_meta.get("stage") for j in jobs)


def test_slug_url():
    it = {"company_slug": "anduril-industries", "ats_posting_id": "5251758007",
          "title": "Senior Financial Analyst - FP&A", "company_name": "Anduril"}
    assert a16z.job_url(it).endswith("/jobs/anduril-industries/5251758007--senior-financial-analyst-fp-a")


def test_window():
    assert a16z._window(1) == 1 and a16z._window(2) == 3 and a16z._window(99) == 30
