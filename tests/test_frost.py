"""Frost protection on a room driven by electric heaters alone.

The Cozytouch app sets it by writing 103199, the antifrost temperature, into
the setpoint (40) ; the mode (7) stays on heat. Seen on Sauter radiators
behind a CozyBox, where 40 went from 21.5 to 7 and 153 from 1 to 0 while the
setpoint bounds stayed 12 and 28.
"""

import asyncio
from types import SimpleNamespace

import pytest

from custom_components.cozytouch.capability import get_capability_infos
from custom_components.cozytouch.climate import (
    PRESET_BASIC,
    PRESET_FROST,
    PRESET_OVERRIDE,
    PRESET_PROG,
    CozytouchClimate,
)
from custom_components.cozytouch.model import get_device_model_infos
from homeassistant.components.climate import ClimateEntityFeature, HVACMode
from homeassistant.components.climate.const import PRESET_NONE

RADIATOR = {
    7: "4",
    40: "21.5",
    117: "20.0",
    153: "1",
    160: "12.0",
    161: "28.0",
    103026: "128",
    103199: "7.0",
}


def radiator(capabilities=RADIATOR):
    """A real climate entity over a hub that records and applies writes."""
    values = dict(capabilities)
    box = {
        "deviceId": 2,
        "modelId": 2447,
        "productId": 63,
        "modelFamily": "Connectivity_Box",
        "name": "",
    }
    slot = {
        "deviceId": 1,
        "modelId": 557,
        "productId": 26,
        "masterDeviceId": 2,
        "name": "ROOM_0",
        "capabilities": [
            {"capabilityId": key, "value": value} for key, value in values.items()
        ],
    }
    infos = get_device_model_infos([box, slot], slot, "Salon")
    capability = get_capability_infos(infos, 7, values[7], set(values))
    writes = []

    async def set_capability_value(capabilityId, value):
        writes.append((capabilityId, value))
        values[capabilityId] = value

    async def async_request_refresh():
        entity._handle_coordinator_update()

    hub = SimpleNamespace(
        get_model_infos=lambda: infos,
        get_capability_value=lambda key, default="0": values.get(key, default),
        set_capability_value=set_capability_value,
        async_request_refresh=async_request_refresh,
        reports_absence=lambda: False,
        absence_under_way=lambda: False,
        is_air_conditioning=lambda: False,
    )
    entity = CozytouchClimate(capability, "Salon", "uniq", hub)
    entity.async_write_ha_state = lambda: None
    entity._handle_coordinator_update()
    return entity, writes


def select(entity, preset):
    asyncio.run(entity.async_set_preset_mode(preset))


def test_the_preset_is_offered_and_the_bounds_are_left_alone():
    entity, _ = radiator()

    assert entity.preset_modes == [
        PRESET_NONE,
        PRESET_BASIC,
        PRESET_PROG,
        PRESET_OVERRIDE,
        PRESET_FROST,
    ]
    assert entity.preset_mode == PRESET_NONE
    assert entity.supported_features & ClimateEntityFeature.PRESET_MODE
    assert entity.min_temp == 12


def test_selecting_it_writes_the_antifrost_temperature_as_the_setpoint():
    entity, writes = radiator()

    select(entity, PRESET_FROST)

    assert writes == [(40, "7.0")]
    assert entity.preset_mode == PRESET_FROST


def test_leaving_it_restores_the_setpoint_from_before():
    entity, writes = radiator()

    select(entity, PRESET_FROST)
    select(entity, PRESET_NONE)

    assert writes[-1] == (40, "21.5")
    assert entity.preset_mode == PRESET_NONE


def test_leaving_it_with_nothing_remembered_takes_the_lowest_setpoint():
    entity, writes = radiator(RADIATOR | {40: "7"})

    assert entity.preset_mode == PRESET_FROST
    select(entity, PRESET_NONE)

    assert writes[-1] == (40, "12.0")


def test_a_setpoint_chosen_while_in_it_leaves_it():
    entity, writes = radiator(RADIATOR | {40: "7"})

    asyncio.run(entity.async_set_temperature(temperature=19.0))

    assert writes == [(40, "19.0")]
    assert entity.preset_mode == PRESET_NONE


def test_selecting_it_on_a_stopped_radiator_turns_it_on():
    entity, writes = radiator(RADIATOR | {7: "0"})
    assert entity.hvac_mode == HVACMode.OFF

    select(entity, PRESET_FROST)

    assert writes == [(7, "4"), (40, "7.0")]
    assert entity.hvac_mode == HVACMode.HEAT
    assert entity.preset_mode == PRESET_FROST


def test_under_the_programme_it_overrides_it_first():
    entity, writes = radiator(RADIATOR | {184: "1", 157: "0"})
    assert entity.preset_mode == PRESET_PROG

    select(entity, PRESET_FROST)

    written = [capabilityId for capabilityId, _ in writes]
    assert written.index(157) < written.index(40)
    assert writes[-1] == (40, "7.0")
    assert entity.preset_mode == PRESET_FROST


def test_going_back_to_the_programme_writes_no_setpoint():
    entity, writes = radiator(RADIATOR | {40: "7"})

    select(entity, PRESET_PROG)

    assert 40 not in [capabilityId for capabilityId, _ in writes]


@pytest.mark.parametrize(
    "capabilities",
    [
        {k: v for k, v in RADIATOR.items() if k != 103199},
        RADIATOR | {103199: "0"},
        # Not electric heaters alone
        RADIATOR | {103026: "8"},
    ],
)
def test_other_rooms_are_not_offered_it(capabilities):
    entity, _ = radiator(capabilities)

    assert PRESET_FROST not in (entity.preset_modes or [])
