import json
import struct
from pathlib import Path

from radar.sources import startups_gallery as sg

ITEMS = json.loads((Path(__file__).parent / "fixtures" / "startups_gallery.json").read_text())


def test_normalize_fixture():
    jobs = [sg.normalize(i) for i in ITEMS]
    assert jobs and all(jobs)
    for j in jobs:
        assert j.source == "Startup Gallery" and j.title and j.company
        assert j.url.startswith("https://")
    assert all(j.posted_at for j in jobs)
    assert sum(1 for j in jobs if len(j.description) > 200) >= 0.8 * len(jobs)
    assert any(j.company_meta.get("stage") for j in jobs)
    assert any(j.company_meta.get("gallery_url", "").startswith("https://startups.gallery/companies/") for j in jobs)


def test_normalize_rejects_missing():
    assert sg.normalize({"title": "Chief of Staff", "company": "X", "link": ""}) is None
    assert sg.normalize({"title": "", "company": "X", "link": "https://jobs.ashbyhq.com/x/1"}) is None


def _s(x: str) -> bytes:
    b = x.encode()
    return struct.pack(">I", len(b)) + b


def test_decode_chunk():
    item = (struct.pack(">H", 3)
            + _s("id") + b"\x0c" + _s("abc")
            + _s("posted") + b"\x04" + struct.pack(">q", 1790812800000)
            + _s("link") + b"\x07" + _s('"https://jobs.lever.co/x/1"'))
    out = sg.decode_chunk(struct.pack(">I", 1) + item)
    assert out == [{"id": "abc", "posted": 1790812800000, "link": "https://jobs.lever.co/x/1"}]


def test_infer_job_fields():
    it = {"id": "a", "createdAt": 1790898653316, "A1": "Mintlify", "B2": "mintlify-product-engineer-e75e8",
          "C3": "Product Engineer", "D4": "San Francisco", "E5": 1790812800000,
          "F6": '"https://jobs.ashbyhq.com/Mintlify/e75e8"'}
    m = sg._infer_job_fields(it)
    assert m["company"] == "A1" and m["title"] == "C3" and m["location"] == "D4"
    assert m["posted"] == "E5" and m["link"] == "F6" and m["slug"] == "B2"
