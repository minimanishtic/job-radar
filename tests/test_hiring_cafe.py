import json
import urllib.parse
from pathlib import Path

from radar.sources import hiring_cafe

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "hiring_cafe.json").read_text())
CFG = {"queries": ["Chief of Staff", "Business Head"], "lookback_days": 1, "max_items": 400}


def test_normalize_fixture():
    jobs = [hiring_cafe.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Hiring Cafe" and j.title and j.company
        assert j.url.startswith("https://hiring.cafe/job/")
        assert "<" not in j.description[:50]
        assert "visa_sponsorship" in j.company_meta
    assert sum(1 for j in jobs if j.posted_at) >= 0.9 * len(jobs)
    assert sum(1 for j in jobs if len(j.description) > 200) >= 0.7 * len(jobs)
    assert all(j.posted_at.tzinfo for j in jobs if j.posted_at)


def test_both_actor_shapes():
    srcs = {("v5_processed_job_data" in i) for i in ITEMS}
    assert srcs == {True, False}  # fixture covers primary + fallback shapes
    memo = [hiring_cafe.normalize(i) for i in ITEMS if "v5_processed_job_data" in i]
    assert all(j.posted_at and j.company_meta.get("seniority") for j in memo)


def test_normalize_rejects_missing():
    assert hiring_cafe.normalize({"title": "X"}) is None
    assert hiring_cafe.normalize({"job_information": {"title": "X"}}) is None


def test_build_input():
    i = hiring_cafe.build_input(CFG)
    assert len(i["startUrls"]) == 2 and i["postedWithinDays"] == 1 and i["includeDetails"]
    state = json.loads(urllib.parse.unquote(i["startUrls"][0]["url"].split("searchState=")[1]))
    assert state["searchQuery"] == "Chief of Staff"
    assert state["locations"][0]["address_components"][0]["short_name"] == "IN"
    assert "anywhere_in_world" in state["locations"][0]["options"]["flexible_regions"]
    fb = hiring_cafe.build_fallback_input(CFG)
    assert all(isinstance(u, str) for u in fb["startUrls"])
