"""The live logger's less common paths: trip counters, miles, restarts, away charges, open items."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from .conftest import AWAY, BASE_CONF, HOME, add_car, charges, set_car, trips

TRIP_SENSOR = "binary_sensor.test_car_logbook_trip_in_progress"
CHARGE_SENSOR = "binary_sensor.test_car_logbook_charging_session"
COUNTER_CONF = {**BASE_CONF, "trip_distance_entity": "sensor.car_distance"}


def odo_miles(ha: HomeAssistant, value: float) -> None:
    ha.states.async_set("sensor.car_odometer", str(value), {"unit_of_measurement": "mi"})


async def restart(ha: HomeAssistant, entry, while_down=None) -> None:
    """Unload the car, change states while it's down, and set it up again."""
    await ha.config_entries.async_unload(entry.entry_id)
    await ha.async_block_till_done()
    if while_down:
        while_down()
    await ha.config_entries.async_setup(entry.entry_id)
    await ha.async_block_till_done()


# ----- trip distance --------------------------------------------------------------------


async def test_trip_counter_gives_the_distance_and_survives_a_reset(ha, advance):
    """The 0.1-resolution counter beats a whole-mile odometer, and a reset to 0 mid-trip
    (after a long park the car clears it) carries on counting from 0."""
    odo_miles(ha, 1000)
    set_car(ha, distance=0)
    entry = await add_car(ha, COUNTER_CONF)
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, distance=3.0)
    await advance(minutes=5)
    set_car(ha, distance=0)  # reset
    await advance(minutes=1)
    set_car(ha, distance=5.0, pos=AWAY)
    odo_miles(ha, 1005)  # 8.05 km, rounded to whole miles
    set_car(ha, ignition="0")
    await advance(minutes=4)
    [t] = await trips(ha, entry)
    assert t["distance_km"] == 8.0
    assert t["odo_start_km"] == pytest.approx(1609.344)
    assert t["odo_end_km"] == pytest.approx(1005 * 1.609344)


async def test_odometer_wins_when_the_counter_missed_updates(ha, advance):
    """More than 2 km apart: a counter update was missed, so trust the odometer."""
    set_car(ha, distance=0)
    entry = await add_car(ha, COUNTER_CONF)
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, distance=3.0)
    await advance(minutes=10)
    set_car(ha, odometer=1020, pos=AWAY, ignition="0")
    await advance(minutes=4)
    [t] = await trips(ha, entry)
    assert t["distance_km"] == 20


async def test_a_counter_rise_starts_a_trip_the_stale_check_closed(ha, advance):
    set_car(ha, distance=0)
    entry = await add_car(ha, COUNTER_CONF)
    set_car(ha, ignition="4")
    await advance(minutes=1)
    set_car(ha, distance=5.0, odometer=1005)
    await advance(minutes=31)  # stuck "on" with no movement: trip 1 closed
    assert ha.states.get(TRIP_SENSOR).state == "off"
    set_car(ha, distance=6.0)
    await ha.async_block_till_done()
    assert ha.states.get(TRIP_SENSOR).state == "on"
    assert len(await trips(ha, entry)) == 1


async def test_steady_movement_keeps_a_long_drive_open(ha, car, advance):
    """The 30-minute stale check counts from the last movement, not the start."""
    set_car(ha, ignition="4")
    for i in range(1, 7):
        await advance(minutes=10)
        set_car(ha, pos=(52.0 + 0.01 * i, -1.0), odometer=1000 + 10 * i)
        await ha.async_block_till_done()
    assert ha.states.get(TRIP_SENSOR).state == "on"
    set_car(ha, ignition="0")
    await advance(minutes=4)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 60
    assert t["point_count"] == 7  # the start and six fixes


async def test_a_resent_gps_fix_is_not_a_new_route_point(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=5)
    for _ in range(2):
        ha.states.async_set("device_tracker.car", "not_home", {"latitude": 52.05, "longitude": -1.0, "timestamp": "t1"})
        await advance(minutes=1)
    # Same fix time, nudged position (rounding in the API): still the same fix.
    ha.states.async_set("device_tracker.car", "not_home", {"latitude": 52.0501, "longitude": -1.0, "timestamp": "t1"})
    await advance(minutes=1)
    set_car(ha, odometer=1010, ignition="0")
    await advance(minutes=4)
    [t] = await trips(ha, car)
    pts = (await ha.async_add_executor_job(car.runtime_data.db.raw_trip, t["id"]))["points"]
    # The start, t1 once, and the end where the car stopped (at ignition off, not the nudge).
    assert [p[1] for p in pts] == [52.0, 52.05, 52.0501]
    assert pts[-1][0] == round(t["end_ts"])


# ----- ignition codes (open item L1) ------------------------------------------------------


