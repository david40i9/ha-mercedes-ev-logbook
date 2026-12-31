"""SQLite store: places, rates with off-peak windows, labels, imports."""


import pytest
from homeassistant.util import dt as dt_util

from custom_components.mb_logbook import db as dbm
from custom_components.mb_logbook.db import LogbookDB


@pytest.fixture
def db(tmp_path):
    d = LogbookDB(str(tmp_path / "t.db"))
    d.open()
    yield d
    d.close()


@pytest.fixture
def london():
    old = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    yield
    dt_util.set_default_time_zone(old)


def ts(s: str) -> float:
    return dt_util.parse_datetime(s).timestamp()


def trip(**kw):
    row = {"car": "c1", "start_ts": 1000.0, "end_ts": 2000.0, "distance_km": 10.0,
           "soc_start": 80, "soc_end": 75, "points": [[1000, 52.0, -1.0], [2000, 52.1, -1.1]]}
    row.update(kw)
    return row


def test_open_is_idempotent_and_migrates(tmp_path):
    path = str(tmp_path / "m.db")
    a = LogbookDB(path)
    a.open()
    a.close()
    b = LogbookDB(path)
    b.open()  # second open must not try to re-add columns
    cols = {r["name"] for r in b._exec("PRAGMA table_info(charges)")}
    assert {"kwh_power", "cost_basis", "lat", "lon"} <= cols
    b.close()


def test_distance_m_is_about_right():
    # One degree of latitude is ~111 km.
    assert 110_000 < dbm.distance_m(52, -1, 53, -1) < 112_000


@pytest.mark.usefixtures("london")
def test_offpeak_share_simple_window():
    s, e = ts("2026-10-10T23:00:00+01:00"), ts("2026-10-11T07:00:00+01:00")
    assert dbm._offpeak_share(s, e, "23:00", "06:00") == pytest.approx(7 / 8)


@pytest.mark.usefixtures("london")
def test_offpeak_share_on_the_night_the_clocks_go_back():
    """25 Oct 2026: 23:00 BST to 06:00 GMT is 8 hours, all of it off-peak."""
    s, e = ts("2026-10-24T23:00:00+01:00"), ts("2026-10-25T06:00:00+00:00")
    assert e - s == 8 * 3600
    assert dbm._offpeak_share(s, e, "23:00", "06:00") == pytest.approx(1.0)


@pytest.mark.usefixtures("london")
def test_offpeak_share_on_the_night_the_clocks_go_forward():
    """29 Mar 2026: 23:00 GMT to 06:00 BST is 6 hours, all of it off-peak."""
    s, e = ts("2026-03-28T23:00:00+00:00"), ts("2026-03-29T06:00:00+01:00")
    assert dbm._offpeak_share(s, e, "23:00", "06:00") == pytest.approx(1.0)


@pytest.mark.usefixtures("london")
def test_offpeak_share_daytime_window_and_spanning_two_nights():
    s, e = ts("2026-10-10T12:00:00+01:00"), ts("2026-10-12T12:00:00+01:00")
    # Two full 00:30-05:30 windows in 48 h.
    assert dbm._offpeak_share(s, e, "00:30", "05:30") == pytest.approx(10 / 48)


def test_rate_for_blends_by_share():
    entry = {"rate": 0.30, "offpeak_rate": 0.06, "offpeak_start": "00:00", "offpeak_end": "00:00"}
    # A zero-length window (start == end) is treated as crossing midnight: the whole day.
    assert dbm.rate_for(entry, 0, 3600) == pytest.approx(0.06)
    assert dbm.rate_for({"rate": 0.30}, 0, 3600) == 0.30


def test_rate_at_picks_the_entry_in_force():
    rates = [{"valid_from": 0, "rate": 1}, {"valid_from": 100, "rate": 2}]
    assert dbm.rate_at(rates, 50)["rate"] == 1
    assert dbm.rate_at(rates, 100)["rate"] == 2
    assert dbm.rate_at(rates, -1) is None


