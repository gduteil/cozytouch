"""Import Cozytouch's completed daily consumption into the Recorder."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from decimal import InvalidOperation
import logging
from zoneinfo import ZoneInfo

from homeassistant.components.recorder.models import (
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util.unit_conversion import EnergyConverter, VolumeConverter

from .const import DOMAIN
from .consumption_history import statistics_rows
from .consumption_series import (
    calendar_date,
    daily_series,
    series_identifier,
    series_name,
)

_LOGGER = logging.getLogger(__name__)


class ConsumptionHistory:
    """A durable daily ledger, so rolling API windows never erase history."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create a per-entry ledger without credentials or raw API responses."""
        self.hass = hass
        self.entry_id = entry_id
        self.store = Store(hass, 1, f"{DOMAIN}.{entry_id}.consumption_history")
        self._data: dict | None = None
        self._written: dict = {}
        self._last_payload: list | None = None
        self._last_date: str | None = None

    async def async_update(self, setup_id: int, payload: list | None) -> None:
        """Reconcile a successful answer without affecting normal device polling."""
        if payload is None or type(setup_id) is not int or setup_id < 0:
            return

        try:
            await self._async_reconcile(setup_id, payload)
        except (
            HomeAssistantError, OSError, ValueError, TypeError, KeyError,
            InvalidOperation, OverflowError,
        ) as err:
            # A recorder/storage problem must not break control of devices.
            _LOGGER.warning("Could not import Cozytouch consumption history: %s", err)

    async def _async_reconcile(self, setup_id: int, payload: list) -> None:
        if self._data is None:
            data = await self.store.async_load()
            self._data = data or {"timezone": self.hass.config.time_zone, "series": {}}
        # Keep the original civil timezone if HA is reconfigured, so previously
        # written hours never acquire duplicate rows at new UTC offsets.
        timezone = self._data["timezone"]
        today = datetime.now(ZoneInfo(timezone)).date().isoformat()
        if payload is self._last_payload and today == self._last_date:
            return

        updated = deepcopy(self._data)
        for key, series in daily_series(payload).items():
            days = {
                calendar_date(timestamp): str(quantity)
                for timestamp, quantity in series.quantities.items()
                if calendar_date(timestamp) < today
            }
            if not days:
                continue
            stat_id = (
                f"{DOMAIN}:{self.entry_id.lower()}_{setup_id}_{series_identifier(key)}"
            )
            previous = updated["series"].setdefault(
                stat_id, {"days": {}, "unit": "L" if key.kind == 4 else "kWh"}
            )
            previous["name"] = f"Cozytouch - {series_name(key, series)}"
            # Missing/ambiguous days never overwrite valid stored measurements.
            previous["days"].update(days)

        if updated != self._data:
            # Persist first. After restart the whole ledger is queued again,
            # even if HA stopped between saving and processing recorder jobs.
            await self.store.async_save(updated)
            self._data = updated

        for stat_id, series in updated["series"].items():
            if self._written.get(stat_id) == series:
                continue
            unit = series["unit"]
            metadata = StatisticMetaData(
                statistic_id=stat_id,
                source=DOMAIN,
                name=series["name"],
                unit_of_measurement=unit,
                unit_class=(
                    VolumeConverter.UNIT_CLASS
                    if unit == "L"
                    else EnergyConverter.UNIT_CLASS
                ),
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
            )
            async_add_external_statistics(
                self.hass, metadata, statistics_rows(series["days"], timezone)
            )
            self._written[stat_id] = deepcopy(series)

        self._last_payload = payload
        self._last_date = today
