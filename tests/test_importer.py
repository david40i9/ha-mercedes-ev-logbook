"""History import: replaying the recorder must give the same log as the live logger did."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.mb_logbook.importer import async_import_history
from custom_components.mb_logbook.logger import CarLogger

from .conftest import AWAY, BASE_CONF, HOME, add_car, charges, set_car, trips
from .test_logger import drive

COMPARE_TRIP = ("distance_km", "soc_start", "soc_end", "start_place", "end_place",
                "park_soc_drop", "park_charged")
COMPARE_CHARGE = ("soc_start", "soc_end", "kwh_meter", "kwh_power", "kwh_car", "at_home", "cost", "cost_basis")


async def replay(ha, entry, start):
    """Import the recorded history into a twin car and return its trips and charges."""
    await async_wait_recording_done(ha)
    live = entry.runtime_data
    twin = CarLogger(ha, "twin", live.conf, live.db)
    counts = await async_import_history(ha, twin, dt_util.utcnow(), days=1)
    t = await ha.async_add_executor_job(live.db.trips, "twin", 0, 1e12)
    c = await ha.async_add_executor_job(live.db.charges, "twin", 0, 1e12)
    return counts, t, c


def pick(rows, keys):
    out = []
    for i, r in enumerate(sorted(rows, key=lambda r: r["start_ts"])):
        row = {k: (round(r[k], 2) if isinstance(r[k], float) else r[k]) for k in keys}
        if i == 0:
            # Before the first imported trip there is no park to measure; the live
            # logger had one from when the car was added.
            row.pop("park_soc_drop", None)
        out.append(row)
    return out


async def scenario(ha, advance):
    await advance(minutes=1)
    await drive(ha, advance, km=20, soc_used=6)            # trip 1 to AWAY, 74%
    await advance(hours=8)
    set_car(ha, soc=73)
    set_car(ha, ignition="4")
    await advance(minutes=10)
    set_car(ha, pos=HOME, odometer=1040)
    await advance(minutes=10)
    set_car(ha, soc=67, ignition="0")
    await advance(minutes=1)
    set_car(ha, charging="on", power=7)                    # plugged in on arrival
    ha.states.async_set("sensor.meter", "100", {"unit_of_measurement": "kWh"})
    await advance(minutes=3)
    for i in range(1, 5):
        await advance(minutes=30)
        ha.states.async_set("sensor.meter", str(100 + 3.5 * i), {"unit_of_measurement": "kWh"})
    set_car(ha, soc=81, power=0, charging="off")
    await advance(minutes=11)
    await advance(hours=6)
    set_car(ha, soc=80)
    await drive(ha, advance, km=5, soc_used=2)             # trip 3, after a charged park


async def test_import_matches_the_live_log(ha, advance):
    ha.states.async_set("sensor.meter", "100", {"unit_of_measurement": "kWh"})
    ha.states.async_set("sensor.price", "20", {"unit_of_measurement": "p/kWh"})
    entry = await add_car(ha, {**BASE_CONF, "charger_energy_entity": "sensor.meter", "price_entity": "sensor.price"})
    start = dt_util.utcnow()
    await scenario(ha, advance)
    live_t, live_c = await trips(ha, entry), await charges(ha, entry)
    assert len(live_t) == 3 and len(live_c) == 1
    counts, rep_t, rep_c = await replay(ha, entry, start)
    assert counts == {"trips": 3, "charges": 1}
    assert pick(rep_t, COMPARE_TRIP) == pick(live_t, COMPARE_TRIP)
    assert pick(rep_c, COMPARE_CHARGE) == pick(live_c, COMPARE_CHARGE)


async def test_import_matches_the_live_log_without_a_meter(ha, car, advance):
    start = dt_util.utcnow()
    await scenario(ha, advance)
    live_t, live_c = await trips(ha, car), await charges(ha, car)
    counts, rep_t, rep_c = await replay(ha, car, start)
    assert pick(rep_t, COMPARE_TRIP) == pick(live_t, COMPARE_TRIP)
    assert pick(rep_c, COMPARE_CHARGE) == pick(live_c, COMPARE_CHARGE)
    assert rep_c[0]["kwh_power"] == pytest.approx(7 * 123 / 60, abs=0.01)  # 3 + 120 min at 7 kW


async def test_import_ends_a_trip_stuck_with_the_ignition_on(ha, car, advance):
    start = dt_util.utcnow()
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, pos=AWAY, odometer=1020)
    await advance(hours=3)  # no movement, ignition still on
    set_car(ha, pos=HOME, odometer=1040)
    await advance(minutes=20)
    set_car(ha, ignition="0")
    await advance(minutes=4)
    live = await trips(ha, car)
    counts, rep_t, _ = await replay(ha, car, start)
    assert counts["trips"] == len(live) == 2
    assert sorted(t["distance_km"] for t in rep_t) == sorted(t["distance_km"] for t in live)


async def test_reimport_never_touches_live_rows(ha, car, advance):
    await drive(ha, advance)
    [live] = await trips(ha, car)
    await async_wait_recording_done(ha)
    # Cut-off before the live trip: nothing to import, and the live trip stays.
    await async_import_history(ha, car.runtime_data, dt_util.utc_from_timestamp(live["start_ts"] - 60), days=1)
    assert [t["id"] for t in await trips(ha, car)] == [live["id"]]


async def old_row(ha, car, start_ts):
    """A row from an earlier import, with history the recorder may no longer hold."""
    row = {"car": car.runtime_data.car_id, "start_ts": start_ts, "end_ts": start_ts + 600, "distance_km": 5.0}
    await ha.async_add_executor_job(car.runtime_data.db.add_trip, row)


async def test_import_with_no_history_deletes_nothing(ha, car, advance):
    """The recorder has purged everything before the cut-off, e.g. a car added long ago."""
    await async_wait_recording_done(ha)
    cutoff = dt_util.utcnow() - timedelta(days=30)
    start_ts = (cutoff - timedelta(hours=1)).timestamp()
    await old_row(ha, car, start_ts)
    counts = await async_import_history(ha, car.runtime_data, cutoff, days=365)
    assert counts == {"trips": 0, "charges": 0}
    assert [t["start_ts"] for t in await trips(ha, car)] == [start_ts]


async def test_import_only_replaces_what_the_recorder_still_has(ha, car, advance):
    await drive(ha, advance)
    await async_wait_recording_done(ha)
    now = dt_util.utcnow()
    outside_window = (now - timedelta(days=3)).timestamp()
    before_history = (now - timedelta(hours=12)).timestamp()
    await old_row(ha, car, outside_window)
    await old_row(ha, car, before_history)
    counts = await async_import_history(ha, car.runtime_data, now, days=1)
    assert counts["trips"] == 1
    found = sorted(t["start_ts"] for t in await trips(ha, car))
    assert found[:2] == [outside_window, before_history]
    assert len(found) == 3  # the drive was replaced, not duplicated


async def test_import_service_returns_counts_per_car(ha, car, advance):
    await drive(ha, advance)
    await async_wait_recording_done(ha)
    res = await ha.services.async_call("mb_logbook", "import_history", {"days": 1}, blocking=True, return_response=True)
    # Everything was logged live after the entry was created, so the import finds nothing.
    assert res == {"Test car": {"trips": 0, "charges": 0}}
    assert len(await trips(ha, car)) == 1


async def test_first_setup_imports_history_once(ha, advance):
    from unittest.mock import patch

    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.mb_logbook.const import DOMAIN

    await drive(ha, advance, km=12)  # before the car is added
    await async_wait_recording_done(ha)
    entry = MockConfigEntry(domain=DOMAIN, data=BASE_CONF, unique_id="VIN1", title="Test car")
    entry.add_to_hass(ha)
    assert await ha.config_entries.async_setup(entry.entry_id)
    await ha.async_block_till_done()
    await ha.async_block_till_done()
    [t] = await trips(ha, entry)
    assert t["distance_km"] == 12
    assert entry.runtime_data.imported
    with patch("custom_components.mb_logbook.async_import_history") as again:
        await ha.config_entries.async_reload(entry.entry_id)
        await ha.async_block_till_done()
    again.assert_not_called()


async def test_unloaded_car_stops_listening(ha, car, advance):
    lg = car.runtime_data
    await ha.config_entries.async_unload(car.entry_id)
    await ha.async_block_till_done()
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, odometer=1020, ignition="0")
    await advance(minutes=5)
    assert await ha.async_add_executor_job(lg.db.trips, lg.car_id, 0, 1e12) == []
    assert not lg.trip_active


async def test_import_matches_live_for_a_paused_charge(ha, car, advance):
    start = dt_util.utcnow()
    set_car(ha, charging="on", power=7)
    await advance(minutes=30)
    set_car(ha, charging="off")
    await advance(minutes=5)
    set_car(ha, charging="on")
    await advance(minutes=30)
    set_car(ha, charging="off", power=0, soc=95)
    await advance(minutes=11)
    live = await charges(ha, car)
    _, _, rep = await replay(ha, car, start)
    assert pick(rep, COMPARE_CHARGE) == pick(live, COMPARE_CHARGE)


async def test_import_matches_live_in_movement_mode(ha, advance):
    conf = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    entry = await add_car(ha, conf)
    start = dt_util.utcnow()
    await advance(minutes=1)
    set_car(ha, odometer=1003)
    await advance(minutes=2)
    set_car(ha, odometer=1008, pos=AWAY, soc=77)
    await advance(minutes=4)
    await advance(hours=5)
    set_car(ha, odometer=1012)
    await advance(minutes=1)
    set_car(ha, pos=HOME)
    await advance(minutes=1)
    set_car(ha, odometer=1016, soc=74)
    await advance(minutes=4)
    live = await trips(ha, entry)
    assert len(live) == 2
    _, rep_t, _ = await replay(ha, entry, start)
    assert pick(rep_t, COMPARE_TRIP) == pick(live, COMPARE_TRIP)
    assert sorted(t["odo_start_km"] for t in rep_t) == [1000, 1008]


async def test_import_matches_live_with_a_trip_counter_reset(ha, advance):
    set_car(ha, distance=0)
    entry = await add_car(ha, {**BASE_CONF, "trip_distance_entity": "sensor.car_distance"})
    start = dt_util.utcnow()
    await advance(minutes=1)
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, distance=3.0)
    await advance(minutes=5)
    set_car(ha, distance=0)
    await advance(minutes=1)
    set_car(ha, distance=5.5, pos=AWAY, odometer=1008)
    set_car(ha, ignition="0")
    await advance(minutes=4)
    [live] = await trips(ha, entry)
    assert live["distance_km"] == 8.5
    _, rep_t, _ = await replay(ha, entry, start)
    assert pick(rep_t, COMPARE_TRIP) == pick([live], COMPARE_TRIP)


async def test_import_matches_live_for_a_price_change_mid_charge(ha, advance):
    ha.states.async_set("sensor.price", "10", {"unit_of_measurement": "p/kWh"})
    entry = await add_car(ha, {**BASE_CONF, "price_entity": "sensor.price"})
    start = dt_util.utcnow()
    await advance(minutes=1)
    set_car(ha, charging="on", power=7)
    await advance(hours=1)
    ha.states.async_set("sensor.price", "30", {"unit_of_measurement": "p/kWh"})
    await advance(hours=1)
    set_car(ha, charging="off", power=0, soc=94)
    await advance(minutes=11)
    [live] = await charges(ha, entry)
    _, _, rep = await replay(ha, entry, start)
    assert pick(rep, COMPARE_CHARGE) == pick([live], COMPARE_CHARGE)
    assert rep[0]["cost"] == pytest.approx(2.8, abs=0.01)


async def test_a_charge_still_running_at_the_cutoff_is_left_to_the_live_logger(ha, car, advance):
    start = dt_util.utcnow()
    set_car(ha, charging="on", power=7)
    await advance(hours=1)
    counts, _, rep = await replay(ha, car, start)
    assert counts["charges"] == 0 and rep == []


async def test_import_drops_a_short_ignition_blip(ha, car, advance):
    start = dt_util.utcnow()
    set_car(ha, ignition="4")
    await advance(minutes=5)
    set_car(ha, odometer=1000.1, ignition="0")
    await advance(minutes=4)
    counts, _, _ = await replay(ha, car, start)
    assert counts["trips"] == 0


async def test_import_splits_a_shared_meter_like_the_live_logger(ha, advance):
    from .conftest import base_states

    ha.states.async_set("sensor.meter", "100", {"unit_of_measurement": "kWh"})
    base_states(ha, "car2")
    a = await add_car(ha, {**BASE_CONF, "charger_energy_entity": "sensor.meter"})
    await add_car(
        ha,
        {**{k: v.replace("car", "car2") if isinstance(v, str) and "car" in v and "_entity" in k else v for k, v in BASE_CONF.items()},
         "car_name": "Second", "charger_energy_entity": "sensor.meter"},
        unique_id="VIN2", title="Second",
    )
    start = dt_util.utcnow()
    await advance(minutes=1)
    set_car(ha, charging="on", power=7.5)
    set_car(ha, "car2", charging="on", power=2.5)
    await advance(minutes=30)
    ha.states.async_set("sensor.meter", "110", {"unit_of_measurement": "kWh"})
    await advance(minutes=1)
    set_car(ha, charging="off", power=0, soc=90)
    set_car(ha, "car2", charging="off", power=0, soc=85)
    await advance(minutes=11)
    [live] = await charges(ha, a)
    assert live["kwh_meter"] == 7.5
    _, _, rep = await replay(ha, a, start)
    assert rep[0]["kwh_meter"] == 7.5


async def test_import_matches_live_when_driving_off_before_a_charge_closes(ha, car, advance):
    from .test_logger_edges import rapid_charge_then_drive

    start = dt_util.utcnow()
    await rapid_charge_then_drive(ha, advance, 75)
    set_car(ha, ignition="0")
    await advance(minutes=4)
    live = await charges(ha, car)
    _, _, rep = await replay(ha, car, start)
    assert pick(rep, COMPARE_CHARGE) == pick(live, COMPARE_CHARGE)
    assert rep[0]["soc_end"] == 80


async def test_import_matches_live_for_a_steady_charge_and_a_slow_meter(ha, advance):
    """The peak is the first power reading; meter readings just after charging stops count."""
    ha.states.async_set("sensor.meter", "100", {"unit_of_measurement": "kWh"})
    entry = await add_car(ha, {**BASE_CONF, "charger_energy_entity": "sensor.meter"})
    start = dt_util.utcnow()
    set_car(ha, power=7)
    await advance(minutes=1)
    set_car(ha, charging="on")
    await advance(hours=1)
    set_car(ha, charging="off", soc=87)
    await advance(minutes=2)
    ha.states.async_set("sensor.meter", "107", {"unit_of_measurement": "kWh"})  # reported late
    await advance(minutes=11)
    live = await charges(ha, entry)
    assert live[0]["kwh_meter"] == 7 and live[0]["max_power_kw"] == 7
    _, _, rep = await replay(ha, entry, start)
    assert pick(rep, COMPARE_CHARGE + ("max_power_kw",)) == pick(live, COMPARE_CHARGE + ("max_power_kw",))


async def test_import_matches_live_when_waiting_in_the_car_while_charging(ha, car, advance):
    from .test_logger_edges import test_waiting_in_the_car_while_charging_keeps_the_charge_end_battery as scenario

    start = dt_util.utcnow()
    await scenario(ha, car, advance)
    set_car(ha, ignition="0")
    await advance(minutes=4)
    live = await charges(ha, car)
    _, _, rep = await replay(ha, car, start)
    assert pick(rep, COMPARE_CHARGE) == pick(live, COMPARE_CHARGE)
    assert rep[0]["soc_end"] == 80


async def test_import_matches_live_when_the_odometer_drops_out_mid_drive(ha, advance):
    """Movement mode: a reading back from "unavailable" and higher is the car moving, in
    the import as live, so the trip runs on to it."""
    conf = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    entry = await add_car(ha, conf)
    start = dt_util.utcnow()
    await advance(minutes=1)
    set_car(ha, odometer=1002)
    await advance(minutes=1)
    set_car(ha, pos=AWAY)
    ha.states.async_set("sensor.car_odometer", "unavailable")
    await advance(minutes=1)
    set_car(ha, odometer=1005)
    await advance(minutes=2)
    set_car(ha, odometer=1006, soc=77)
    await advance(minutes=5)
    live = await trips(ha, entry)
    assert [t["distance_km"] for t in live] == [6]
    _, rep_t, _ = await replay(ha, entry, start)
    assert pick(rep_t, COMPARE_TRIP) == pick(live, COMPARE_TRIP)
    assert [t["end_ts"] - t["start_ts"] for t in rep_t] == [t["end_ts"] - t["start_ts"] for t in live]


async def test_import_does_not_make_an_instant_trip_from_a_long_odometer_gap(ha, advance):
    conf = {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    entry = await add_car(ha, conf)
    start = dt_util.utcnow()
    await advance(minutes=1)
    ha.states.async_set("sensor.car_odometer", "unavailable")
    await advance(hours=6)
    set_car(ha, odometer=1100)
    await advance(minutes=5)
    assert await trips(ha, entry) == []
    _, rep_t, _ = await replay(ha, entry, start)
    assert rep_t == []


async def test_import_matches_live_when_sensors_drop_out_mid_charge(ha, car, advance):
    """The charging sensor unavailable for hours, then "off": both end the charge when it
    was last seen running."""
    start = dt_util.utcnow()
    set_car(ha, soc=60, charging="on", power=7)
    await advance(hours=1)
    set_car(ha, soc=67)
    ha.states.async_set("binary_sensor.car_charging", "unavailable")
    ha.states.async_set("sensor.car_power", "unavailable")
    await advance(hours=4)
    set_car(ha, charging="off", power=0)
    await advance(minutes=11)
    live = await charges(ha, car)
    _, _, rep = await replay(ha, car, start)
    assert pick(rep, COMPARE_CHARGE) == pick(live, COMPARE_CHARGE)
    assert rep[0]["kwh"] == pytest.approx(7, abs=0.3)


async def test_import_reads_a_power_sensor_in_w(ha, car, advance):
    start = dt_util.utcnow()
    ha.states.async_set("sensor.car_power", "7000", {"unit_of_measurement": "W"})
    set_car(ha, charging="on", soc=50)
    await advance(hours=1)
    set_car(ha, charging="off", soc=57)
    await advance(minutes=11)
    _, _, rep = await replay(ha, car, start)
    assert rep[0]["kwh"] == pytest.approx(7, abs=0.1)
