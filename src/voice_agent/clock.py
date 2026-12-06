"""The calendar day as the people asking see it.

Entries apply from and until calendar dates, and the users are field and support teams
in India, so "today" is the date in India whatever time zone the server runs in.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

LOCAL_TIME = ZoneInfo("Asia/Kolkata")


def local_today() -> date:
    return datetime.now(LOCAL_TIME).date()