def test_match_place_prefers_closest_and_keeps_anchors():
    places = [
        {"id": 1, "name": "Big", "lat": 52.0, "lon": -1.0, "radius_m": 2000, "anchors": []},
        {"id": 2, "name": "Shop", "lat": 52.001, "lon": -1.0, "radius_m": 50, "anchors": [[52.005, -1.0]]},
    ]
    assert dbm.match_place(places, 52.001, -1.0)["name"] == "Shop"
    assert dbm.match_place(places, 52.005, -1.0)["name"] == "Shop"  # anchor, outside the circle
    assert dbm.match_place(places, 52.01, -1.0)["name"] == "Big"
    assert dbm.match_place(places, None, None) is None


def test_trips_get_place_names_labels_and_place_defaults(db):
    db.add_trip(trip(end_lat=52.5, end_lon=-1.5))
    pid = db.save_place({"name": "Office", "lat": 52.5, "lon": -1.5, "radius_m": 100})
    db.set_place_label("Office", "Commute")
    [t] = db.trips("c1", 0, 1e12)
    assert t["end_place"] == "Office" and t["end_place_id"] == pid
    assert (t["label"], t["label_auto"]) == ("Commute", True)
    assert db.set_trip_label(t["id"], "Business")
    [t] = db.trips("c1", 0, 1e12)
    assert (t["label"], t["label_auto"]) == ("Business", False)
    assert not db.set_trip_label(9999, "x")


def test_sent_to_expenses_marks_keep_their_first_date_and_clear(db):
    db.add_trip(trip())
    [t] = db.trips("c1", 0, 1e12)
    assert t["expensed_ts"] is None
    assert db.set_trips_expensed([t["id"], 9999], 1000.0) == 1
    assert db.set_trips_expensed([t["id"]], 2000.0) == 1  # already sent: the first date stays
    assert db.trips("c1", 0, 1e12)[0]["expensed_ts"] == 1000.0
    assert db.set_trips_expensed([t["id"]], None) == 1
    assert db.trips("c1", 0, 1e12)[0]["expensed_ts"] is None
    assert db.set_trips_expensed([9999], 1000.0) == 0


def test_sent_mark_follows_a_split_and_needs_both_halves_of_a_merge(db):
    db._exec("INSERT INTO trip_expenses (car, start_ts, sent_ts) VALUES ('c1', 100, 5.0)")
    db.carry_expensed("c1", [100.2], [100.2, 900.0])  # split: both legs stay sent
    assert db._expensed("c1") == {100: 5.0, 900: 5.0}
    db._exec("UPDATE trip_expenses SET sent_ts = 9.0 WHERE start_ts = 900")
    db.carry_expensed("c1", [100.2, 900.0], [100.2])  # merge of two sent trips: earliest date
    assert db._expensed("c1") == {100: 5.0}
    db.carry_expensed("c1", [100.2, 900.0], [100.2])  # merge with an unsent trip: not sent
    assert db._expensed("c1") == {}


def test_renaming_a_place_carries_its_rates_and_default_label(db):
    pid = db.save_place({"name": "Gym", "lat": 1, "lon": 1, "radius_m": 50})
    db.save_rate({"location": "Gym", "valid_from": 0, "rate": 0.5})
    db.set_place_label("Gym", "Personal")
    db.save_place({"id": pid, "name": "Leisure centre", "lat": 1, "lon": 1, "radius_m": 50})
    assert [r["location"] for r in db.rates()] == ["Leisure centre"]
    assert db.place_labels() == {"Leisure centre": "Personal"}


def test_deleting_a_place_leaves_no_orphans(db):
    pid = db.save_place({"name": "Gone", "lat": 1, "lon": 1, "radius_m": 50})
    db.add_anchor(pid, 1, 1)
    db.delete_place(pid)
    assert db.places() == []
    assert db._exec("SELECT COUNT(*) AS n FROM place_anchors")[0]["n"] == 0


