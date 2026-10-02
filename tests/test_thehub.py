import json
from pathlib import Path

from radar.sources import thehub

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "thehub.json").read_text())


def test_normalize_fixture():
    jobs = [thehub.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "The Hub" and j.title and j.company
        assert j.url.startswith("https://thehub.io/jobs/")
    assert all(j.posted_at for j in jobs)
    assert sum(1 for j in jobs if len(j.description) > 200) >= 0.8 * len(jobs)
    assert any(j.company_meta.get("size") for j in jobs)
    assert not any("email" in i or "phone" in i for i in ITEMS)


def test_salary_and_oid():
    assert thehub._salary({"countryCode": "DK", "salary": "monthly_range",
                           "monthlySalaryRange": {"min": 45000, "max": 55000}}) == "DKK 45,000-55,000 / month"
    assert thehub._salary({"salary": "competitive"}) == ""
    assert thehub.oid_time("6abf725d0000000000000000").year == 2026


def test_normalize_rejects_missing():
    assert thehub.normalize({"title": "COO", "company": {}, "id": "x"}) is None