async def test_ignition_1_keeps_the_trip_open_until_the_stale_check(ha, car, advance):
    """mbapi2020 reports 1 for "off" (0 is "lock"); only 0 counts as off today.

    Pins current behaviour: a car parked at 1 keeps its trip open, and the trip
    is only closed by the 30-minute stale check, ending at the last movement.
    The EQS goes 4 -> 0; check the CLA before changing IGNITION_OFF.
    """
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, pos=AWAY, odometer=1015)
    await advance(minutes=1)
    set_car(ha, ignition="1")
    await advance(minutes=4)
    assert ha.states.get(TRIP_SENSOR).state == "on"  # the stop time doesn't apply
    await advance(minutes=27)
    assert ha.states.get(TRIP_SENSOR).state == "off"
    [t] = await trips(ha, car)
    assert t["distance_km"] == 15
    assert t["end_ts"] - t["start_ts"] == pytest.approx(10 * 60, abs=2)


@pytest.mark.xfail(strict=True, reason="Open item L1: ignition 1 (off) counts as driving")
async def test_ignition_1_ends_the_trip_after_the_stop_time(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, pos=AWAY, odometer=1015)
    set_car(ha, ignition="1")
    await advance(minutes=4)
    assert ha.states.get(TRIP_SENSOR).state == "off"


# ----- restarts -----------------------------------------------------------------------------


async def test_restart_mid_drive_with_the_ignition_still_on_keeps_one_trip(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=AWAY)
    await ha.async_block_till_done()
    await restart(ha, car)
    assert ha.states.get(TRIP_SENSOR).state == "on"
    await advance(minutes=10)
    set_car(ha, odometer=1025, pos=HOME, ignition="0")
    await advance(minutes=4)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 25
    assert t["odo_start_km"] == 1000


async def test_restart_while_the_car_is_being_driven_starts_a_trip(ha, car, advance):
    """Ignition went on while HA was down: the trip starts at the restart."""
    await restart(ha, car, lambda: set_car(ha, ignition="4"))
    assert ha.states.get(TRIP_SENSOR).state == "on"
    await advance(minutes=10)
    set_car(ha, odometer=1012, pos=AWAY, ignition="0")
    await advance(minutes=4)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 12


async def test_restart_mid_trip_in_movement_mode_ends_after_the_stop_time(ha, advance):
    conf = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    entry = await add_car(ha, conf)
    set_car(ha, odometer=1004)
    await advance(minutes=1)
    set_car(ha, odometer=1009, pos=AWAY)
    await ha.async_block_till_done()
    await restart(ha, entry)
    assert ha.states.get(TRIP_SENSOR).state == "on"
    await advance(minutes=4)
    assert ha.states.get(TRIP_SENSOR).state == "off"
    [t] = await trips(ha, entry)
    assert t["distance_km"] == 9


async def test_restart_while_charging_started_picks_up_the_charge(ha, car, advance):
    await restart(ha, car, lambda: set_car(ha, charging="on", power=7))
    assert ha.states.get(CHARGE_SENSOR).state == "on"
    await advance(hours=1)
    set_car(ha, charging="off", power=0, soc=87)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["kwh_power"] == pytest.approx(7, abs=0.01)


# ----- charging -------------------------------------------------------------------------------


async def test_away_charge_ignores_the_home_meter_and_car_power(ha, advance):
    """Charging away from home: the home meter isn't this car's, and its power isn't
    costed at the home price. kWh comes from the battery % gained."""
    ha.states.async_set("sensor.meter", "100", {"unit_of_measurement": "kWh"})
    ha.states.async_set("sensor.price", "25", {"unit_of_measurement": "p/kWh"})
    entry = await add_car(ha, {**BASE_CONF, "charger_energy_entity": "sensor.meter", "price_entity": "sensor.price"})
    set_car(ha, pos=AWAY, soc=50)
    set_car(ha, charging="on", power=50)
    await ha.async_block_till_done()
    await advance(minutes=30)
    ha.states.async_set("sensor.meter", "105", {"unit_of_measurement": "kWh"})  # someone else at home
    set_car(ha, soc=80, power=0, charging="off")
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["at_home"] is False and c["place"] is None
    assert (c["kwh_meter"], c["kwh_power"], c["kwh_car"]) == (None, None, 30.0)
    assert (c["kwh"], c["kwh_source"]) == (30.0, "battery")
    assert c["cost"] is None and c["cost_source"] is None  # no rate for an unnamed place
    assert c["max_power_kw"] == 50


async def test_power_only_charge_is_costed_at_each_price_in_turn(ha, advance):
    ha.states.async_set("sensor.price", "10", {"unit_of_measurement": "p/kWh"})
    entry = await add_car(ha, {**BASE_CONF, "price_entity": "sensor.price"})
    set_car(ha, charging="on", power=7)
    await advance(hours=1)
    ha.states.async_set("sensor.price", "30", {"unit_of_measurement": "p/kWh"})
    await advance(hours=1)
    set_car(ha, charging="off", power=0, soc=94)
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["kwh_power"] == pytest.approx(14, abs=0.01)
    assert c["cost"] == pytest.approx(0.7 + 2.1, abs=0.01)
    assert c["cost_source"] == "power"


