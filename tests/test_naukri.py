import json
from datetime import datetime, timezone
from pathlib import Path

from radar.sources import naukri
from radar.sources._reldate import parse_posted

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "naukri.json").read_text())
CFG = {"queries": ["Business Head", "Chief of Staff"], "lookback_days": 1, "max_items": 200}


def test_normalize_fixture():
    jobs = [naukri.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Naukri" and j.title and j.company
        assert j.url.startswith("https://www.naukri.com/")
        assert j.description
    assert sum(1 for j in jobs if j.posted_at) >= 0.8 * len(jobs)
    # createdDate is epoch ms UTC; createdDateText is the same instant in IST
    j0, i0 = jobs[0], ITEMS[0]
    ist = datetime.strptime(i0["createdDateText"], "%Y-%m-%d %H:%M:%S")
    assert abs((ist - j0.posted_at.replace(tzinfo=None)).total_seconds() - 19800) < 5


def test_salary_and_meta():
    jobs = [naukri.normalize(i) for i in ITEMS]
    assert all("Not Disclosed" not in j.salary for j in jobs)
    assert any(j.company_meta.get("industry") for j in jobs)


def test_normalize_rejects_missing():
    assert naukri.normalize({"title": "", "url": "https://x"}) is None
    assert naukri.normalize({"title": "X", "url": ""}) is None


def test_build_inputs():
    ins = naukri.build_inputs(CFG)
    assert [i["keywords"] for i in ins] == CFG["queries"]
    assert ins[0]["jobAge"] == "1" and ins[0]["experience"] == 10
    assert naukri.build_input({**CFG, "lookback_days": 5})["jobAge"] == "7"


def test_relative_dates():
    now = datetime(2026, 10, 2, 12, tzinfo=timezone.utc)
    assert parse_posted("Just now", now) == now
    assert parse_posted("Today", now) == now
    assert (now - parse_posted("2 days ago", now)).days == 2
    assert (now - parse_posted("30+ Days Ago", now)).days == 30
    assert parse_posted(1790928067007).year == 2026
