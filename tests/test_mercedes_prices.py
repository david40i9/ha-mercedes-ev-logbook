"""Mercedes' prices for public charges: one charge billed as several sessions, the same
list arriving again, lists that show only some sessions, corrected prices, re-imports."""

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.mb_logbook.db import LogbookDB
from custom_components.mb_logbook.importer import async_import_history

from .conftest import charges, set_car
from .test_logger import drive


async def _away_charge(ha, advance, mins=30, soc0=40, soc1=60):
    set_car(ha, soc=soc0, charging="on", power=50)
    s = dt_util.utcnow().timestamp()
    await advance(minutes=mins)
    set_car(ha, soc=soc1, charging="off", power=0)
    e = dt_util.utcnow().timestamp()
    return s, e


async def test_reimport_keeps_mercedes_price(ha, car, advance):
    """Import history drops and re-adds charges; their Mercedes price comes back."""
    await advance(minutes=1)
    await drive(ha, advance, km=20)
    s, e = await _away_charge(ha, advance)
    await advance(minutes=15)
    await async_wait_recording_done(ha)
    db = car.runtime_data.db
    await ha.async_add_executor_job(db.set_mercedes_price, car.runtime_data.car_id, s, e, 12.5, "Ionity")
    await async_import_history(ha, car.runtime_data, dt_util.utcnow(), days=1)
    after = await charges(ha, car)
    assert (after[0]["cost"], after[0]["station"]) == (12.5, "Ionity")


async def test_two_sessions_one_charge(ha, car, advance):
    """A charge that restarted is one charge here and two sessions at Mercedes: it costs both."""
    await advance(minutes=1)
    await drive(ha, advance, km=20)
    s1, e1 = await _away_charge(ha, advance, 10, 40, 48)
    await advance(minutes=5)  # restarts inside CHARGE_GAP_MINUTES
    s2, e2 = await _away_charge(ha, advance, 25, 48, 70)
    await advance(minutes=15)
    db = car.runtime_data.db
    cid = car.runtime_data.car_id
    rows = await charges(ha, car)
    assert len(rows) == 1
    for _ in range(3):  # the same sessions, checked again and again
        for a in ((s1, e1, 5.0, "X"), (s2, e2, 13.0, "X")):
            await ha.async_add_executor_job(db.set_mercedes_price, cid, *a)
    cost = (await charges(ha, car))[0]["cost"]
    assert cost == 18.0


async def test_the_whole_list_sets_the_total_once(ha, car, advance):
    """Through the Last charging session sensor: both sessions in its list, read twice."""
    await advance(minutes=1)
    await drive(ha, advance, km=20)
    s1, e1 = await _away_charge(ha, advance, 10, 40, 48)
    await advance(minutes=5)
    s2, e2 = await _away_charge(ha, advance, 25, 48, 70)
    await advance(minutes=15)
    sessions = [(s1, e1, 5.0, "Ionity"), (s2, e2, 13.0, "Ionity")]
    db = car.runtime_data.db
    cid = car.runtime_data.car_id
    assert await ha.async_add_executor_job(db.set_mercedes_sessions, cid, sessions) == 1
    assert await ha.async_add_executor_job(db.set_mercedes_sessions, cid, sessions) == 0
    row = (await charges(ha, car))[0]
    assert (row["cost"], row["cost_source"], row["station"]) == (18.0, "mercedes", "Ionity")


def _db(tmp_path) -> LogbookDB:
    db = LogbookDB(str(tmp_path / "t.db"))
    db.open()
    base = {"car": "c", "soc_start": 20, "soc_end": 80, "kwh_car": 30, "at_home": False}
    db.add_charge({**base, "start_ts": 10_000, "end_ts": 13_000})  # restarted at 11_000
    return db


def _cost(db):
    return db.charges("c", 0, 1e12)[0]["cost"]


