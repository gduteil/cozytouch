"""Which names the water heater reports its temperatures under.

Same pinning as test_climate_temperatures.py, for the tank. See docs/decisions.md.
"""

from custom_components.cozytouch.water_heater import CozytouchWaterHeater
from homeassistant.components.water_heater import WaterHeaterEntity


def native_release():
    return hasattr(WaterHeaterEntity, "native_current_temperature")


def test_the_unit_is_declared_under_the_name_the_installed_release_reads():
    declared = vars(CozytouchWaterHeater).keys()
    wanted, unwanted = (
        ("_attr_native_temperature_unit", "_attr_temperature_unit")
        if native_release()
        else ("_attr_temperature_unit", "_attr_native_temperature_unit")
    )

    assert wanted in declared
    assert unwanted not in declared


def test_the_readings_go_under_the_names_the_installed_release_reads():
    entity = object.__new__(CozytouchWaterHeater)
    entity._set_temperatures(55.0, 48.5)
    prefix = "native_" if native_release() else ""

    assert getattr(entity, f"{prefix}target_temperature") == 55.0
    assert getattr(entity, f"{prefix}current_temperature") == 48.5