async def test_a_charge_that_added_nothing_is_not_recorded(ha, car, advance):
    """Plugged in but the car was already full (or the charger never started)."""
    set_car(ha, charging="on", power=0)
    await advance(minutes=20)
    set_car(ha, charging="off")
    await advance(minutes=11)
    assert await charges(ha, car) == []
    assert ha.states.get(CHARGE_SENSOR).state == "off"


async def test_a_charge_that_added_nothing_still_marks_the_park_charged(ha, car, advance):
    """Pins current behaviour: the park is marked charged as soon as charging starts,
    so a session that added nothing still leaves this park out of idle drain."""
    from .test_logger import drive

    await drive(ha, advance)
    set_car(ha, charging="on", power=0)
    await advance(minutes=20)
    set_car(ha, charging="off")
    await advance(minutes=11)
    await advance(hours=10)
    set_car(ha, soc=75)
    await drive(ha, advance)
    t2 = max(await trips(ha, car), key=lambda t: t["start_ts"])
    assert t2["park_charged"] is True
    assert t2["park_soc_drop"] == 1  # still measured, from the end of the session


async def test_a_charge_longer_than_the_gap_after_a_stop_is_two_sessions(ha, car, advance):
    set_car(ha, charging="on", power=7)
    await advance(minutes=30)
    set_car(ha, charging="off", power=0, soc=84)
    await advance(minutes=11)
    set_car(ha, charging="on", power=7)
    await advance(minutes=30)
    set_car(ha, charging="off", power=0, soc=88)
    await advance(minutes=11)
    rows = sorted(await charges(ha, car), key=lambda c: c["start_ts"])
    assert [round(c["kwh_power"], 2) for c in rows] == [3.5, 3.5]
    assert (rows[0]["soc_start"], rows[0]["soc_end"], rows[1]["soc_end"]) == (80, 84, 88)


# ----- 0.36.4: driving off before a charge closes, and trips across a restart ---------------

async def rapid_charge_then_drive(ha, advance, soc_after_drive: float) -> None:
    """A 20 to 80% rapid charge away from home, then driving off within the 10 minute gap."""
    set_car(ha, pos=AWAY, soc=20)
    await advance(minutes=1)
    set_car(ha, charging="on", power=150)
    await advance(minutes=25)
    set_car(ha, soc=80, power=0, charging="off")
    await advance(minutes=2)
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, odometer=1030, soc=soc_after_drive)
    await advance(minutes=5)  # the charge closes while driving


@pytest.mark.parametrize("soc_after_drive", [75, 19])
async def test_driving_off_before_a_charge_closes_keeps_its_end_battery(ha, car, advance, soc_after_drive):
    await rapid_charge_then_drive(ha, advance, soc_after_drive)
    [c] = await charges(ha, car)
    assert c["soc_end"] == 80
    assert c["kwh_car"] == 60


async def test_a_charge_that_resumes_after_a_trip_starts_reads_the_battery_at_the_end(ha, car, advance):
    """Sat in the car with the ignition on during a pause: charging resumes, so it ends later."""
    set_car(ha, soc=20, charging="on", power=7)
    await advance(hours=1)
    set_car(ha, power=0, charging="off", soc=30)
    await advance(minutes=1)
    set_car(ha, ignition="4")
    await advance(minutes=1)
    set_car(ha, charging="on", power=7)
    await advance(hours=1)
    set_car(ha, power=0, charging="off", soc=40)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["soc_end"] == 40


async def test_restart_with_the_odometer_unavailable_waits_for_it(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010)

    def down():
        set_car(ha, ignition="0")
        ha.states.async_set("sensor.car_odometer", "unavailable")

    await restart(ha, car, down)
    await advance(seconds=5)
    assert await trips(ha, car) == []
    assert ha.states.get(TRIP_SENSOR).state == "on"
    set_car(ha, odometer=1010)
    await advance(minutes=1)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 10


async def test_restart_with_every_sensor_unavailable_keeps_an_old_trip(ha, car, advance):
    """The ignition is unavailable too, and the trip looks stale: still wait for the odometer."""
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010)
    await ha.async_block_till_done()
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    await advance(hours=1)  # HA is down
    for entity_id in ("sensor.car_ignition", "sensor.car_odometer"):
        ha.states.async_set(entity_id, "unavailable")
    await ha.config_entries.async_setup(car.entry_id)
    await ha.async_block_till_done()
    await advance(minutes=3)
    assert await trips(ha, car) == []
    set_car(ha, odometer=1010, ignition="0")
    await advance(minutes=1)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 10


