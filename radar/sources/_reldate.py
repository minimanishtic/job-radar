"""Date parsing shared by the India-portal adapters (Naukri / IIMJobs / Instahyre).

Handles everything radar.models.parse_date does (ISO, epoch s/ms) plus the
relative strings portals like to show: "Just now", "Today", "Yesterday",
"2 days ago", "3+ weeks ago", "5 hours ago", "30+ Days Ago".
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from radar.models import parse_date

_UNITS = {
    "min": timedelta(minutes=1), "minute": timedelta(minutes=1),
    "hr": timedelta(hours=1), "hour": timedelta(hours=1),
    "day": timedelta(days=1), "week": timedelta(weeks=1),
    "month": timedelta(days=30), "year": timedelta(days=365),
}
_REL = re.compile(r"(\d+)\s*\+?\s*(min(?:ute)?|hr|hour|day|week|month|year)s?\b", re.I)


def parse_posted(v, now: datetime | None = None) -> datetime | None:
    """Absolute or relative date -> aware UTC datetime (or None)."""
    if v in (None, "", 0):
        return None
    if isinstance(v, str) and v.strip().isdigit():
        v = int(v.strip())
    dt = parse_date(v)
    if dt:
        return dt
    s = str(v).strip().lower()
    now = now or datetime.now(timezone.utc)
    if s in ("just now", "now", "today", "few hours ago", "just posted") or "hour" in s and "ago" in s and not _REL.search(s):
        return now
    if s == "yesterday":
        return now - timedelta(days=1)
    m = _REL.search(s)
    if m:
        unit = m.group(2).lower()
        unit = {"minute": "min"}.get(unit, unit)
        return now - int(m.group(1)) * _UNITS[unit]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(v).strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None
