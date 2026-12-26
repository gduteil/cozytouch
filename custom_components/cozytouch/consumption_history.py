"""Reconcile Atlantic daily readings with cumulative Recorder statistics.

Daily readings contain no hourly profile. Represent each known day by a
baseline and a final hourly bucket, both inside its local calendar date.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from math import ceil, floor
from zoneinfo import ZoneInfo


def statistics_rows(
    days: dict[str, str],
    timezone: str,
) -> list[dict]:
    """Build deterministic hourly rows for all observed calendar dates.

    A baseline within every measured day means a corrected or newly recovered
    earlier day also updates all later cumulative sums. No row is generated
    for an unknown day; midnight offsets and 23/25-hour days are respected.
    """
    tz = ZoneInfo(timezone)
    cumulative = Decimal(0)
    rows = []
    for label, quantity in sorted(days.items()):
        day = date.fromisoformat(label)
        value = Decimal(quantity)
        start = datetime.combine(day, time.min, tzinfo=tz).timestamp()
        end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).timestamp()
        first = datetime.fromtimestamp(ceil(start / 3600) * 3600, UTC)
        last = datetime.fromtimestamp((floor(end / 3600) - 1) * 3600, UTC)
        if last <= first:
            # A skipped civil date (e.g. a date-line change) has no interval.
            continue
        rows.append({"start": first, "state": 0.0, "sum": float(cumulative)})
        cumulative += value
        rows.append({"start": last, "state": float(value), "sum": float(cumulative)})
    return rows