async def test_restart_in_movement_mode_with_the_odometer_unavailable_waits_for_it(ha, advance):
    """Without an ignition sensor a restart can't tell whether the car drove on while HA
    was down, so the trip waits for the odometer rather than trusting the last reading."""
    conf = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    entry = await add_car(ha, conf)
    set_car(ha, odometer=1004)
    await advance(minutes=1)
    set_car(ha, odometer=1009, pos=AWAY)
    await ha.async_block_till_done()
    await restart(ha, entry, lambda: ha.states.async_set("sensor.car_odometer", "unavailable"))
    await advance(minutes=4)
    assert await trips(ha, entry) == []
    set_car(ha, odometer=1009)
    await advance(minutes=1)
    [t] = await trips(ha, entry)
    assert t["distance_km"] == 9
    assert (t["end_lat"], t["end_lon"]) == AWAY


async def test_an_odometer_that_never_comes_back_ends_the_trip_after_half_an_hour(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, pos=AWAY)

    def down():
        set_car(ha, ignition="0")
        ha.states.async_set("sensor.car_odometer", "unavailable")

    await restart(ha, car, down)
    for _ in range(29):
        await advance(minutes=1)
    assert ha.states.get(TRIP_SENSOR).state == "on"
    for _ in range(3):
        await advance(minutes=1)
    assert ha.states.get(TRIP_SENSOR).state == "off"


async def test_a_trip_that_ended_while_ha_was_down_ends_at_the_last_movement(ha, car, advance):
    """A 20 minute drive, then 3 hours with HA down: the trip is 20 minutes, not 200."""
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=AWAY)
    await advance(minutes=10)
    set_car(ha, odometer=1020, pos=HOME)
    await ha.async_block_till_done()
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    set_car(ha, ignition="0")
    await advance(hours=3)
    await ha.config_entries.async_setup(car.entry_id)
    await ha.async_block_till_done()
    await advance(seconds=1)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 20
    assert t["end_ts"] - t["start_ts"] == pytest.approx(20 * 60, abs=5)


async def test_a_trip_the_database_refuses_is_kept_and_saved_later(ha, car, advance, caplog):
    import sqlite3
    from unittest.mock import patch

    db = car.runtime_data.db
    real = db.add_trip
    with patch.object(db, "add_trip", side_effect=sqlite3.OperationalError("database or disk is full")):
        set_car(ha, ignition="4")
        await advance(minutes=10)
        set_car(ha, odometer=1012, pos=AWAY, ignition="0")
        await advance(minutes=4)
    assert "couldn't save a trip" in caplog.text
    assert await trips(ha, car) == []
    # It survives a restart too.
    await restart(ha, car)
    with patch.object(db, "add_trip", side_effect=real):
        await advance(minutes=1)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 12


async def test_a_charge_the_database_refuses_is_saved_later(ha, car, advance):
    import sqlite3
    from unittest.mock import patch

    db = car.runtime_data.db
    real = db.add_charge
    with patch.object(db, "add_charge", side_effect=sqlite3.OperationalError("database is locked")):
        set_car(ha, charging="on", power=7)
        await advance(hours=1)
        set_car(ha, charging="off", power=0, soc=87)
        await advance(minutes=11)
    assert await charges(ha, car) == []
    with patch.object(db, "add_charge", side_effect=real):
        await advance(minutes=5)
    [c] = await charges(ha, car)
    assert c["kwh_power"] == pytest.approx(7, abs=0.01)


async def test_a_steady_charge_records_its_first_reading_as_the_peak(ha, car, advance):
    """A rapid charge at a steady 150 kW sends no further power reading."""
    set_car(ha, pos=AWAY, power=150)
    await ha.async_block_till_done()
    set_car(ha, charging="on")
    await advance(minutes=20)
    set_car(ha, charging="off", soc=95)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["max_power_kw"] == 150


# ----- 0.36.5: the second review of 0.36.4 ---------------------------------------------------

async def test_a_restart_before_the_trip_closes_still_closes_it(ha, car, advance):
    """Ignition off, then HA restarts inside the stop time, before the car's sensors load."""
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=AWAY, ignition="0")
    await advance(minutes=1)

    def down():
        for entity_id in ("sensor.car_ignition", "sensor.car_odometer"):
            ha.states.async_set(entity_id, "unavailable")

    await restart(ha, car, down)
    await advance(minutes=1)
    set_car(ha, ignition="0", odometer=1010)  # the sensors load: "off" again changes nothing
    await advance(minutes=3)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 10
    assert ha.states.get(TRIP_SENSOR).state == "off"


async def test_a_new_drive_during_the_wait_for_the_odometer_is_its_own_trip(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=AWAY)

    def down():
        set_car(ha, ignition="0")
        ha.states.async_set("sensor.car_odometer", "unavailable")

    await restart(ha, car, down)
    await advance(minutes=5)  # waiting for the odometer
    set_car(ha, ignition="4")  # off again, before the odometer is back
    await advance(minutes=1)
    set_car(ha, odometer=1010)  # its first reading: where the first trip ended
    await advance(minutes=10)
    set_car(ha, odometer=1025, pos=HOME, ignition="0")
    await advance(minutes=4)
    first, second = sorted(await trips(ha, car), key=lambda t: t["start_ts"])
    assert first["distance_km"] == 10
    assert second["distance_km"] == 15
    assert second["odo_start_km"] == 1010