def test_a_partial_list_never_lowers_the_total(tmp_path):
    """After a restart (or on mbapi2020 0.46.0) only the last session shows: keep £18."""
    db = _db(tmp_path)
    first, second = (9_900, 10_900, 5.0, "X"), (11_100, 13_200, 13.0, "X")
    db.set_mercedes_sessions("c", [first, second])
    assert _cost(db) == 18.0
    assert db.set_mercedes_sessions("c", [second]) == 0
    assert db.set_mercedes_sessions("c", []) == 0
    assert _cost(db) == 18.0


def test_sessions_seen_one_at_a_time_add_up(tmp_path):
    """mbapi2020 0.46.0 shows the second session only after the first: both count."""
    db = _db(tmp_path)
    db.set_mercedes_sessions("c", [(9_900, 10_900, 5.0, "X")])
    assert _cost(db) == 5.0
    db.set_mercedes_sessions("c", [(11_100, 13_200, 13.0, "X")])
    assert _cost(db) == 18.0


def test_a_corrected_price_replaces_the_old_one(tmp_path):
    """Mercedes re-prices a session (same start and end): the new price wins, even lower."""
    db = _db(tmp_path)
    db.set_mercedes_sessions("c", [(9_900, 10_900, 5.0, "X"), (11_100, 13_200, 13.0, "X")])
    assert db.set_mercedes_sessions("c", [(11_100, 13_200, 9.0, "X")]) == 1
    assert _cost(db) == 14.0


def test_a_session_goes_to_the_charge_it_overlaps(tmp_path):
    """Two charges within the match margin: each session goes to the one it overlaps."""
    db = _db(tmp_path)
    base = {"car": "c", "soc_start": 20, "soc_end": 80, "kwh_car": 30, "at_home": False}
    db.add_charge({**base, "start_ts": 14_000, "end_ts": 16_000})  # 1000 s after the first
    db.set_mercedes_sessions("c", [(9_900, 13_200, 18.0, "A"), (13_900, 16_100, 7.0, "B")])
    later, earlier = db.charges("c", 0, 1e12)
    assert (earlier["cost"], earlier["station"]) == (18.0, "A")
    assert (later["cost"], later["station"]) == (7.0, "B")


def test_home_charges_never_take_a_mercedes_price(tmp_path):
    db = LogbookDB(str(tmp_path / "t.db"))
    db.open()
    db.add_charge({"car": "c", "start_ts": 0, "end_ts": 3000, "kwh_car": 30, "at_home": True})
    assert db.set_mercedes_sessions("c", [(0, 3000, 4.0, None)]) == 0
    assert db.charges("c", 0, 1e12)[0]["cost"] is None


def test_reimport_keeps_a_price_saved_before_sessions_were_kept(tmp_path):
    """A price saved by 0.38.0 has no kept session: a re-import still carries it over."""
    db = _db(tmp_path)
    db._exec("UPDATE charges SET mb_cost = 9.5, mb_station = 'Gym'")
    new = {"car": "c", "start_ts": 10_060, "end_ts": 12_900, "soc_start": 20, "soc_end": 80, "at_home": False}
    db.replace_between("c", 0, 1e12, [], [new])
    row = db.charges("c", 0, 1e12)[0]
    assert (row["start_ts"], row["cost"], row["station"]) == (10_060, 9.5, "Gym")


AWAY_CHARGE = {"car": "c", "soc_start": 20, "soc_end": 80, "kwh_car": 30, "at_home": False}


def _costs(db):
    return [(c["start_ts"], c["cost"]) for c in sorted(db.charges("c", 0, 1e12), key=lambda c: c["start_ts"])]