def test_charge_cost_sources(db):
    base = {"car": "c1", "end_ts": 5000.0, "soc_start": 20, "soc_end": 80, "kwh_car": 60.0, "place": "Home", "at_home": True}
    db.add_charge({**base, "start_ts": 1000.0, "kwh_meter": 50.0, "cost": 5.0, "cost_basis": "meter"})
    db.add_charge({**base, "start_ts": 2000.0, "kwh_power": 55.0})
    db.add_charge({**base, "start_ts": 3000.0, "place": "Free place", "at_home": False})
    db.save_rate({"location": "Home", "valid_from": 0, "rate": 0.25})
    db.save_rate({"location": "Free place", "valid_from": 0, "rate": 0})
    by_start = {c["start_ts"]: c for c in db.charges("c1", 0, 1e12)}
    assert (by_start[1000.0]["cost"], by_start[1000.0]["cost_source"]) == (5.0, "meter")
    assert (by_start[2000.0]["kwh_source"], by_start[2000.0]["cost"], by_start[2000.0]["cost_source"]) == ("power", 13.75, "rate")
    assert (by_start[3000.0]["kwh_source"], by_start[3000.0]["cost"], by_start[3000.0]["cost_source"]) == ("battery", 0.0, "free")


def test_adding_a_new_rate_never_changes_earlier_charges(db):
    db.add_charge({"car": "c1", "start_ts": 1000.0, "end_ts": 2000.0, "kwh_car": 10.0, "place": "Home"})
    db.save_rate({"location": "Home", "valid_from": 0, "rate": 0.2})
    db.save_rate({"location": "Home", "valid_from": 5000, "rate": 0.9})
    assert db.charges("c1", 0, 1e12)[0]["cost"] == 2.0


def test_replace_between_only_touches_that_window_of_that_car(db):
    db.add_trip(trip(start_ts=50.0))
    db.add_trip(trip(start_ts=100.0))
    db.add_trip(trip(start_ts=9000.0))
    db.add_trip(trip(car="c2", start_ts=100.0))
    db.replace_between("c1", 80, 5000, [trip(start_ts=200.0), trip(start_ts=300.0)], [])
    assert sorted(t["start_ts"] for t in db.trips("c1", 0, 1e12)) == [50.0, 200.0, 300.0, 9000.0]
    assert len(db.trips("c2", 0, 1e12)) == 1


def test_labels_survive_a_reimport(db):
    db.add_trip(trip(start_ts=100.4))
    [t] = db.trips("c1", 0, 1e12)
    db.set_trip_label(t["id"], "Business")
    db.replace_between("c1", 0, 5000, [trip(start_ts=100.4)], [])
    assert db.trips("c1", 0, 1e12)[0]["label"] == "Business"


def test_totals_and_idle_parks(db):
    db.add_trip(trip(start_ts=100.0, soc_start=80, soc_end=70, distance_km=50, park_hours=10, park_drain_hours=10, park_soc_drop=1, park_charged=False))
    db.add_trip(trip(start_ts=200.0, soc_start=70, soc_end=70, distance_km=1, park_hours=2, park_soc_drop=0, park_charged=False))
    t = db.totals("c1", 0, 1e12)
    # The short trip showed no drop in whole %, but it used some energy: its km count.
    assert (t["trips"], t["distance_km"], t["soc_used"], t["distance_km_with_soc"]) == (2, 51, 10, 51)
    assert db.idle_parks("c1", 0, 6) == [(10, 1)]


def test_idle_parks_respects_an_end_time(db):
    db.add_trip(trip(start_ts=100.0, park_hours=10, park_drain_hours=10, park_soc_drop=1, park_charged=False))
    db.add_trip(trip(start_ts=9000.0, park_hours=10, park_drain_hours=10, park_soc_drop=3, park_charged=False))
    assert db.idle_parks("c1", 0, 6, 5000) == [(10, 1)]


