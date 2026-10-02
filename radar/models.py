"""Normalized job record shared by every source adapter."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone


@dataclass
class Job:
    source: str                      # portal name, e.g. "Hiring Cafe"
    title: str
    company: str
    url: str                         # link to the posting on the portal (clickable in the sheet)
    location: str = ""               # raw location text as the portal shows it
    remote: bool | None = None       # True if the portal flags it remote
    posted_at: datetime | None = None  # UTC; None if the portal gives no date
    description: str = ""            # plain text JD (may be truncated / empty)
    salary: str = ""                 # free text, e.g. "₹40-55 LPA" or "$120k-150k"
    apply_url: str = ""              # direct ATS/apply link if different from url
    company_meta: dict = field(default_factory=dict)  # stage, size, funding, investors, industry
    # Filled by the pipeline, not by adapters:
    sources: list = field(default_factory=list)      # all portals this job was seen on
    loc_tag: str = ""                # India | Remote | Visa/Relocation | Abroad-unclear
    score: float = 0.0
    reasons: list = field(default_factory=list)
    family: str = ""                 # Business Head | BizOps | AI Ops
    extra_links: dict = field(default_factory=dict)  # {portal: url} when seen on several portals

    @property
    def key(self) -> str:
        """Dedup key across portals: normalized company + title."""
        return hashlib.sha1(f"{norm(self.company)}|{norm_title(self.title)}".encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["posted_at"] = self.posted_at.isoformat() if self.posted_at else None
        d["key"] = self.key
        return d


_SUFFIX = re.compile(r"\b(inc|llc|ltd|limited|pvt|private|corp|corporation|gmbh|co|technologies|technology|labs)\b\.?")


def norm(s: str) -> str:
    s = (s or "").lower()
    s = _SUFFIX.sub("", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def norm_title(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)      # drop "(Remote)", "[Bangalore]"
    s = re.split(r"\s[-|–—@]\s", s)[0]           # drop " - Bangalore", " | Team X"
    return re.sub(r"[^a-z0-9]+", "", s)


def parse_date(v) -> datetime | None:
    """Best-effort parse of ISO strings, epoch seconds/ms. Returns aware UTC."""
    if v in (None, "", 0):
        return None
    try:
        if isinstance(v, (int, float)):
            ts = v / 1000 if v > 1e11 else v
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        s = str(v).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def strip_html(s: str) -> str:
    import html
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s or "")
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()