def test_a_price_moves_to_the_charge_logged_after_its_session(tmp_path):
    """The session was listed before its own charge was saved, so for a few minutes the
    nearest charge (paid another way) had it. Once its charge is saved, it moves there
    and the other charge loses it again."""
    db = LogbookDB(str(tmp_path / "t.db"))
    db.open()
    db.add_charge({**AWAY_CHARGE, "start_ts": 10_000, "end_ts": 11_200})
    session = [(11_900, 13_600, 13.0, "X")]
    db.set_mercedes_sessions("c", session)
    assert _costs(db) == [(10_000, 13.0)]
    db.add_charge({**AWAY_CHARGE, "start_ts": 11_950, "end_ts": 13_550})
    db.set_mercedes_sessions("c", session)
    assert _costs(db) == [(10_000, None), (11_950, 13.0)]


def test_a_charge_with_its_own_session_never_takes_a_neighbours(tmp_path):
    """A second session 20 minutes later belongs to a charge the logbook didn't see."""
    db = LogbookDB(str(tmp_path / "t.db"))
    db.open()
    db.add_charge({**AWAY_CHARGE, "start_ts": 10_000, "end_ts": 11_200})
    db.set_mercedes_sessions("c", [(9_950, 11_250, 10.0, "X"), (12_400, 13_600, 8.0, "X")])
    assert _costs(db) == [(10_000, 10.0)]


def test_up_from_039_a_session_price_can_still_move(tmp_path):
    """A price 0.39.0 worked out from a kept session is marked as such by the upgrade,
    so it can move to the right charge later; a 0.38.0 price with no session stays."""
    db = LogbookDB(str(tmp_path / "t.db"))
    db.open()
    db.add_charge({**AWAY_CHARGE, "start_ts": 10_000, "end_ts": 11_200})
    db.add_charge({**AWAY_CHARGE, "start_ts": 50_000, "end_ts": 51_000})
    db.set_mercedes_sessions("c", [(11_900, 13_600, 13.0, "X")])
    db._exec("UPDATE charges SET mb_cost = 7 WHERE start_ts = 50000")
    db._exec("ALTER TABLE charges DROP COLUMN mb_from_sessions")  # as 0.39.0 left it
    db.close()
    db.open()
    db.add_charge({**AWAY_CHARGE, "start_ts": 11_950, "end_ts": 13_550})
    db.set_mercedes_sessions("c", [])
    assert _costs(db) == [(10_000, None), (11_950, 13.0), (50_000, 7.0)]


async def test_a_session_listed_before_its_charge_is_saved_ends_on_that_charge(ha, car, advance):
    """Through the live logger: charge 1 paid another way, charge 2 paid through Mercedes
    and listed in the minutes between stopping and being saved."""
    await advance(minutes=1)
    await drive(ha, advance, km=20)
    await _away_charge(ha, advance, mins=20, soc0=40, soc1=50)
    await advance(minutes=12)
    s, e = await _away_charge(ha, advance, mins=30, soc0=50, soc1=70)
    lg = car.runtime_data
    await advance(minutes=3)
    await lg._async_mb_price([(s - 60, e + 60, 13.0, "X")])
    await advance(minutes=10)
    await lg._async_mb_price([(s - 60, e + 60, 13.0, "X")])
    await ha.async_block_till_done()
    got = sorted((await charges(ha, car)), key=lambda c: c["start_ts"])
    assert [c["cost"] for c in got] == [None, 13.0]


def test_reimport_joining_two_old_prices_keeps_both(tmp_path):
    """Two charges priced by 0.38.0 (no sessions kept) become one on re-import: it costs both."""
    db = LogbookDB(str(tmp_path / "t.db"))
    db.open()
    db.add_charge({**AWAY_CHARGE, "start_ts": 10_000, "end_ts": 11_000})
    db.add_charge({**AWAY_CHARGE, "start_ts": 11_500, "end_ts": 13_000})
    db._exec("UPDATE charges SET mb_cost = 5 WHERE start_ts = 10000")
    db._exec("UPDATE charges SET mb_cost = 13 WHERE start_ts = 11500")
    db.replace_between("c", 0, 1e12, [], [{**AWAY_CHARGE, "start_ts": 10_000, "end_ts": 13_000}])
    assert _costs(db) == [(10_000, 18.0)]