async def test_a_new_drive_after_the_odometer_is_back_is_its_own_trip(ha, car, advance):
    """The old trip is overdue and the odometer is readable: it closes at once."""
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=AWAY)

    def down():
        set_car(ha, ignition="0")
        ha.states.async_set("sensor.car_odometer", "unavailable")

    await restart(ha, car, down)
    await advance(minutes=5)
    car.runtime_data._end_timer()  # as if the odometer and ignition came back together
    car.runtime_data._end_timer = None
    set_car(ha, odometer=1010)
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1022, pos=HOME, ignition="0")
    await advance(minutes=4)
    first, second = sorted(await trips(ha, car), key=lambda t: t["start_ts"])
    assert (first["distance_km"], second["distance_km"]) == (10, 12)


async def test_driving_on_while_ha_was_down_ends_at_the_restart(ha, car, advance):
    """The odometer shows it drove on after the last movement seen: no impossible speed."""
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, odometer=1005, pos=AWAY)
    await ha.async_block_till_done()
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    await advance(hours=1)  # HA down; the car drives another 95 km
    set_car(ha, odometer=1100, ignition="0", pos=HOME)
    await ha.config_entries.async_setup(car.entry_id)
    await ha.async_block_till_done()
    await advance(seconds=1)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 100
    assert t["end_ts"] - t["start_ts"] == pytest.approx(65 * 60, abs=5)


async def test_waiting_in_the_car_while_charging_keeps_the_charge_end_battery(ha, car, advance):
    """The trip began with the ignition on during the charge; the level is kept when it moves."""
    set_car(ha, pos=AWAY, soc=20)
    await advance(minutes=1)
    set_car(ha, charging="on", power=150)
    await advance(minutes=1)
    set_car(ha, ignition="4")  # sitting in the car
    await advance(minutes=25)
    set_car(ha, soc=80, power=0, charging="off")
    await advance(minutes=2)
    set_car(ha, pos=HOME)  # drives off
    await advance(minutes=1)
    set_car(ha, odometer=1030, soc=75)
    await advance(minutes=10)
    [c] = await charges(ha, car)
    assert c["soc_end"] == 80


async def test_a_missed_trip_isnt_logged_while_a_trip_is_unsaved(ha, car, advance):
    """Trip 2 can't be saved for a while; trip 3's odometer gap from trip 1 is trip 2, not missed driving."""
    import sqlite3
    from unittest.mock import patch

    db = car.runtime_data.db
    real = db.add_trip
    refused = []

    def flaky(trip):
        if trip["distance_km"] == 12 and len(refused) < 3:
            refused.append(trip)
            raise sqlite3.OperationalError("database is locked")
        return real(trip)

    async def drive_to(odo, pos):
        set_car(ha, ignition="4")
        await advance(minutes=10)
        set_car(ha, odometer=odo, pos=pos, ignition="0")
        await advance(minutes=4)
        await advance(minutes=1)

    with patch.object(db, "add_trip", side_effect=flaky):
        await drive_to(1005, AWAY)
        await drive_to(1017, HOME)  # refused
        await drive_to(1025, AWAY)  # the retry before it is refused too
        for _ in range(3):
            await advance(minutes=5)
    rows = await trips(ha, car)
    assert sorted(t["distance_km"] for t in rows) == [5, 8, 12]
    assert not any(t.get("gap") for t in rows)


# ----- 0.36.7: the third review --------------------------------------------------------------

async def stop_with_no_odometer(ha, advance) -> None:
    """Drive to AWAY and switch off while the odometer is unavailable, then wait past the stop time."""
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=AWAY, soc=70)
    await advance(minutes=1)
    ha.states.async_set("sensor.car_odometer", "unavailable")
    set_car(ha, ignition="0")
    await advance(minutes=4)  # past the stop time, waiting for the odometer
    set_car(ha, ignition="4")  # sets off again


async def test_a_trip_set_apart_ends_where_it_stopped(ha, car, advance):
    await stop_with_no_odometer(ha, advance)
    await advance(minutes=10)
    set_car(ha, pos=HOME, soc=55)  # the new drive gets home before the odometer is back
    await advance(minutes=1)
    set_car(ha, odometer=1010)
    await advance(minutes=1)
    set_car(ha, odometer=1025, ignition="0")
    await advance(minutes=4)
    first, second = sorted(await trips(ha, car), key=lambda t: t["start_ts"])
    assert (first["end_lat"], first["end_lon"]) == AWAY
    assert first["soc_end"] == 70
    assert first["distance_km"] == 10
    assert second["distance_km"] == 15 and second["soc_end"] == 55


async def test_two_drives_with_no_odometer_between_them_are_one_trip_not_none(ha, car, advance):
    await stop_with_no_odometer(ha, advance)
    await advance(minutes=10)
    set_car(ha, pos=HOME, ignition="0")
    await advance(minutes=4)  # the second drive ends too, still without the odometer
    set_car(ha, odometer=1025)
    await advance(minutes=1)
    [t] = await trips(ha, car)
    assert t["distance_km"] == 25
    assert (t["end_lat"], t["end_lon"]) == HOME


