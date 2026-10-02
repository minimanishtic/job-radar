import json
from pathlib import Path

from radar.sources import remotive

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "remotive.json").read_text())


def test_normalize_fixture():
    jobs = [remotive.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Remotive" and j.title and j.company
        assert j.url.startswith("https://remotive.com/")
        assert j.remote is True and j.location.startswith("Remote")
        assert "<" not in j.description[:200]
    assert sum(1 for j in jobs if j.posted_at) >= 0.8 * len(jobs)
    assert sum(1 for j in jobs if len(j.description) > 200) >= 0.8 * len(jobs)


def test_rss_parsing():
    xml = """<rss><channel><item><title>Head of Ops</title><jobId>9</jobId><company>Acme</company>
    <location>Worldwide</location><type>full_time</type>
    <link>https://remotive.com/remote-jobs/all-others/head-of-ops-9</link>
    <pubDate>Wed, 30 Sep 2026 13:15:26 GMT</pubDate><category>All others</category>
    <description><![CDATA[<p>Run things.</p>]]></description></item></channel></rss>"""
    items = remotive._rss_items(xml)
    j = remotive.normalize(items[0])
    assert j.company == "Acme" and j.posted_at.day == 30 and j.description == "Run things."


def test_normalize_rejects_missing():
    assert remotive.normalize({"title": "X", "company_name": "", "url": "https://remotive.com/x"}) is None
    assert remotive.normalize({"title": "X", "company_name": "Y", "url": "http://x"}) is None
