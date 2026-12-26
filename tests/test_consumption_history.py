"""Regression cases for consumption split and historical Recorder import."""

import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

from _harness import set_up
import pytest
from test_consumption import entry_with

from custom_components.cozytouch import sensor as sensor_platform
from custom_components.cozytouch.consumption_history import statistics_rows
from custom_components.cozytouch.consumption_series import SeriesKey, daily_series
from custom_components.cozytouch.statistics import ConsumptionHistory
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import valid_statistic_id


def stamp(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp())


D1 = "2024-12-23"
D2 = "2024-12-24"
D3 = "2024-12-25"


def period(day, value, mode=0, profile=0):
    return {
        "date": stamp(day),
        "consumedQuantity": value,
        "mode": mode,
        "profil": profile,
    }


def series(category, kind, unit, zone, periods, label=None):
    return {
        "category": category,
        "type": kind,
        "unit": unit,
        "zoneId": zone,
        "zoneLabel": label,
        "deviceId": None,
        "consumptionPeriods": periods,
    }


def payload():
    return [
        series(2, 1, 1, None, [period(D3, 1.2), period(D1, 0.8)]),
        series(1, 1, 1, 10, [period(D3, 1.7)], "Living room"),
        series(1, 1, 1, 20, [period(D1, 1)], "Bathroom"),
        series(2, 4, 2, None, [period(D3, 48, profile=1)]),
    ]


def test_scopes_and_sparse_dates():
    data = daily_series(payload())
    assert len(data) == 4
    assert data[SeriesKey(2, 1, 1, None, None)].quantities == {
        stamp(D1): Decimal("0.8"),
        stamp(D3): Decimal("1.2"),
    }
    assert stamp(D3) not in data[SeriesKey(1, 1, 1, 20, None)].quantities
    assert data[SeriesKey(2, 4, 2, None, None)].quantities[stamp(D3)] == 48


def test_tariffs_and_duplicate():
    item = series(1, 1, 1, 10, [period(D1, 0.4, 1), period(D1, 0.6, 2)])
    result = daily_series([item, item])
    assert next(iter(result.values())).quantities[stamp(D1)] == Decimal("1.0")


def test_ambiguous_totals():
    item = series(1, 1, 1, 10, [period(D1, 1), period(D1, 0.4, 1)])
    result = next(iter(daily_series([item]).values()))
    assert stamp(D1) not in result.quantities
    assert stamp(D1) in result.ambiguous_dates


def test_unknown_conflicting_and_zero_rows():
    item = series(
        1, 1, 1, 10, [period(D1, None), period(D2, 1), period(D2, 2), period(D3, 0)]
    )
    data = next(iter(daily_series([item]).values()))
    assert data.ambiguous_dates == {stamp(D1), stamp(D2)}
    assert data.quantities == {stamp(D3): Decimal("0")}


def test_unsupported_unit_and_malformed_payload():
    assert daily_series(None) == {}
    assert daily_series([series(1, 1, 2, 10, [])]) == {}


def test_zone_rename_keeps_key():
    a = series(1, 1, 1, 10, [period(D1, 1)], "Old")
    b = series(1, 1, 1, 10, [period(D1, 1)], "New")
    assert list(daily_series([a])) == list(daily_series([b]))


def test_daily_sensors_keep_date_and_do_not_create_live_statistics():
    entry = entry_with(payload())
    daily = [
        entity
        for entity in set_up(sensor_platform, entry)
        if isinstance(entity, sensor_platform.CozytouchDailyConsumptionSensor)
    ]
    assert len(daily) == 4
    assert len({entity.unique_id for entity in daily}) == 4
    assert all(entity.state_class is None for entity in daily)
    bathroom = next(entity for entity in daily if "_z20_" in entity.unique_id)
    assert bathroom.native_value == 1
    assert bathroom.extra_state_attributes == {"consumption_date": D1}
    entry.runtime_data.account.consumptions = []
    assert bathroom.native_value is None
    assert not bathroom.available


