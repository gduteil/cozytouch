"""Preserve dated consumption readings per Atlantic category and scope.

Independent of Home Assistant. No API requests or recorder writes.
An absent reading is never manufactured as a zero.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

UNITS = {1: 1, 4: 2}


@dataclass(frozen=True)
class SeriesKey:
    """Stable identity for a supported consumption stream."""

    category: int
    kind: int
    unit: int
    zone_id: int | None
    device_id: int | None


@dataclass
class DailySeries:
    """Valid daily quantities and dates whose meaning is ambiguous."""

    zone_label: str | None
    quantities: dict[int, Decimal] = field(default_factory=dict)
    ambiguous_dates: set[int] = field(default_factory=set)


def _identifier(value: Any) -> bool:
    return value is None or (type(value) is int and value >= 0)


def daily_series(payload: Any) -> dict[SeriesKey, DailySeries]:
    """Parse supported daily series, preserving dates and source identity.

    Exact repeated tariff/profile rows are deduplicated. Conflicting rows,
    overlapping total/peak/off-peak periods and unknown quantities are not
    silently combined. Scope overlap across different keys must be resolved
    by the caller before any totals are added.
    """
    if not isinstance(payload, list):
        return {}

    result: dict[SeriesKey, DailySeries] = {}
    buckets: dict[SeriesKey, dict[int, dict[int, tuple[int, Decimal]]]] = {}

    for series in payload:
        if not isinstance(series, dict):
            continue
        category, kind, unit = (
            series.get("category"),
            series.get("type"),
            series.get("unit"),
        )
        zone_id, device_id = series.get("zoneId"), series.get("deviceId")
        if (
            type(category) is not int
            or type(kind) is not int
            or type(unit) is not int
            or (category, kind) not in {(1, 1), (2, 1), (2, 4)}
            or UNITS.get(kind) != unit
            or not _identifier(zone_id)
            or not _identifier(device_id)
        ):
            continue
        periods = series.get("consumptionPeriods")
        if not isinstance(periods, list):
            continue

        key = SeriesKey(category, kind, unit, zone_id, device_id)
        label = series.get("zoneLabel")
        output = result.setdefault(
            key, DailySeries(label if isinstance(label, str) else None)
        )
        days = buckets.setdefault(key, {})
        for period in periods:
            if not isinstance(period, dict):
                continue
            date = period.get("date")
            if type(date) is not int or not 0 <= date <= 253402214400 or date % 86400:
                continue
            mode, profile = period.get("mode", 0), period.get("profil", 0)
            value = period.get("consumedQuantity")
            if (
                type(mode) is not int
                or mode not in (0, 1, 2)
                or type(profile) is not int
                or type(value) not in (int, float)
                or not Decimal(str(value)).is_finite()
                or value < 0
            ):
                output.ambiguous_dates.add(date)
                continue
            row = (profile, Decimal(str(value)))
            tariffs = days.setdefault(date, {})
            if mode in tariffs and tariffs[mode] != row:
                output.ambiguous_dates.add(date)
                continue
            tariffs[mode] = row

    for key, days in buckets.items():
        out = result[key]
        for date, tariffs in sorted(days.items()):
            if 0 in tariffs and len(tariffs) > 1:
                out.ambiguous_dates.add(date)
            if date not in out.ambiguous_dates:
                out.quantities[date] = sum(
                    (quantity for _, quantity in tariffs.values()), Decimal(0)
                )
    return result


def series_identifier(key: SeriesKey) -> str:
    """A stable key independent of the displayed zone name."""
    zone = "all" if key.zone_id is None else str(key.zone_id)
    device = "all" if key.device_id is None else str(key.device_id)
    return f"c{key.category}_t{key.kind}_u{key.unit}_z{zone}_d{device}"


def series_scope(key: SeriesKey, data: DailySeries) -> str:
    """The reported zone, or a distinguishable device or setup scope."""
    if key.zone_id is not None:
        scope = data.zone_label or f"Zone {key.zone_id}"
        if key.device_id is not None:
            scope += f" / Device {key.device_id}"
        return scope
    if key.device_id is not None:
        return f"Device {key.device_id}"
    return "Installation"


def series_name(key: SeriesKey, data: DailySeries) -> str:
    """A label for an external statistic, which has no entity translation."""
    metric = (
        "DHW water"
        if key.kind == 4
        else "DHW electricity"
        if key.category == 2
        else "Heating electricity"
    )
    return f"{series_scope(key, data)} - {metric}"


def calendar_date(timestamp: int) -> str:
    """The UTC midnight label denotes a calendar date, not the local instant."""
    return datetime.fromtimestamp(timestamp, UTC).date().isoformat()