async def test_an_old_restart_time_is_forgotten_once_the_car_drives_on(ha, advance):
    """Movement mode: a quick restart, an hour more driving, then a jump in the odometer
    after a signal gap at the end. The trip still ends at its last movement."""
    conf = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    entry = await add_car(ha, conf)
    set_car(ha, odometer=1004)
    await advance(minutes=1)
    set_car(ha, odometer=1005, pos=AWAY)
    await ha.async_block_till_done()
    await restart(ha, entry)
    for i in range(30):
        await advance(minutes=2)
        set_car(ha, odometer=1005 + i + 1)
    ha.states.async_set("sensor.car_odometer", "unavailable")
    await advance(minutes=1)
    set_car(ha, odometer=1038)  # back, 3 km on: not seen as movement
    await advance(minutes=4)
    [t] = await trips(ha, entry)
    assert t["distance_km"] == 38
    assert t["distance_km"] / ((t["end_ts"] - t["start_ts"]) / 3600) < 100


# ----- 0.36.7: found by the random days (test_scenarios.py) ----------------------------------

async def test_an_odometer_back_from_unavailable_and_higher_counts_as_moving(ha, advance):
    """Movement mode: the trip runs on to the reading after the gap, not to the one before."""
    conf = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    entry = await add_car(ha, conf)
    set_car(ha, odometer=1002, pos=AWAY)
    await advance(minutes=1)
    ha.states.async_set("sensor.car_odometer", "unavailable")
    await advance(minutes=1)
    set_car(ha, odometer=1005)
    await advance(minutes=2)
    set_car(ha, odometer=1006, pos=HOME)
    for _ in range(5):
        await advance(minutes=1)
    [t] = await trips(ha, entry)
    assert t["distance_km"] == 6
    assert t["end_ts"] - t["start_ts"] == 240


async def test_a_drive_while_ha_was_down_after_the_car_stopped_is_a_missed_trip(ha, car, advance):
    """It switched off at AWAY, HA went down within the stop time, and the car was driven
    12 km before HA came back: that drive is not added to the trip that had ended."""
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=AWAY, soc=70)
    await advance(minutes=1)
    set_car(ha, ignition="0")
    await advance(minutes=1)

    def drive_while_down():
        set_car(ha, odometer=1022, pos=HOME, soc=60)
        ha.states.async_set("sensor.car_ignition", "unavailable")

    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    await advance(minutes=40)
    await restart(ha, car, drive_while_down)
    set_car(ha, ignition="0")
    for _ in range(5):
        await advance(minutes=1)
    set_car(ha, ignition="4")
    await advance(minutes=2)
    set_car(ha, odometer=1025, pos=AWAY)
    set_car(ha, ignition="0")
    for _ in range(5):
        await advance(minutes=1)
    rows = sorted(await trips(ha, car), key=lambda t: t["odo_start_km"])
    assert [(t["distance_km"], bool(t.get("gap"))) for t in rows] == [(10, False), (12, True), (3, False)]
    first = rows[0]
    assert (first["end_lat"], first["end_lon"]) == AWAY
    assert first["soc_end"] == 70


async def test_after_a_restart_the_car_driving_on_unseen_ends_the_trip_by_the_restart(ha, car, advance):
    """HA went down mid-drive and came back an hour later with the car 20 km on and the
    ignition still on: the trip ends by the restart, not at the last movement seen (which
    would make 20 km in a minute)."""
    set_car(ha, ignition="4")
    await advance(minutes=1)
    set_car(ha, odometer=1002, pos=AWAY)
    await advance(minutes=1)

    def driven_on():
        ha.states.async_set("sensor.car_odometer", "unavailable")
        ha.states.async_set("sensor.car_ignition", "unavailable")

    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    await advance(hours=1)
    await restart(ha, car, driven_on)
    await advance(minutes=1)
    set_car(ha, odometer=1022, pos=HOME)
    set_car(ha, ignition="4")
    await ha.async_block_till_done()
    await advance(minutes=2)
    set_car(ha, odometer=1024, pos=AWAY)
    set_car(ha, ignition="0")
    for _ in range(5):
        await advance(minutes=1)
    rows = sorted(await trips(ha, car), key=lambda t: t["start_ts"])
    assert sum(t["distance_km"] for t in rows) == 24
    for t in rows:
        hours = max(t["end_ts"] - t["start_ts"], 60) / 3600
        assert t["distance_km"] / hours < 100, [(r["start_ts"], r["end_ts"], r["distance_km"]) for r in rows]


# ----- 0.36.8: long and badly timed sensor dropouts ------------------------------------------

MOVEMENT_CONF = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
MIDWAY = (52.05, -1.05)
FURTHER = (52.15, -1.2)