def test_trip_lists_count_points_without_returning_them(db):
    db.add_trip(trip(start_ts=100.0))
    db.add_trip(trip(start_ts=200.0, points=None))
    db._exec("UPDATE trips SET points = NULL WHERE start_ts = 200.0")  # rows from before routes were kept
    rows = {t["start_ts"]: t for t in db.trips("c1", 0, 1e12)}
    assert (rows[100.0]["point_count"], rows[200.0]["point_count"]) == (2, 0)
    assert "points" not in rows[100.0]
    assert rows[100.0]["park_charged"] is False and rows[100.0]["id"]


def test_merge_and_split_rows_round_trip(db):
    a = db.add_trip(trip(start_ts=100.0, park_charged=True))
    b = db.add_trip(trip(start_ts=300.0))
    db.replace_trips([a, b], [trip(start_ts=100.0, distance_km=20.0, park_charged=True)])
    [t] = db.trips("c1", 0, 1e12)
    assert (t["distance_km"], t["park_charged"]) == (20.0, True)
    assert db.raw_trip(t["id"])["points"] == trip()["points"]
    assert db.next_trip("c1", 100.0) is None


def test_charge_locations_and_place_usage(db):
    pid = db.save_place({"name": "Shop", "lat": 52.1, "lon": -1.1, "radius_m": 100})
    db.add_charge({"car": "c1", "start_ts": 1000.0, "end_ts": 2000.0, "kwh_car": 5.0, "lat": 52.1, "lon": -1.1})
    db.add_charge({"car": "c1", "start_ts": 3000.0, "end_ts": 4000.0, "kwh_meter": 5.0, "place": "Home"})
    db.add_trip(trip(end_lat=52.1, end_lon=-1.1))
    locs = {loc["location"]: loc for loc in db.charge_locations()}
    assert (locs["Shop"]["charges"], locs["Shop"]["metered"]) == (1, 0)
    assert (locs["Home"]["metered"], locs["Home"]["last_ts"]) == (1, 3000.0)
    assert db.place_usage() == {pid: 2}  # one trip end and one charge
    assert db.first_ts("c1") == 1000.0 and db.first_ts("nobody") is None


def test_saving_a_rate_with_an_id_updates_it(db):
    rid = db.save_rate({"location": "Home", "valid_from": 0, "rate": 0.2})
    db.save_rate({"id": rid, "location": "Home", "valid_from": 0, "rate": 0.25})
    assert [r["rate"] for r in db.rates()] == [0.25]
    db.delete_rate(rid)
    assert db.rates() == []


def test_unnamed_stops_group_unnamed_trip_ends(db):
    # Two trips from Office to a spot ~50 m apart, one back, and one to a named shop.
    db.save_place({"name": "Office", "lat": 52.0, "lon": -1.0, "radius_m": 100})
    db.save_place({"name": "Shop", "lat": 52.3, "lon": -1.3, "radius_m": 100})
    db.add_trip(trip(start_ts=1000, end_ts=2000, start_lat=52.0, start_lon=-1.0, end_lat=52.2, end_lon=-1.2))
    db.add_trip(trip(start_ts=3000, end_ts=4000, start_lat=52.0, start_lon=-1.0, end_lat=52.2004, end_lon=-1.2))
    db.add_trip(trip(start_ts=5000, end_ts=6000, start_lat=52.2, start_lon=-1.2, end_lat=52.0, end_lon=-1.0))
    db.add_trip(trip(start_ts=7000, end_ts=8000, start_lat=52.0, start_lon=-1.0, end_lat=52.3, end_lon=-1.3))
    db.add_trip(trip(start_ts=9000, end_ts=9500, start_lat=52.0, start_lon=-1.0, end_lat=51.0, end_lon=-2.0))
    [a, b] = db.unnamed_stops()
    assert (a["visits"], a["last_ts"], a["usually_from"]) == (3, 5000, "Office")
    assert (b["lat"], b["lon"], b["visits"]) == (51.0, -2.0, 1)
    # Only trips since the cut-off count.
    assert [g["visits"] for g in db.unnamed_stops(since_ts=4500)] == [1, 1]
    # Naming the spot clears it.
    db.save_place({"name": "Gym", "lat": 52.2, "lon": -1.2, "radius_m": 100})
    assert [g["lat"] for g in db.unnamed_stops()] == [51.0]


