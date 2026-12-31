"""Adding a car and changing its settings."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mb_logbook.const import DOMAIN
from custom_components.mb_logbook.models import capacity_for_model

from .conftest import BASE_CONF, add_car


async def test_manual_setup_creates_the_car(ha):
    flow = await ha.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert flow["type"] is FlowResultType.FORM and flow["step_id"] == "user"
    flow = await ha.config_entries.flow.async_configure(flow["flow_id"], {})
    assert flow["step_id"] == "entities"
    flow = await ha.config_entries.flow.async_configure(flow["flow_id"], {**BASE_CONF, "battery_capacity_kwh": 0})
    assert flow["errors"] == {"battery_capacity_kwh": "capacity_required"}
    flow = await ha.config_entries.flow.async_configure(flow["flow_id"], dict(BASE_CONF))
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    assert flow["title"] == "Test car"
    entry = ha.config_entries.async_entries(DOMAIN)[0]
    assert entry.unique_id == "sensor.car_odometer"  # no VIN without mbapi2020


async def test_the_same_car_cannot_be_added_twice(ha):
    await add_car(ha, unique_id="sensor.car_odometer")
    flow = await ha.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow = await ha.config_entries.flow.async_configure(flow["flow_id"], {})
    flow = await ha.config_entries.flow.async_configure(flow["flow_id"], dict(BASE_CONF))
    assert flow["type"] is FlowResultType.ABORT and flow["reason"] == "already_configured"


async def test_mbapi2020_device_prefills_sensors_and_battery(ha):
    other = MockConfigEntry(domain="mbapi2020")
    other.add_to_hass(ha)
    device = dr.async_get(ha).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("mbapi2020", "W1K123")},
        name="EQS", model="EQS 450+ Exclusive Luxury Saloon",
    )
    reg = er.async_get(ha)
    for domain, key in (("sensor", "odometer"), ("sensor", "soc"), ("sensor", "ignitionstate"),
                        ("device_tracker", "tracker"), ("binary_sensor", "chargingactive")):
        reg.async_get_or_create(domain, "mbapi2020", f"W1K123_{key}", device_id=device.id,
                                config_entry=other, suggested_object_id=f"eqs_{key}")
    flow = await ha.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow = await ha.config_entries.flow.async_configure(flow["flow_id"], {"device_id": device.id})
    schema = {str(k): k for k in flow["data_schema"].schema}
    assert schema["odometer_entity"].description["suggested_value"] == "sensor.eqs_odometer"
    assert schema["ignition_entity"].description["suggested_value"] == "sensor.eqs_ignitionstate"
    assert schema["battery_capacity_kwh"].default() == 107.8
    assert "EQS 450+" in flow["description_placeholders"]["model_note"]


async def test_options_need_a_battery_capacity(ha):
    entry = await add_car(ha)
    flow = await ha.config_entries.options.async_init(entry.entry_id)
    flow = await ha.config_entries.options.async_configure(
        flow["flow_id"], {**BASE_CONF, "battery_capacity_kwh": 0}
    )
    assert flow["type"] is FlowResultType.FORM and flow["errors"] == {"battery_capacity_kwh": "capacity_required"}
    assert entry.runtime_data.conf["battery_capacity_kwh"] == 100


async def test_options_rename_the_car_and_reload(ha):
    entry = await add_car(ha)
    flow = await ha.config_entries.options.async_init(entry.entry_id)
    flow = await ha.config_entries.options.async_configure(
        flow["flow_id"], {**BASE_CONF, "car_name": "Sam's CLA", "stop_minutes": 5}
    )
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    await ha.async_block_till_done()
    assert entry.title == "Sam's CLA"
    assert entry.runtime_data.conf["stop_minutes"] == 5
    assert entry.runtime_data.conf["car_name"] == "Sam's CLA"
    # Entity IDs don't change on rename.
    assert ha.states.get("sensor.test_car_logbook_trips_this_month") is not None


def test_battery_sizes_from_model_names():
    assert capacity_for_model("EQS 450+ Exclusive Luxury Saloon") == 107.8
    assert capacity_for_model("EQS 450 4MATIC SUV") == 108.4
    assert capacity_for_model("EQA 250+") == 66.5
    assert capacity_for_model("CLA 250+ Coupé") == 85.0
    assert capacity_for_model("CLA 250 e") is None  # plug-in hybrid
    # The electric CLA 200 shares its name with the petrol one; it's only a pre-fill the user checks.
    assert capacity_for_model("CLA 200") == 85.0
    assert capacity_for_model(None) is None


async def test_summary_targets_list_notify_services(ha):
    ha.services.async_register("notify", "mobile_app_phone", lambda call: None)
    ha.services.async_register("notify", "send_message", lambda call: None)
    entry = await add_car(ha)
    flow = await ha.config_entries.options.async_init(entry.entry_id)
    schema = {str(k): v for k, v in flow["data_schema"].schema.items()}
    options = [o["value"] for o in schema["summary_notify"].config["options"]]
    assert options == ["persistent_notification", "notify.mobile_app_phone"]


async def test_other_integrations_entities_on_the_car_are_ignored(ha):
    mb = MockConfigEntry(domain="mbapi2020")
    mb.add_to_hass(ha)
    device = dr.async_get(ha).async_get_or_create(config_entry_id=mb.entry_id, identifiers={("mbapi2020", "W1K9")}, name="CLA")
    other = MockConfigEntry(domain="template")
    other.add_to_hass(ha)
    reg = er.async_get(ha)
    reg.async_get_or_create("sensor", "template", "W1K9_odometer", device_id=device.id, config_entry=other,
                            suggested_object_id="fake_odometer")
    reg.async_get_or_create("sensor", "mbapi2020", "W1K9_soc", device_id=device.id, config_entry=mb,
                            suggested_object_id="cla_soc")
    flow = await ha.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow = await ha.config_entries.flow.async_configure(flow["flow_id"], {"device_id": device.id})
    schema = {str(k): k for k in flow["data_schema"].schema}
    assert schema["soc_entity"].description["suggested_value"] == "sensor.cla_soc"
    assert (schema["odometer_entity"].description or {}).get("suggested_value") is None


async def test_a_sensor_cleared_in_configure_stays_cleared(ha):
    entry = await add_car(ha)
    flow = await ha.config_entries.options.async_init(entry.entry_id)
    without = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    result = await ha.config_entries.options.async_configure(flow["flow_id"], without)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await ha.async_block_till_done()
    assert "ignition_entity" not in entry.options
    flow = await ha.config_entries.options.async_init(entry.entry_id)
    shown = {str(k): (k.description or {}).get("suggested_value") for k in flow["data_schema"].schema}
    assert shown["ignition_entity"] is None


async def test_every_rename_reaches_the_device_straight_away(ha):
    entry = await add_car(ha)
    for name in ("One", "Two"):
        flow = await ha.config_entries.options.async_init(entry.entry_id)
        await ha.config_entries.options.async_configure(flow["flow_id"], {**BASE_CONF, "car_name": name})
        await ha.async_block_till_done()
        [device] = dr.async_entries_for_config_entry(dr.async_get(ha), entry.entry_id)
        assert device.name == f"{name} logbook"