async def wait(advance, minutes: int) -> None:
    for _ in range(minutes):
        await advance(minutes=1)


async def drive_until_the_odometer_drops(ha, advance) -> None:
    """Movement mode: 10 km seen, then the odometer goes unavailable."""
    set_car(ha, odometer=1002, pos=AWAY)
    await advance(minutes=1)
    set_car(ha, odometer=1010)
    await advance(minutes=1)
    ha.states.async_set("sensor.car_odometer", "unavailable")
    await advance(minutes=1)


async def test_a_long_odometer_gap_is_a_missed_trip_not_an_instant_one(ha, advance):
    entry = await add_car(ha, MOVEMENT_CONF)
    set_car(ha, odometer=1002, pos=AWAY)
    await advance(minutes=1)
    set_car(ha, odometer=1010)
    await wait(advance, 5)
    ha.states.async_set("sensor.car_odometer", "unavailable")
    await advance(hours=6)
    set_car(ha, odometer=1110)  # 100 km, driven while the car was offline
    await wait(advance, 5)
    assert [t["distance_km"] for t in await trips(ha, entry)] == [10]
    set_car(ha, odometer=1112)
    await advance(minutes=1)
    set_car(ha, odometer=1115)
    await wait(advance, 5)
    rows = sorted(await trips(ha, entry), key=lambda t: t["odo_start_km"])
    assert [(t["distance_km"], bool(t.get("gap"))) for t in rows] == [(10, False), (100, True), (5, False)]


async def test_a_dropout_lasting_past_parking_waits_for_the_odometer(ha, advance):
    """The reading noted mid-drive must not stand in for the one at the end."""
    entry = await add_car(ha, MOVEMENT_CONF)
    await drive_until_the_odometer_drops(ha, advance)
    set_car(ha, pos=MIDWAY)
    await advance(minutes=1)
    set_car(ha, pos=FURTHER)
    await wait(advance, 5)
    set_car(ha, odometer=1022)  # back well after the car stopped
    await wait(advance, 3)
    assert [t["distance_km"] for t in await trips(ha, entry)] == [22]


async def test_an_odometer_that_never_comes_back_keeps_the_distance_seen(ha, advance):
    entry = await add_car(ha, MOVEMENT_CONF)
    await drive_until_the_odometer_drops(ha, advance)
    await wait(advance, 40)
    assert [t["distance_km"] for t in await trips(ha, entry)] == [10]


async def test_a_restart_after_parking_without_the_odometer_keeps_the_whole_drive(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=MIDWAY)
    await advance(minutes=1)
    ha.states.async_set("sensor.car_odometer", "unavailable")
    await advance(minutes=10)
    set_car(ha, pos=AWAY, ignition="0")
    await advance(minutes=1)
    await restart(ha, car)
    await advance(minutes=1)
    set_car(ha, odometer=1022)
    await wait(advance, 5)
    assert [t["distance_km"] for t in await trips(ha, car)] == [22]


async def test_a_late_parking_position_is_where_a_set_apart_trip_ends(ha, car, advance):
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=MIDWAY)
    await advance(minutes=1)
    ha.states.async_set("sensor.car_odometer", "unavailable")
    set_car(ha, ignition="0")
    await advance(seconds=30)
    set_car(ha, pos=AWAY)  # the parking fix arrives after the ignition
    await wait(advance, 4)
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, pos=HOME)
    set_car(ha, odometer=1010)
    await advance(minutes=1)
    set_car(ha, odometer=1025, ignition="0")
    await wait(advance, 5)
    first = min(await trips(ha, car), key=lambda t: t["start_ts"])
    assert (first["end_lat"], first["end_lon"]) == AWAY


async def test_a_drive_too_short_to_be_a_missed_trip_is_not_lost(ha, car, advance):
    """2.5 km while HA was down: under the missed-trip size, so it stays with the trip."""
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, odometer=1010, pos=AWAY)
    await advance(minutes=1)
    set_car(ha, ignition="0")
    await advance(minutes=1)
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    await advance(minutes=40)
    set_car(ha, odometer=1012.5, pos=HOME)
    await restart(ha, car)
    await wait(advance, 5)
    assert [t["distance_km"] for t in await trips(ha, car)] == [12.5]


# ----- charges seen through unavailable sensors and restarts (0.40.0) --------------------


async def test_charge_ends_where_it_was_last_seen_when_sensors_drop_out(ha, car, advance):
    """7 kW for an hour, then the car's sensors are unavailable for 4 hours and come back
    "off": the charge stopped out of sight, so those 4 hours aren't charging."""
    set_car(ha, soc=60, charging="on", power=7)
    await advance(hours=1)
    set_car(ha, soc=67)
    ha.states.async_set("binary_sensor.car_charging", "unavailable")
    ha.states.async_set("sensor.car_power", "unavailable")
    await advance(hours=4)
    set_car(ha, charging="off", power=0)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["kwh"] == pytest.approx(7, abs=0.3)
    assert c["end_ts"] - c["start_ts"] == pytest.approx(3600, abs=90)