def test_ignored_spots_leave_the_needs_a_name_list(db):
    db.save_place({"name": "Office", "lat": 52.0, "lon": -1.0, "radius_m": 100})
    db.add_trip(trip(start_ts=1000, end_ts=2000, start_lat=52.0, start_lon=-1.0, end_lat=52.2, end_lon=-1.2))
    db.add_trip(trip(start_ts=3000, end_ts=4000, start_lat=52.2004, start_lon=-1.2, end_lat=51.0, end_lon=-2.0))
    [a, b] = db.unnamed_stops()
    sid = db.ignore_spot(a["lat"], a["lon"], 5000)
    assert db.ignore_spot(a["lat"] + 0.0001, a["lon"], 6000) == sid  # ~11 m away: same spot
    assert [g["lat"] for g in db.unnamed_stops()] == [51.0]
    [ig] = db.unnamed_stops(ignored=True)
    assert (ig["lat"], ig["visits"], ig["ignored_id"], ig["usually_from"]) == (a["lat"], 2, sid, "Office")
    db.unignore_spot(sid)
    assert len(db.unnamed_stops()) == 2 and db.unnamed_stops(ignored=True) == []
    assert db.ignored_spots() == []


def test_rename_location_moves_stops_rates_and_labels(db):
    db.add_trip(trip(start_place="Work", end_place="Home"))  # no positions: renamed by text
    db.add_charge({"car": "c1", "start_ts": 1, "end_ts": 2, "place": "Work"})
    db.save_rate({"location": "Work", "valid_from": 0, "rate": 0})
    db.set_place_label("Work", "Commute")
    db.set_place_label("Office", "Business")  # a default already under the new name wins
    db.rename_location("Work", "Office")
    [t] = db.trips("c1", 0, 1e12)
    assert (t["start_place"], t["end_place"]) == ("Office", "Home")
    assert [c["place"] for c in db.charges("c1", 0, 1e12)] == ["Office"]
    assert [r["location"] for r in db.rates()] == ["Office"]
    assert db.place_labels() == {"Office": "Business"}
    db.rename_location("Office", "Office")  # no-op


def test_located_stops_and_set_stop_places(db):
    tid = db.add_trip(trip(start_lat=52.0, start_lon=-1.0, start_place="Home", end_lat=None, end_lon=None))
    cid = db.add_charge({"car": "c1", "start_ts": 1, "end_ts": 2, "place": None, "lat": 52.1, "lon": -1.1})
    assert sorted(db.located_stops()) == [
        ("charges", cid, "place", 52.1, -1.1, None),
        ("trips", tid, "start_place", 52.0, -1.0, "Home"),
    ]
    db.set_stop_places([("trips", tid, "start_place", None), ("charges", cid, "place", "Shell")])
    assert db.trips("c1", 0, 1e12)[0]["start_place"] is None
    assert db.charges("c1", 0, 1e12)[0]["place"] == "Shell"
    import pytest

    with pytest.raises(ValueError):
        db.set_stop_places([("trips", tid, "car", "x")])


