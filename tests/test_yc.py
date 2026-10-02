import json
from pathlib import Path

from radar.sources import yc

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "yc.json").read_text())


def test_normalize_fixture():
    jobs = [yc.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Y Combinator" and j.title and j.company
        assert j.url.startswith("https://www.ycombinator.com/companies/")
        assert j.company_meta.get("investors") == "Y Combinator"
    assert sum(1 for j in jobs if j.posted_at) >= 0.8 * len(jobs)
    assert sum(1 for j in jobs if len(j.description) > 200) >= 0.8 * len(jobs)
    assert any(j.company_meta.get("visa") for j in jobs)


def test_age_days():
    assert yc.age_days("4 days") == 4
    assert yc.age_days("about 1 month") == 30
    assert yc.age_days("about 5 hours") < 1
    assert yc.age_days("less than a minute") == 0
    assert yc.age_days("") is None


def test_fallbacks():
    j = yc.normalize({"id": 5, "title": "Ops Lead", "companyName": "Acme", "createdAt": "2 days"})
    assert j.url == "https://www.workatastartup.com/jobs/5" and j.posted_at is not None
    assert yc.normalize({"id": 5, "title": "", "companyName": "Acme"}) is None
