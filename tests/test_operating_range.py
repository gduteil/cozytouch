"""The hot-water operating range is a select over what the tank declares.

230 says when a tank may heat : 0 permanently, 1 during the programmed
slots, 2 on the off-peak signal, 3 on solar self-consumption. The app
writes it -- it is the "constant heating allowed" toggle -- and the catalogue
marks it writable, but the mapping only read it. 223 declares which ranges
the tank offers, as a sum of 1, 2, 4 and 8 for the same four; 105012 is its
static twin.

Read on 2026-12-16 from an Explorer V5 270 L (model 1642), the app beside
it : 223 = 3, 105012 = 15, 230 = 1, and the app offers the two ranges 223
names. The Lineo 1959 of #206 reads 105012 = 3 and 230 = 0.
"""

import asyncio
from types import SimpleNamespace

from custom_components.cozytouch.capability import get_capability_infos
from custom_components.cozytouch.const import declared_operating_ranges
from custom_components.cozytouch.model import get_model_infos
from custom_components.cozytouch.select import CozytouchSelect

EXPLORER = 1642
LINEO = 1959
RANGES = {
    0: "heat",
    1: "scheduled_heat",
    2: "off_peak_heat",
    3: "self_consumption_heat",
}


def test_3_declares_permanently_and_the_schedule():
    assert declared_operating_ranges(RANGES, "3") == {
        0: "heat",
        1: "scheduled_heat",
    }


def test_15_declares_all_four():
    assert declared_operating_ranges(RANGES, "15") == RANGES


def test_without_a_mask_every_range_stands():
    assert declared_operating_ranges(RANGES, None) == RANGES


def test_a_mask_naming_no_known_range_keeps_the_table():
    """An empty select would be worse than one offering too much."""
    assert declared_operating_ranges(RANGES, "16") == RANGES


def select(model, values):
    modelInfos = get_model_infos(model, None, None)
    capability = get_capability_infos(
        modelInfos, 230, values.get(230, "0"), set(values)
    )
    coordinator = SimpleNamespace(
        get_capability_value=lambda capabilityId, default="0": values.get(
            capabilityId, default
        ),
        get_model_infos=lambda: modelInfos,
    )
    return CozytouchSelect(
        coordinator=coordinator,
        capability=capability,
        config_title="Ballon",
        config_uniq_id="sub-1",
    )


def test_the_explorer_offers_what_223_declares():
    """223 is what the app offers ; 105012 = 15 would add two it does not."""
    entity = select(EXPLORER, {230: "1", 223: "3", 105012: "15"})

    assert entity.options == ["heat", "scheduled_heat"]


def test_the_explorer_reads_the_schedule():
    entity = select(EXPLORER, {230: "1", 223: "3", 105012: "15"})
    entity.get_value()

    assert entity.current_option == "scheduled_heat"


def test_without_223_the_static_mask_decides():
    entity = select(LINEO, {230: "0", 105012: "3"})
    entity.get_value()

    assert entity.options == ["heat", "scheduled_heat"]
    assert entity.current_option == "heat"


def test_a_range_the_tank_does_not_offer_still_reads():
    """Home Assistant shows no option it does not list ; see docs/decisions.md."""
    entity = select(EXPLORER, {230: "2", 223: "3"})
    entity.get_value()

    assert entity.current_option == "off_peak_heat"
    assert entity.options == ["heat", "scheduled_heat", "off_peak_heat"]


def test_choosing_permanently_writes_0():
    written = []

    async def set_capability_value(capabilityId, value):
        written.append((capabilityId, value))

    async def async_request_refresh():
        return None

    entity = select(EXPLORER, {230: "1", 223: "3"})
    entity.coordinator.set_capability_value = set_capability_value
    entity.coordinator.async_request_refresh = async_request_refresh

    asyncio.run(entity.async_select_option("heat"))

    assert written == [(230, "0")]
