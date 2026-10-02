"""Crunchboard looks defunct (Oct 2026), so there is no real fixture. These tests use a
SYNTHETIC JobBoard.io-style RSS snippet only to pin the parser and normalize() contract."""
from radar.sources import crunchboard

XML = """<rss version="2.0"><channel>
<item><title>Head of Operations at Acme</title>
<link>https://www.crunchboard.com/jobs/123-head-of-operations</link>
<pubDate>Thu, 01 Oct 2026 10:00:00 +0000</pubDate>
<location>Remote</location>
<description><![CDATA[<p>Own <b>ops</b>.</p>]]></description></item>
</channel></rss>"""


def test_parse_and_normalize_synthetic():
    items = crunchboard.parse_rss(XML)
    j = crunchboard.normalize(items[0])
    assert j.title == "Head of Operations" and j.company == "Acme"
    assert j.url.startswith("https://") and j.posted_at.day == 1 and j.remote is True
    assert j.description == "Own ops ."


def test_rejects_missing():
    assert crunchboard.normalize({"title": "Ops", "link": "https://x"}) is None