async def test_charge_carries_on_when_sensors_come_back_on(ha, car, advance):
    """Unavailable for a while and then still charging: nothing changes."""
    set_car(ha, soc=60, charging="on", power=7)
    await advance(hours=1)
    ha.states.async_set("binary_sensor.car_charging", "unavailable")
    await advance(minutes=30)
    set_car(ha, charging="on")
    await advance(minutes=30)
    set_car(ha, soc=74, charging="off", power=0)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["kwh"] == pytest.approx(14, abs=0.3)


async def test_charge_ends_at_shutdown_when_found_stopped_after_unavailable(ha, car, advance):
    """HA was down for 4 hours, and its sensors were unavailable for a minute after it
    started again: the charge ends when HA went down, not when "off" came in."""
    set_car(ha, soc=60, charging="on", power=7)
    await advance(hours=1)
    set_car(ha, soc=67)
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    await advance(hours=4)
    ha.states.async_set("binary_sensor.car_charging", "unavailable")
    ha.states.async_set("sensor.car_power", "unavailable")
    await ha.config_entries.async_setup(car.entry_id)
    await ha.async_block_till_done()
    await advance(minutes=1)
    set_car(ha, charging="off", power=0)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["kwh"] == pytest.approx(7, abs=0.3)


async def test_restart_in_the_pause_then_charging_again_is_one_charge(ha, car, advance):
    """Charging paused, HA restarted 2 minutes later and found it charging again: the
    rest of the charge is counted, not lost."""
    set_car(ha, soc=50, charging="on", power=7)
    await advance(hours=1)
    set_car(ha, soc=57, charging="off", power=0)
    await advance(minutes=2)
    await restart(ha, car, lambda: set_car(ha, charging="on", power=7))
    await advance(hours=2)
    set_car(ha, soc=71, power=7.1)
    await advance(hours=1)
    set_car(ha, soc=78, charging="off", power=0)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["kwh"] == pytest.approx(28, abs=0.7)
    assert c["soc_end"] == 78


async def test_restart_after_the_pause_then_charging_again_is_a_new_charge(ha, car, advance):
    """Charging paused and HA was down past the gap: the first charge ends at the pause,
    and the charging found after the restart is a charge of its own."""
    set_car(ha, soc=50, charging="on", power=7)
    await advance(hours=1)
    set_car(ha, soc=57, charging="off", power=0)
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    await advance(minutes=30)
    set_car(ha, soc=57, charging="on", power=7)
    await ha.config_entries.async_setup(car.entry_id)
    await ha.async_block_till_done()
    await advance(hours=1)
    set_car(ha, soc=64, charging="off", power=0)
    await advance(minutes=11)
    first, second = sorted(await charges(ha, car), key=lambda c: c["start_ts"])
    assert first["kwh"] == pytest.approx(7, abs=0.3)
    assert first["soc_end"] == 57
    assert second["kwh"] == pytest.approx(7, abs=0.3)


async def test_charge_so_far_is_saved_when_home_assistant_shuts_down(ha, car, advance, hass_storage):
    """A real shutdown doesn't unload the car: the charge up to then is saved anyway."""
    from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE, EVENT_HOMEASSISTANT_STOP

    set_car(ha, charging="on", power=7, soc=50)
    await advance(hours=3)
    ha.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await ha.async_block_till_done()
    ha.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await ha.async_block_till_done()
    saved = hass_storage["mb_logbook.VIN1"]["data"]["charge"]
    assert saved["kwh_power"] == pytest.approx(21, abs=0.1)
    assert saved["lost_ts"]


# ----- units on charger meters and power sensors (0.41.0) --------------------------------


async def test_a_meter_in_wh_is_read_in_kwh(ha, advance):
    attrs = {"unit_of_measurement": "Wh", "device_class": "energy"}
    ha.states.async_set("sensor.meter", "100000", attrs)
    entry = await add_car(ha, {**BASE_CONF, "charger_energy_entity": "sensor.meter"})
    set_car(ha, soc=50, charging="on", power=7)
    for i in range(1, 61):
        await advance(minutes=1)
        ha.states.async_set("sensor.meter", str(100000 + i * 20), attrs)
    set_car(ha, soc=51, charging="off", power=0)
    await advance(minutes=11)
    [c] = await charges(ha, entry)
    assert c["kwh"] == pytest.approx(1.2, abs=0.1)


async def test_a_power_sensor_in_w_is_read_in_kw(ha, car, advance):
    ha.states.async_set("sensor.car_power", "7000", {"unit_of_measurement": "W"})
    set_car(ha, charging="on", soc=50)
    await advance(hours=1)
    set_car(ha, charging="off", soc=57)
    await advance(minutes=11)
    [c] = await charges(ha, car)
    assert c["kwh"] == pytest.approx(7, abs=0.1)
    assert c["max_power_kw"] == pytest.approx(7)
