"""The live logger, driven by state changes the way mbapi2020 sends them."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from .conftest import AWAY, BASE_CONF, HOME, add_car, base_states, charges, set_car, trips

TRIP_SENSOR = "binary_sensor.test_car_logbook_trip_in_progress"
CHARGE_SENSOR = "binary_sensor.test_car_logbook_charging_session"


async def drive(ha: HomeAssistant, advance, km: float = 15, soc_used: float = 4, minutes: float = 20) -> None:
    """Ignition on, drive somewhere, ignition off, wait out the stop time."""
    odo = float(ha.states.get("sensor.car_odometer").state)
    soc = float(ha.states.get("sensor.car_soc").state)
    set_car(ha, ignition="4")
    await ha.async_block_till_done()
    await advance(minutes=minutes / 2)
    set_car(ha, pos=AWAY, odometer=odo + km / 2)
    await advance(minutes=minutes / 2)
    set_car(ha, odometer=odo + km, soc=soc - soc_used)
    set_car(ha, ignition="0")
    await ha.async_block_till_done()
    await advance(minutes=4)


async def test_a_drive_becomes_one_trip(ha, car, advance):
    set_car(ha, ignition="4")
    await ha.async_block_till_done()
    assert ha.states.get(TRIP_SENSOR).state == "on"
    assert ha.states.get(TRIP_SENSOR).attributes["from"] == "Home"
    await advance(minutes=10)
    set_car(ha, pos=AWAY, odometer=1007)
    await advance(minutes=10)
    set_car(ha, odometer=1015, soc=76)
    set_car(ha, ignition="0")
    await ha.async_block_till_done()
    await advance(minutes=2)
    assert ha.states.get(TRIP_SENSOR).state == "on"  # still inside the stop time
    await advance(minutes=2)
    assert ha.states.get(TRIP_SENSOR).state == "off"
    [t] = await trips(ha, car)
    assert t["distance_km"] == 15
    assert (t["soc_start"], t["soc_end"]) == (80, 76)
    assert t["start_place"] == "Home" and t["end_place"] is None
    assert t["end_ts"] - t["start_ts"] == pytest.approx(20 * 60, abs=2)
    assert t["point_count"] >= 2
    assert ha.states.get("sensor.test_car_logbook_last_trip_distance").state == "15.0"
    assert ha.states.get("sensor.test_car_logbook_last_trip_energy").state == "4.0"


async def test_ignition_without_driving_is_not_a_trip(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1000.1)
    set_car(ha, ignition="0")
    await advance(minutes=4)
    assert await trips(ha, car) == []
    assert ha.states.get(TRIP_SENSOR).state == "off"


async def test_a_quick_stop_inside_the_stop_time_stays_one_trip(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1005, ignition="0")
    await advance(minutes=2)
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1012, ignition="0")
    await advance(minutes=4)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 12


async def test_unavailable_ignition_does_not_end_a_trip(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, ignition="unavailable")
    await advance(minutes=5)
    set_car(ha, ignition="4")
    await advance(minutes=5)
    assert ha.states.get(TRIP_SENSOR).state == "on"


async def test_ignition_stuck_on_with_no_movement_ends_at_last_movement(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, pos=AWAY, odometer=1020)
    await ha.async_block_till_done()
    await advance(minutes=31)
    [t] = await trips(ha, car)
    assert t["end_ts"] - t["start_ts"] == pytest.approx(5 * 60, abs=2)
    assert ha.states.get(TRIP_SENSOR).state == "off"
    # The car moves again with the ignition still on: a new trip.
    set_car(ha, pos=HOME, odometer=1040)
    await ha.async_block_till_done()
    assert ha.states.get(TRIP_SENSOR).state == "on"


async def test_parked_drain_is_recorded_on_the_next_trip(ha, car, advance):
    await drive(ha, advance, soc_used=10)  # ends at 70%
    await advance(hours=10)
    set_car(ha, soc=69)
    await drive(ha, advance)
    t = sorted(await trips(ha, car), key=lambda t: t["start_ts"])[1]
    assert t["park_soc_drop"] == 1
    assert t["park_hours"] == pytest.approx(10, abs=0.1)
    assert t["park_charged"] is False
    assert float(ha.states.get("sensor.test_car_logbook_idle_drain").state) == pytest.approx(2.4, abs=0.05)


async def test_movement_mode_without_an_ignition_sensor(ha, advance):
    conf = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    entry = await add_car(ha, conf)
    set_car(ha, odometer=1001)
    await ha.async_block_till_done()
    assert ha.states.get(TRIP_SENSOR).state == "on"
    await advance(minutes=2)
    set_car(ha, odometer=1004, pos=AWAY)
    await advance(minutes=2)
    set_car(ha, odometer=1008)
    await advance(minutes=4)
    [t] = await trips(ha, entry)
    # The trip starts from the reading before the first movement.
    assert t["distance_km"] == 8
    assert t["odo_start_km"] == 1000


async def test_restart_mid_trip_after_the_car_was_switched_off(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010)
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    set_car(ha, ignition="0")  # while HA was "down"
    await ha.config_entries.async_setup(car.entry_id)
    await ha.async_block_till_done()
    await advance(seconds=1)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 10


# ----- charging ---------------------------------------------------------------------


async def test_home_charge_with_a_meter_and_live_price(ha, advance):
    ha.states.async_set("sensor.meter", "100", {"unit_of_measurement": "kWh"})
    ha.states.async_set("sensor.price", "25", {"unit_of_measurement": "p/kWh"})
    entry = await add_car(ha, {**BASE_CONF, "charger_energy_entity": "sensor.meter", "price_entity": "sensor.price"})
    set_car(ha, charging="on", power=7)
    await ha.async_block_till_done()
    assert ha.states.get(CHARGE_SENSOR).state == "on"
    for i in range(1, 5):
        await advance(minutes=30)
        ha.states.async_set("sensor.meter", str(100 + 3.5 * i), {"unit_of_measurement": "kWh"})
    set_car(ha, soc=94, power=0, charging="off")
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["kwh_meter"] == 14.0 and c["kwh_source"] == "meter"
    assert (c["cost"], c["cost_source"]) == (3.5, "meter")
    assert c["at_home"] is True
    assert c["max_power_kw"] == 7


async def test_meter_glitches_are_ignored(ha, advance):
    ha.states.async_set("sensor.meter", "100", {"unit_of_measurement": "kWh"})
    entry = await add_car(ha, {**BASE_CONF, "charger_energy_entity": "sensor.meter"})
    set_car(ha, charging="on")
    await ha.async_block_till_done()
    for value in ("105", "unavailable", "106", "0", "107", "500", "108"):
        ha.states.async_set("sensor.meter", value, {"unit_of_measurement": "kWh"})
        await ha.async_block_till_done()
    set_car(ha, soc=90, charging="off")
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    # 100->105, then 105->106 across the unavailable spell; the drop to 0 and the
    # jumps to 107 and 500 are glitches, and 500->108 is a drop.
    assert c["kwh_meter"] == 6.0


async def test_price_sensor_unavailable_all_session_falls_back_to_the_rate(ha, advance):
    ha.states.async_set("sensor.meter", "100", {"unit_of_measurement": "kWh"})
    ha.states.async_set("sensor.price", "unavailable")
    entry = await add_car(ha, {**BASE_CONF, "charger_energy_entity": "sensor.meter", "price_entity": "sensor.price"})
    await ha.async_add_executor_job(entry.runtime_data.db.save_rate, {"location": "Home", "valid_from": 0, "rate": 0.2})
    set_car(ha, charging="on")
    await ha.async_block_till_done()
    ha.states.async_set("sensor.meter", "110", {"unit_of_measurement": "kWh"})
    set_car(ha, soc=90, charging="off")
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert (c["cost"], c["cost_source"]) == (2.0, "rate")


async def test_power_only_charge_is_kept_when_the_battery_percent_lags(ha, car, advance):
    """No meter: the car's charging power says 7 kWh went in, though SoC hasn't updated yet."""
    set_car(ha, charging="on", power=7)
    await ha.async_block_till_done()
    await advance(hours=1)
    set_car(ha, power=0, charging="off")
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["kwh_power"] == pytest.approx(7, abs=0.01)
    assert c["kwh_source"] == "power"


async def test_a_pause_shorter_than_the_gap_is_one_session(ha, car, advance):
    set_car(ha, charging="on", power=7)
    await advance(minutes=30)
    set_car(ha, charging="off", power=0)
    await advance(minutes=5)
    set_car(ha, charging="on", power=7)
    await advance(minutes=30)
    set_car(ha, charging="off", power=0, soc=95)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["kwh_power"] == pytest.approx(7, abs=0.01)  # the paused 5 minutes don't count


async def test_charge_survives_a_restart_while_mbapi2020_is_still_loading(ha, car, advance):
    """At start-up the car's sensors are often unavailable for a while; that's not 'charging stopped'."""
    set_car(ha, charging="on", power=7)
    await advance(minutes=30)
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    set_car(ha, charging="unavailable")
    await ha.config_entries.async_setup(car.entry_id)
    await ha.async_block_till_done()
    await advance(minutes=15)
    set_car(ha, charging="on", power=7)
    await advance(minutes=15)
    set_car(ha, charging="off", power=0, soc=95)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["end_ts"] - c["start_ts"] == pytest.approx(60 * 60, abs=5)


async def test_charge_that_ended_while_ha_was_down_does_not_count_the_downtime(ha, car, advance):
    set_car(ha, charging="on", power=7)
    await advance(hours=1)
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    await advance(hours=3)  # HA down; the charge stopped in here
    set_car(ha, charging="off", power=0, soc=90)
    await ha.config_entries.async_setup(car.entry_id)
    await ha.async_block_till_done()
    await advance(minutes=1)
    [c] = await charges(ha, car)
    # The hour we saw, and nothing for the unseen part: never 4 h x 7 kW.
    assert c["kwh_power"] == pytest.approx(7, abs=0.01)
    assert c["end_ts"] - c["start_ts"] == pytest.approx(3600, abs=5)


async def test_plugging_in_on_arrival_marks_the_park_charged(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, soc=75, ignition="0")
    await advance(minutes=1)
    set_car(ha, charging="on", power=7)  # plugged in before the trip closed
    await advance(minutes=3)
    set_car(ha, soc=78)
    [t] = await trips(ha, car)
    assert t["soc_end"] == 75  # the level when charging began
    await advance(hours=2)
    set_car(ha, soc=90, power=0, charging="off")
    await advance(minutes=11)
    await advance(hours=8)
    set_car(ha, soc=89)
    await drive(ha, advance)
    t2 = max(await trips(ha, car), key=lambda t: t["start_ts"])
    assert t2["park_charged"] is True
    assert t2["park_soc_drop"] == 1
    assert t2["park_drain_hours"] < t2["park_hours"]


async def test_two_cars_on_one_meter_share_it_by_charging_power(ha, advance):
    ha.states.async_set("sensor.meter", "100", {"unit_of_measurement": "kWh"})
    base_states(ha, "car2")
    a = await add_car(ha, {**BASE_CONF, "charger_energy_entity": "sensor.meter"})
    b = await add_car(
        ha,
        {**{k: v.replace("car", "car2") if isinstance(v, str) and "car" in v and "_entity" in k else v for k, v in BASE_CONF.items()},
         "car_name": "Second", "charger_energy_entity": "sensor.meter"},
        unique_id="VIN2", title="Second",
    )
    set_car(ha, charging="on", power=7.5)
    set_car(ha, "car2", charging="on", power=2.5)
    await ha.async_block_till_done()
    ha.states.async_set("sensor.meter", "110", {"unit_of_measurement": "kWh"})
    await ha.async_block_till_done()
    set_car(ha, charging="off", power=0, soc=90)
    set_car(ha, "car2", charging="off", power=0, soc=85)
    await advance(minutes=11)
    [ca] = await charges(ha, a)
    [cb] = await charges(ha, b)
    assert (ca["kwh_meter"], cb["kwh_meter"]) == (7.5, 2.5)


async def test_resuming_after_a_pause_counts_power_even_if_the_reading_never_changed(ha, car, advance):
    """Some cars keep reporting the same power through a short pause."""
    set_car(ha, charging="on", power=7)
    await advance(minutes=30)
    set_car(ha, charging="off")
    await advance(minutes=5)
    set_car(ha, charging="on")
    await advance(minutes=30)
    set_car(ha, charging="off", power=0, soc=95)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["kwh_power"] == pytest.approx(7, abs=0.01)


PLUG_CONF = {**BASE_CONF, "plug_ac_entity": "sensor.car_plug_ac", "plug_dc_entity": "sensor.car_plug_dc"}


async def test_the_plug_sensors_give_the_connector_and_plugged_times(ha, advance):
    set_car(ha, plug_ac="2", plug_dc="2")
    entry = await add_car(ha, PLUG_CONF)
    set_car(ha, plug_ac="0")  # cable in at 18:00
    await advance(hours=1)
    set_car(ha, charging="on", power=7)  # off-peak charging starts later
    await advance(hours=2)
    set_car(ha, charging="off", power=0, soc=95)
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["connector"] == "AC"
    assert c["start_ts"] - c["plugged_ts"] == pytest.approx(3600, abs=5)
    assert c["unplugged_ts"] is None
    await advance(hours=1)
    set_car(ha, plug_ac="1")  # taken out of the wallbox the next morning
    await advance(minutes=1)
    [c] = await charges(ha, entry)
    assert c["unplugged_ts"] - c["end_ts"] == pytest.approx(3600 + 11 * 60, abs=10)


async def test_a_rapid_charge_unplugged_before_it_closes_is_dc(ha, advance):
    set_car(ha, plug_ac="2", plug_dc="2")
    entry = await add_car(ha, PLUG_CONF)
    set_car(ha, charging="on", power=90)  # the car reports charging before the plug
    await ha.async_block_till_done()
    set_car(ha, plug_dc="0")
    await advance(minutes=25)
    set_car(ha, charging="off", power=0, soc=80)
    await advance(minutes=2)
    set_car(ha, plug_dc="2")
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["connector"] == "DC"
    assert c["plugged_ts"] == pytest.approx(c["start_ts"], abs=1)
    assert c["unplugged_ts"] - c["end_ts"] == pytest.approx(120, abs=5)


@pytest.mark.parametrize(("power", "connector"), [(7, "AC"), (90, "DC")])
async def test_both_plugs_reported_connected_goes_by_charging_power(ha, advance, power, connector):
    """Some cars report the AC and DC couplers both connected, in either order."""
    set_car(ha, plug_ac="2", plug_dc="2")
    entry = await add_car(ha, PLUG_CONF)
    set_car(ha, plug_dc="0")  # the DC report happens to arrive first
    set_car(ha, plug_ac="0")
    await advance(hours=1)
    set_car(ha, charging="on", power=power)
    await advance(hours=1)
    set_car(ha, charging="off", power=0, soc=95)
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["connector"] == connector
    set_car(ha, plug_dc="2")
    set_car(ha, plug_ac="2")
    await advance(minutes=1)
    [c] = await charges(ha, entry)
    assert c["unplugged_ts"] is not None


async def test_both_plugs_connected_after_charging_began(ha, advance):
    set_car(ha, plug_ac="2", plug_dc="2")
    entry = await add_car(ha, PLUG_CONF)
    set_car(ha, charging="on", power=7)
    await ha.async_block_till_done()
    set_car(ha, plug_dc="0")
    set_car(ha, plug_ac="0")
    await advance(hours=1)
    set_car(ha, charging="off", power=0, soc=95)
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["connector"] == "AC"


async def test_both_plugs_connected_with_no_power_reading_is_left_blank(ha, advance):
    set_car(ha, plug_ac="2", plug_dc="2")
    entry = await add_car(ha, {k: v for k, v in PLUG_CONF.items() if k != "charge_power_entity"})
    set_car(ha, plug_dc="0")
    set_car(ha, plug_ac="0")
    set_car(ha, charging="on")
    await advance(hours=1)
    set_car(ha, charging="off", soc=95)
    await advance(minutes=11)
    set_car(ha, plug_dc="2")
    set_car(ha, plug_ac="2")
    await advance(minutes=1)
    [c] = await charges(ha, entry)
    assert c["connector"] is None
    assert c["unplugged_ts"] is not None  # still timed without a connector


async def test_without_plug_sensors_charges_have_no_connector(ha, car, advance):
    set_car(ha, charging="on", power=7)
    await advance(hours=1)
    set_car(ha, charging="off", power=0, soc=90)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert (c["connector"], c["plugged_ts"], c["unplugged_ts"]) == (None, None, None)


async def test_the_plug_sensors_are_found_on_the_mbapi2020_car(ha, advance):
    """No setting needed: the coupler sensors sit next to the odometer in mbapi2020."""
    from homeassistant.helpers import entity_registry as er

    reg = er.async_get(ha)
    odo = reg.async_get_or_create("sensor", "mbapi2020", "wdd123_odometer").entity_id
    plug = reg.async_get_or_create("sensor", "mbapi2020", "wdd123_chargecouplerdcstatus").entity_id
    ha.states.async_set(odo, "1000", {"unit_of_measurement": "km"})
    ha.states.async_set(plug, "0")
    entry = await add_car(ha, {**BASE_CONF, "odometer_entity": odo})
    set_car(ha, charging="on", power=50)
    await advance(minutes=30)
    set_car(ha, charging="off", power=0, soc=90)
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["connector"] == "DC"
    assert c["plugged_ts"] is None  # plugged in before the logbook started: time unknown


async def _mercedes_car(ha):
    """A car on mbapi2020 whose account lists charging history (mbapi2020 0.46+)."""
    from homeassistant.helpers import entity_registry as er

    reg = er.async_get(ha)
    odo = reg.async_get_or_create("sensor", "mbapi2020", "WDD123_odometer").entity_id
    session = reg.async_get_or_create("sensor", "mbapi2020", "wdd123_charging_last_session").entity_id
    ha.states.async_set(odo, "1000", {"unit_of_measurement": "km"})
    entry = await add_car(ha, {**BASE_CONF, "odometer_entity": odo})
    return entry, session


def _listed(ha, session, start, end, **attrs):
    from datetime import UTC, datetime

    end_dt = datetime.fromtimestamp(end, UTC)
    ha.states.async_set(
        session,
        end_dt.isoformat(),
        {"start": datetime.fromtimestamp(start, UTC), "end": end_dt, "energy": 20.0, **attrs},
    )


async def test_a_public_charge_takes_the_price_mercedes_lists(ha, advance):
    import time

    entry, session = await _mercedes_car(ha)
    set_car(ha, pos=AWAY)
    set_car(ha, charging="on", power=50)
    await advance(minutes=30)
    set_car(ha, charging="off", power=0, soc=90)
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["cost"] is None and c["cost_source"] is None  # no rate for the place yet
    # Mercedes counts from payment to unplugging, so its times are a little wider.
    _listed(
        ha, session, c["start_ts"] - 120, c["end_ts"] + 300,
        cost=7.15, currency="GBP", type="PUBLIC", location="Shell Melton Rd",
    )
    await ha.async_block_till_done()
    await ha.async_block_till_done()
    [c] = await charges(ha, entry)
    assert (c["cost"], c["cost_source"], c["station"]) == (7.15, "mercedes", "Shell Melton Rd")
    assert c["end_ts"] < time.time()


async def test_mercedes_leaves_home_and_unmatched_charges_alone(ha, advance):
    entry, session = await _mercedes_car(ha)
    set_car(ha, charging="on", power=7)  # at home
    await advance(minutes=30)
    set_car(ha, charging="off", power=0, soc=90)
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    start, end = c["start_ts"], c["end_ts"]
    # A home session from Mercedes is ignored: the logbook's own home cost is better.
    _listed(ha, session, start, end, cost=1.94, currency="GBP", type="PRIVATE_HOME")
    await ha.async_block_till_done()
    # Even marked public, it never lands on a charge logged at home.
    _listed(ha, session, start, end, cost=2.0, currency="GBP", type="PUBLIC", location="X")
    await ha.async_block_till_done()
    # Nor on a charge hours away.
    _listed(ha, session, end + 3 * 3600, end + 4 * 3600, cost=3.0, currency="GBP", type="PUBLIC")
    await ha.async_block_till_done()
    await ha.async_block_till_done()
    [c] = await charges(ha, entry)
    assert c["cost_source"] != "mercedes" and c["station"] is None


async def test_a_public_charge_listed_late_is_found_in_the_sessions_list(ha, advance):
    """mbapi2020 after 0.46.0 lists this month's and last month's sessions. A public
    session Mercedes lists late, behind a newer home one, is only in that list."""
    from datetime import UTC, datetime

    def iso(ts):
        return datetime.fromtimestamp(ts, UTC)

    entry, session = await _mercedes_car(ha)
    set_car(ha, pos=AWAY)
    set_car(ha, charging="on", power=50)
    await advance(minutes=30)
    set_car(ha, charging="off", power=0, soc=90)
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    home = {"start": iso(c["end_ts"] + 7200), "end": iso(c["end_ts"] + 9000), "energy": 20.0,
            "cost": 1.4, "currency": "GBP", "type": "PRIVATE_HOME"}
    # Right after a restart the list is empty: that means not read yet, so nothing changes.
    ha.states.async_set(session, home["end"].isoformat(), {**home, "sessions": []})
    await ha.async_block_till_done()
    late = {"start": iso(c["start_ts"] - 60), "end": iso(c["end_ts"] + 120), "energy": 30.0,
            "cost": 11.2, "currency": "GBP", "type": "PUBLIC", "location": "Gridserve Braintree"}
    ha.states.async_set(session, home["end"].isoformat(), {**home, "sessions": [late, home]})
    await ha.async_block_till_done()
    await ha.async_block_till_done()
    [c] = await charges(ha, entry)
    assert (c["cost"], c["cost_source"], c["station"]) == (11.2, "mercedes", "Gridserve Braintree")