def test_a_write_whose_commit_fails_is_undone(db, tmp_path):
    """A reader holding the file stops the commit. The failed insert must not stay pending,
    or the next write would commit it and a retried trip would be saved twice."""
    import sqlite3

    db._conn.execute("PRAGMA busy_timeout = 50")
    reader = sqlite3.connect(str(tmp_path / "t.db"), isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT * FROM trips").fetchall()  # holds a read lock until the end
    with pytest.raises(sqlite3.OperationalError):
        db.add_trip(trip())
    reader.execute("COMMIT")
    reader.close()
    db.add_trip(trip(start_ts=5000.0, end_ts=6000.0))  # the retry, or any later write
    assert [t["start_ts"] for t in db.trips("c1", 0, 1e12)] == [5000.0]


def test_a_place_rate_beats_the_price_mercedes_lists(db):
    """Mercedes' price only fills a gap: a rate the user set for the place wins."""
    base = {"car": "c", "soc_start": 20, "soc_end": 80, "kwh_car": 30, "at_home": False}
    db.add_charge({**base, "start_ts": 1000, "end_ts": 3000, "place": "Gym"})
    db.add_charge({**base, "start_ts": 90000, "end_ts": 92000})
    assert db.set_mercedes_price("c", 900, 3300, 9.5, "Gym charger") == 1
    assert db.set_mercedes_price("c", 900, 3300, 9.5, "Gym charger") == 0  # nothing new
    assert db.set_mercedes_price("c", 89000, 92500, 12.0, None) == 1
    assert db.set_mercedes_price("c", 50000, 51000, 1.0, None) == 0  # no charge then
    gym, other = sorted(db.charges("c", 0, 1e12), key=lambda c: c["start_ts"])
    assert (gym["cost"], gym["cost_source"], gym["station"]) == (9.5, "mercedes", "Gym charger")
    assert (other["cost"], other["cost_source"]) == (12.0, "mercedes")
    db.save_rate({"location": "Gym", "valid_from": 0, "rate": 0.5})
    gym = next(c for c in db.charges("c", 0, 1e12) if c["start_ts"] == 1000)
    assert (gym["cost"], gym["cost_source"]) == (15.0, "rate")


def test_efficiency_counts_short_trips_with_no_whole_percent_drop(db):
    """Fifty 3 km trips at a steady 20 kWh/100 km on a 100 kWh battery, the battery shown
    in whole %: most show no drop, but their energy shows in the next. All the km count."""
    used = 0.0
    for i in range(50):
        a = int(80 - used)
        used += 0.6
        b = int(80 - used)
        db.add_trip(trip(start_ts=1000.0 + i * 100, distance_km=3, soc_start=a, soc_end=b))
    t = db.totals("c1", 0, 1e12)
    assert t["soc_used"] / t["distance_km_with_soc"] * 100 == pytest.approx(20, abs=1.5)


@pytest.mark.parametrize(("odo_end", "km"), [(1010.4, 0.4), (1010, 0.9)])
def test_reimport_keeps_a_short_trip_next_to_a_deleted_one(db, odo_end, km):
    """The deleted trip ends at 1010 km; a short trip starting there (or one the whole-km
    odometer shows as no distance) is a different drive, at a different time."""
    big = trip(start_ts=1000.0, end_ts=2000.0, odo_start_km=1000, odo_end_km=1010, distance_km=10, park_hours=None)
    small = trip(start_ts=9000.0, end_ts=9200.0, odo_start_km=1010, odo_end_km=odo_end, distance_km=km, park_hours=None)
    deleted = db.add_trip(big)
    db.add_trip(small)
    db.delete_trip(deleted)
    db.replace_between("c1", 0, 1e12, [big, small], [])
    assert [t["distance_km"] for t in db.trips("c1", 0, 1e12)] == [km]


def test_a_trip_deleted_before_times_were_kept_still_stays_deleted(db):
    big = trip(start_ts=1000.0, end_ts=2000.0, odo_start_km=1000, odo_end_km=1010, distance_km=10)
    db._exec("INSERT INTO deleted_spans (car, odo_start_km, odo_end_km) VALUES ('c1', 1000, 1010)")
    db.replace_between("c1", 0, 1e12, [big], [])
    assert db.trips("c1", 0, 1e12) == []