@pytest.mark.parametrize(
    ("day", "hours"), [("2026-03-29", 23), ("2026-10-25", 25), (D3, 24)]
)
def test_daily_buckets_stay_inside_local_day(day, hours):
    rows = statistics_rows({day: "1.25"}, "Europe/Paris")
    local = ZoneInfo("Europe/Paris")
    assert all(row["start"].astimezone(local).date().isoformat() == day for row in rows)
    assert rows[-1]["start"] - rows[0]["start"] == timedelta(hours=hours - 1)
    assert rows[-1]["sum"] - rows[0]["sum"] == pytest.approx(1.25)


def test_late_backfill_and_revision_recalculate_later_sums():
    original = statistics_rows({D1: "2", D3: "1"}, "Europe/Paris")
    revised = statistics_rows({D1: "1", D2: "5", D3: "1"}, "Europe/Paris")
    assert original[-1]["sum"] == 3
    assert revised[-1]["sum"] == 7
    assert revised[-2]["sum"] == 6
    assert len(original) == 4  # no row for the unreported D2


def test_import_reconciliation_and_restart(monkeypatch):
    recorder = Mock()
    monkeypatch.setattr(
        "custom_components.cozytouch.statistics.async_add_external_statistics",
        recorder,
    )
    store = SimpleNamespace(
        async_load=AsyncMock(return_value=None), async_save=AsyncMock()
    )
    monkeypatch.setattr(
        "custom_components.cozytouch.statistics.Store", lambda *_: store
    )
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="Europe/Paris"))
    history = ConsumptionHistory(hass, "ENTRY123")

    async def run():
        await history.async_update(1, payload())
        assert recorder.call_count == 4
        assert store.async_save.await_count == 1
        for call in recorder.call_args_list:
            _, meta, rows = call.args
            assert meta["mean_type"] == StatisticMeanType.NONE
            assert valid_statistic_id(meta["statistic_id"])
            assert meta["has_sum"]
            assert rows[-1]["sum"] >= 0
        await history.async_update(1, payload())
        assert recorder.call_count == 4
        assert store.async_save.await_count == 1

        # Window slides forward, with correction, and older day outside it.
        await history.async_update(
            1, [series(2, 1, 1, None, [period(D3, 2), period(D2, 5)])]
        )
        assert recorder.call_count == 5
        assert recorder.call_args.args[2][-1]["sum"] == pytest.approx(7.8)
        saved = deepcopy(store.async_save.call_args.args[0])
        store.async_load.return_value = saved

        restarted = ConsumptionHistory(hass, "ENTRY123")
        await restarted.async_update(1, [])
        assert recorder.call_count == 9
        imported = next(
            call for call in recorder.call_args_list[-4:]
            if "_c2_t1_" in call.args[1]["statistic_id"]
        )
        assert imported.args[2][-1]["sum"] == pytest.approx(7.8)

    asyncio.run(run())


def test_current_and_future_days_not_imported(monkeypatch):
    recorder = Mock()
    monkeypatch.setattr(
        "custom_components.cozytouch.statistics.async_add_external_statistics",
        recorder,
    )
    store = SimpleNamespace(
        async_load=AsyncMock(return_value=None), async_save=AsyncMock()
    )
    monkeypatch.setattr(
        "custom_components.cozytouch.statistics.Store", lambda *_: store
    )
    tz = ZoneInfo("Europe/Paris")
    today = datetime.now(tz).date()
    yesterday = (today - timedelta(days=1)).isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="Europe/Paris"))
    history = ConsumptionHistory(hass, "ENTRY123")
    asyncio.run(
        history.async_update(
            1,
            [
                series(
                    2, 1, 1, None,
                    [
                        period(yesterday, 2),
                        period(today.isoformat(), 3),
                        period(tomorrow, 4),
                    ],
                )
            ],
        )
    )
    assert recorder.call_args.args[2][-1]["sum"] == 2
    saved = store.async_save.call_args.args[0]
    assert list(next(iter(saved["series"].values()))["days"]) == [yesterday]


def test_storage_error_does_not_fail_poll(monkeypatch):
    store = SimpleNamespace(
        async_load=AsyncMock(side_effect=OSError("test storage error"))
    )
    monkeypatch.setattr(
        "custom_components.cozytouch.statistics.Store", lambda *_: store
    )
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="Europe/Paris"))
    asyncio.run(ConsumptionHistory(hass, "ENTRY123").async_update(1, payload()))
