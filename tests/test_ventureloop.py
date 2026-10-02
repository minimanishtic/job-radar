import json
from pathlib import Path

from radar.sources import ventureloop

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "ventureloop.json").read_text())


def test_normalize_fixture():
    jobs = [ventureloop.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "VentureLoop" and j.title and j.company
        assert j.url.startswith("https://www.ventureloop.com/ventureloop/jobdetail.php?jobid=")
        assert j.company_meta.get("investors")
    assert all(j.posted_at for j in jobs)


def test_parse_rows():
    frag = ("<tr class=><td id='' class='text-dark'>09-10-2026</td><td><a href='jobdetail.php?jobid=1&hc=a&jt=b' >"
            "Head of Ops</a><br/></td><td><a href='companyprofile.php?cid=2' >Acme</a><br/></td>"
            "<td><a href='investorprofile.php?cid=3' >PSG</a><br/></td>"
            "<td id='' class='text-dark'>Paris, FR<BR>Onsite/Remote</td></tr>")
    rows = ventureloop.parse_rows(frag)
    assert rows[0]["company"] == "Acme" and rows[0]["location"] == ["Paris, FR", "Onsite/Remote"]
    j = ventureloop.normalize(rows[0])
    assert j.remote is True and j.posted_at.month == 9 and j.posted_at.day == 10
