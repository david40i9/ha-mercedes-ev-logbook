"""SQLite store for trips, charging sessions and named places.

One file for every car (``/config/mb_logbook.db``). All calls run in the
executor; a lock serialises them because the connection is shared.

Places: a trip or charge end that wasn't in a Home Assistant zone is stored
without a name. User-named places (a point and a radius) fill those gaps when
the rows are read, so naming or renaming a place updates the whole history.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    car TEXT NOT NULL,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    odo_start_km REAL,
    odo_end_km REAL,
    distance_km REAL NOT NULL,
    soc_start REAL,
    soc_end REAL,
    range_start_km REAL,
    range_end_km REAL,
    start_lat REAL, start_lon REAL,
    end_lat REAL, end_lon REAL,
    start_place TEXT,
    end_place TEXT,
    park_hours REAL,
    park_drain_hours REAL,
    park_soc_drop REAL,
    park_charged INTEGER,
    points TEXT
);
CREATE INDEX IF NOT EXISTS trips_car_start ON trips (car, start_ts);
CREATE TABLE IF NOT EXISTS charges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    car TEXT NOT NULL,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    soc_start REAL,
    soc_end REAL,
    kwh_car REAL,
    kwh_meter REAL,
    cost REAL,
    max_power_kw REAL,
    place TEXT,
    at_home INTEGER
);
CREATE INDEX IF NOT EXISTS charges_car_start ON charges (car, start_ts);
CREATE TABLE IF NOT EXISTS places (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    radius_m REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS place_labels (
    location TEXT PRIMARY KEY,
    label TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trip_labels (
    car TEXT NOT NULL,
    start_ts INTEGER NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY (car, start_ts)
);
-- Trips already sent to expenses: keyed like trip_labels, with the time they were marked
CREATE TABLE IF NOT EXISTS trip_expenses (
    car TEXT NOT NULL,
    start_ts INTEGER NOT NULL,
    sent_ts REAL NOT NULL,
    PRIMARY KEY (car, start_ts)
);
CREATE TABLE IF NOT EXISTS place_anchors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id INTEGER NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS place_anchors_place ON place_anchors (place_id);
CREATE TABLE IF NOT EXISTS charge_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    location TEXT NOT NULL,
    valid_from REAL NOT NULL,
    rate REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS charge_rates_loc ON charge_rates (location, valid_from);
-- Unnamed stops the user chose not to name; left out of the "needs a name" list
CREATE TABLE IF NOT EXISTS ignored_spots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    ignored_ts REAL NOT NULL
);
-- Paid public sessions Mercedes listed (mbapi2020 0.46+), one row each, keyed by
-- Mercedes' own start and end. A charge's Mercedes price is the sum of its sessions.
CREATE TABLE IF NOT EXISTS mb_sessions (
    car TEXT NOT NULL,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    cost REAL NOT NULL,
    station TEXT,
    PRIMARY KEY (car, start_ts, end_ts)
);
-- Odometer spans of deleted trips, so the missed-trip check doesn't log them again
CREATE TABLE IF NOT EXISTS deleted_spans (
    car TEXT NOT NULL,
    odo_start_km REAL NOT NULL,
    odo_end_km REAL NOT NULL
);
"""

# Columns added after 0.1.0: (table, column, type)
MIGRATIONS = (
    ("trips", "park_drain_hours", "REAL"),
    ("charges", "lat", "REAL"),
    ("charges", "lon", "REAL"),
    ("charges", "cost_basis", "TEXT"),
    ("trips", "temp_c", "REAL"),
    # Optional cheaper rate for a daily window (e.g. 00:30–05:30 on an EV tariff)
    ("charge_rates", "offpeak_rate", "REAL"),
    ("charge_rates", "offpeak_start", "TEXT"),
    ("charge_rates", "offpeak_end", "TEXT"),
    # kWh from the car's charging power over the session (home, without a meter)
    ("charges", "kwh_power", "REAL"),
    # 1 = a missed trip, filled in from an odometer jump while HA wasn't watching
    ("trips", "gap", "INTEGER"),
    # From the car's plug sensors: "AC" or "DC", and when the cable went in and out
    ("charges", "connector", "TEXT"),
    ("charges", "plugged_ts", "REAL"),
    ("charges", "unplugged_ts", "REAL"),
    # The price and station Mercedes lists for a public charge (mbapi2020 0.46+)
    ("charges", "mb_cost", "REAL"),
    ("charges", "mb_station", "TEXT"),
    # 1 = mb_cost was worked out from kept sessions (0.40.0+), so it is cleared again
    # if its sessions move to another charge; prices saved by 0.38.0 stay as they are
    ("charges", "mb_from_sessions", "INTEGER"),
    # When a deleted trip was driven (0.41.0+), so a re-import only drops that trip
    ("deleted_spans", "start_ts", "REAL"),
    ("deleted_spans", "end_ts", "REAL"),
)

TRIP_COLS = (
    "car", "start_ts", "end_ts", "odo_start_km", "odo_end_km", "distance_km",
    "soc_start", "soc_end", "range_start_km", "range_end_km",
    "start_lat", "start_lon", "end_lat", "end_lon", "start_place", "end_place",
    "park_hours", "park_drain_hours", "park_soc_drop", "park_charged", "points", "temp_c", "gap",
)
CHARGE_COLS = (
    "car", "start_ts", "end_ts", "soc_start", "soc_end", "kwh_car", "kwh_meter", "kwh_power",
    "cost", "max_power_kw", "place", "at_home", "lat", "lon", "cost_basis",
    "connector", "plugged_ts", "unplugged_ts",
)
# Trip lists only need how many route points a trip has, not the points themselves.
_TRIP_LIST_COLS = ", ".join(
    ["id", *(c for c in TRIP_COLS if c != "points"), "COALESCE(json_array_length(points), 0) AS point_count"]
)


def _trip_row(trip: dict[str, Any]) -> tuple:
    row = dict(trip)
    row["points"] = json.dumps(row.get("points") or [])
    row["park_charged"] = 1 if row.get("park_charged") else 0
    row["gap"] = 1 if row.get("gap") else None
    return tuple(row.get(c) for c in TRIP_COLS)


def _charge_row(charge: dict[str, Any]) -> tuple:
    row = dict(charge)
    row["at_home"] = 1 if row.get("at_home") else 0
    return tuple(row.get(c) for c in CHARGE_COLS)


def _insert_sql(table: str, cols: tuple) -> str:
    return f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def rate_at(rates: list[dict[str, Any]], ts: float) -> dict[str, Any] | None:
    """The rate entry in force at ``ts`` (rates sorted by valid_from), or None."""
    current = None
    for r in rates:
        if r["valid_from"] <= ts:
            current = r
        else:
            break
    return current


def _offpeak_share(start_ts: float, end_ts: float, start: str, end: str) -> float:
    """Share of [start_ts, end_ts] inside the daily local-time window start–end
    ("HH:MM"; a window may cross midnight, e.g. 23:30–05:30)."""
    if end_ts <= start_ts:
        end_ts = start_ts + 1
    sh, sm = (int(x) for x in start.split(":"))
    eh, em = (int(x) for x in end.split(":"))
    first = dt_util.as_local(dt_util.utc_from_timestamp(start_ts)).date() - timedelta(days=1)
    last = dt_util.as_local(dt_util.utc_from_timestamp(end_ts)).date()
    inside = 0.0
    day = first
    tz = dt_util.get_default_time_zone()
    crosses_midnight = (eh, em) <= (sh, sm)
    while day <= last:
        w0 = datetime.combine(day, time(sh, sm), tz).timestamp()
        # Build the end from the next day's date, not w0 + 24 h: the night the
        # clocks change is 23 or 25 hours long.
        end_day = day + timedelta(days=1) if crosses_midnight else day
        w1 = datetime.combine(end_day, time(eh, em), tz).timestamp()
        inside += max(0.0, min(end_ts, w1) - max(start_ts, w0))
        day += timedelta(days=1)
    return min(1.0, inside / (end_ts - start_ts))


def charge_energy(c: dict[str, Any]) -> tuple[float | None, str | None]:
    """A session's kWh and where it came from, best first: a home charger meter, the
    car's charging power over the session, then the battery % gained x capacity."""
    for key, source in (("kwh_meter", "meter"), ("kwh_power", "power"), ("kwh_car", "battery")):
        if c.get(key):
            return c[key], source
    return None, None


def rate_for(entry: dict[str, Any], start_ts: float, end_ts: float | None) -> float:
    """The price per kWh for a session: the entry's rate, blended with its off-peak
    rate by how much of the session fell in the off-peak window."""
    rate = entry["rate"]
    off = entry.get("offpeak_rate")
    if off is None or not entry.get("offpeak_start") or not entry.get("offpeak_end"):
        return rate
    share = _offpeak_share(start_ts, end_ts or start_ts, entry["offpeak_start"], entry["offpeak_end"])
    return rate * (1 - share) + off * share


# A stop this close to a point a place was named from gets that name, even if
# it's outside the place's circle (the car's GPS can be tens of metres off).
ANCHOR_RADIUS_M = 75.0
# How far apart Mercedes' times for a public session and the logged charge may be.
# Mercedes counts from payment to unplugging; the logbook from charging on to off.
MERCEDES_MATCH_S = 30 * 60


def match_place(places: list[dict[str, Any]], lat: float | None, lon: float | None):
    """The named place for a point, or None.

    A point matches a place if it is inside the place's circle, or within
    ANCHOR_RADIUS_M of a stop the place was named from (its anchors), so moving
    or shrinking the circle never loses the stops it was created for. The
    closest match wins.
    """
    if lat is None or lon is None:
        return None
    best = None
    best_d = None
    for p in places:
        d = distance_m(lat, lon, p["lat"], p["lon"])
        hit = d <= p["radius_m"]
        for a in p.get("anchors") or ():
            da = distance_m(lat, lon, a[0], a[1])
            if da <= ANCHOR_RADIUS_M:
                hit = True
                d = min(d, da)
        if hit and (best_d is None or d < best_d):
            best, best_d = p, d
    return best



def _thin(points: list, most: int | None) -> list:
    """At most ``most`` evenly spaced points, keeping the first and the last."""
    if not most or len(points) <= most:
        return points
    last = len(points) - 1
    return [points[round(i * last / (most - 1))] for i in range(most)]


# The odometer may report whole miles, so a replayed trip can differ a little at each end.
DELETED_SPAN_TOLERANCE_KM = 0.5


def _was_deleted(trip: dict[str, Any], spans: list[sqlite3.Row | dict[str, Any]]) -> bool:
    """Whether a replayed trip is one the user deleted: within its odometer span and,
    where the deleted trip's times are known (deleted with 0.41.0 or newer), driven at
    the same time. The odometer alone can't tell a short trip just after the deleted
    one from part of it."""
    a, b = trip.get("odo_start_km"), trip.get("odo_end_km")
    if a is None or b is None:
        return False
    tol = DELETED_SPAN_TOLERANCE_KM
    for span in spans:
        if not (span["odo_start_km"] - tol <= a and b <= span["odo_end_km"] + tol):
            continue
        if span["start_ts"] is None or span["end_ts"] is None:
            return True  # deleted before times were kept: the odometer has to do
        start, end = trip.get("start_ts"), trip.get("end_ts")
        if start is not None and end is not None and start < span["end_ts"] and end > span["start_ts"]:
            return True
    return False


class LogbookDB:
    """Thin synchronous wrapper; call through hass.async_add_executor_job."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    def open(self) -> None:
        with self._lock:
            self._conn = sqlite3.connect(self._path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.executescript(SCHEMA)
            for table, col, kind in MIGRATIONS:
                cols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
                if col not in cols:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
                    if col == "mb_from_sessions":
                        # Up from 0.39.0: a price with a kept session near it came from
                        # the sessions; one without is a 0.38.0 price and stays put.
                        self._conn.execute(
                            "UPDATE charges SET mb_from_sessions = 1 WHERE mb_cost IS NOT NULL AND EXISTS "
                            "(SELECT 1 FROM mb_sessions s WHERE s.car = charges.car "
                            "AND s.start_ts <= charges.end_ts + ? AND s.end_ts >= charges.start_ts - ?)",
                            (MERCEDES_MATCH_S, MERCEDES_MATCH_S),
                        )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    # Writes go through `with self._conn:`, which commits, or undoes the write if the
    # commit fails (a locked database). A half-done write left pending would be
    # committed by the next one, and a retried trip would then be saved twice.

    def _exec(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            assert self._conn is not None
            with self._conn:
                return self._conn.execute(sql, args).fetchall()

    def _insert(self, table: str, cols: tuple, values: tuple) -> int:
        with self._lock:
            assert self._conn is not None
            with self._conn:
                cur = self._conn.execute(_insert_sql(table, cols), values)
            return int(cur.lastrowid)

    # ----- places ------------------------------------------------------------------------

    def places(self) -> list[dict[str, Any]]:
        places = [dict(r) for r in self._exec("SELECT * FROM places ORDER BY name COLLATE NOCASE")]
        anchors: dict[int, list[list[float]]] = {}
        for r in self._exec("SELECT place_id, lat, lon FROM place_anchors"):
            anchors.setdefault(r["place_id"], []).append([r["lat"], r["lon"]])
        for p in places:
            p["anchors"] = anchors.get(p["id"], [])
        return places

    def add_anchor(self, place_id: int, lat: float, lon: float) -> None:
        """Link a stop to a place (skipped if an anchor is already within a few metres)."""
        for r in self._exec("SELECT lat, lon FROM place_anchors WHERE place_id = ?", (place_id,)):
            if distance_m(lat, lon, r["lat"], r["lon"]) < 5:
                return
        self._exec(
            "INSERT INTO place_anchors (place_id, lat, lon) VALUES (?, ?, ?)", (place_id, lat, lon)
        )

    def save_place(self, place: dict[str, Any], keep_named: bool = False) -> int:
        """keep_named: on a rename, leave the old name's rates and default label where
        they are (the old name is also an HA zone's, so they are the zone's)."""
        if place.get("id"):
            # One transaction: a rename either moves the rates with it or doesn't happen.
            with self._lock:
                assert self._conn is not None
                with self._conn as c:
                    old = c.execute("SELECT name FROM places WHERE id = ?", (place["id"],)).fetchall()
                    c.execute(
                        "UPDATE places SET name = ?, lat = ?, lon = ?, radius_m = ? WHERE id = ?",
                        (place["name"], place["lat"], place["lon"], place["radius_m"], place["id"]),
                    )
                    if old and old[0]["name"] != place["name"] and not keep_named:
                        # Rates follow the place when it is renamed.
                        c.execute(
                            "UPDATE charge_rates SET location = ? WHERE location = ?",
                            (place["name"], old[0]["name"]),
                        )
                        c.execute(
                            "UPDATE OR REPLACE place_labels SET location = ? WHERE location = ?",
                            (place["name"], old[0]["name"]),
                        )
            return int(place["id"])
        cols = ("name", "lat", "lon", "radius_m")
        return self._insert("places", cols, tuple(place.get(c) for c in cols))

    # ----- HA zones ------------------------------------------------------------------------
    # Trips and charges keep the HA zone they were in as text. These keep that
    # text in step when zones change (see zones.py).

    def located_stops(self) -> list[tuple[str, int, str, float, float, str | None]]:
        """(table, id, column, lat, lon, stored place) for every stop with a position."""
        out: list[tuple[str, int, str, float, float, str | None]] = []
        for end in ("start", "end"):
            for r in self._exec(
                f"SELECT id, {end}_lat AS lat, {end}_lon AS lon, {end}_place AS place FROM trips "
                f"WHERE {end}_lat IS NOT NULL AND {end}_lon IS NOT NULL"
            ):
                out.append(("trips", r["id"], f"{end}_place", r["lat"], r["lon"], r["place"]))
        for r in self._exec("SELECT id, lat, lon, place FROM charges WHERE lat IS NOT NULL AND lon IS NOT NULL"):
            out.append(("charges", r["id"], "place", r["lat"], r["lon"], r["place"]))
        return out

    def set_stop_places(self, changes: list[tuple[str, int, str, str | None]]) -> None:
        allowed = {("trips", "start_place"), ("trips", "end_place"), ("charges", "place")}
        with self._lock:
            assert self._conn is not None
            with self._conn:
                for table, row_id, col, name in changes:
                    if (table, col) not in allowed:
                        raise ValueError(f"not a place column: {table}.{col}")
                    self._conn.execute(f"UPDATE {table} SET {col} = ? WHERE id = ?", (name, row_id))

    def rename_location(self, old: str, new: str) -> None:
        """A zone was renamed: its stops (even those with no position), rates and
        default label follow. A named place by the new name keeps its own default."""
        if not old or not new or old == new:
            return
        with self._lock:
            assert self._conn is not None
            with self._conn as c:
                c.execute("UPDATE trips SET start_place = ? WHERE start_place = ?", (new, old))
                c.execute("UPDATE trips SET end_place = ? WHERE end_place = ?", (new, old))
                c.execute("UPDATE charges SET place = ? WHERE place = ?", (new, old))
                c.execute("UPDATE charge_rates SET location = ? WHERE location = ?", (new, old))
                c.execute("UPDATE OR IGNORE place_labels SET location = ? WHERE location = ?", (new, old))
                c.execute("DELETE FROM place_labels WHERE location = ?", (old,))

    # ----- charging rates ----------------------------------------------------------------
    # A location (an HA zone name or a named place) can have a history of rates:
    # each entry applies from ``valid_from`` until the next one. A charge with no
    # metered cost is costed at the rate in force when it started, so adding a
    # new rate never changes earlier charges.

    def rates(self) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self._exec(
                "SELECT * FROM charge_rates ORDER BY location COLLATE NOCASE, valid_from"
            )
        ]

    def _rates_by_location(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for r in self.rates():
            out.setdefault(r["location"], []).append(r)
        return out

    def save_rate(self, rate: dict[str, Any]) -> int:
        cols = ("location", "valid_from", "rate", "offpeak_rate", "offpeak_start", "offpeak_end")
        if rate.get("id"):
            self._exec(
                f"UPDATE charge_rates SET {', '.join(c + ' = ?' for c in cols)} WHERE id = ?",
                (*(rate.get(c) for c in cols), rate["id"]),
            )
            return int(rate["id"])
        return self._insert("charge_rates", cols, tuple(rate.get(c) for c in cols))

    def delete_rate(self, rate_id: int) -> None:
        self._exec("DELETE FROM charge_rates WHERE id = ?", (rate_id,))

    def charge_locations(self) -> list[dict[str, Any]]:
        """Every place a charge has happened (named), with counts and metered share."""
        places = self.places()
        out: dict[str, dict[str, Any]] = {}
        for r in self._exec("SELECT place, lat, lon, kwh_meter, start_ts FROM charges"):
            name = r["place"]
            if name is None and (p := match_place(places, r["lat"], r["lon"])):
                name = p["name"]
            if name is None:
                continue
            loc = out.setdefault(name, {"location": name, "charges": 0, "metered": 0, "last_ts": 0})
            loc["charges"] += 1
            loc["metered"] += 1 if r["kwh_meter"] else 0
            loc["last_ts"] = max(loc["last_ts"], r["start_ts"])
        return sorted(out.values(), key=lambda x: -x["charges"])

    def delete_place(self, place_id: int) -> None:
        """Delete a place. Its rates and default trip type are kept by name: naming a
        place the same again brings back the cost of the charges there."""
        with self._lock:
            assert self._conn is not None
            with self._conn as c:
                c.execute("DELETE FROM place_anchors WHERE place_id = ?", (place_id,))
                c.execute("DELETE FROM places WHERE id = ?", (place_id,))

    def place_usage(self) -> dict[int, int]:
        """How many trip ends and charges each place currently names."""
        places = self.places()
        counts = {p["id"]: 0 for p in places}
        rows = self._exec(
            "SELECT start_place, start_lat, start_lon, end_place, end_lat, end_lon FROM trips "
            "WHERE start_place IS NULL OR end_place IS NULL"
        )
        for r in rows:
            for name, lat, lon in (
                (r["start_place"], r["start_lat"], r["start_lon"]),
                (r["end_place"], r["end_lat"], r["end_lon"]),
            ):
                if name is None and (p := match_place(places, lat, lon)):
                    counts[p["id"]] += 1
        for r in self._exec("SELECT lat, lon FROM charges WHERE place IS NULL"):
            if p := match_place(places, r["lat"], r["lon"]):
                counts[p["id"]] += 1
        return counts

    def _name_trip(self, d: dict[str, Any], places: list[dict[str, Any]]) -> dict[str, Any]:
        for end in ("start", "end"):
            d[f"{end}_place_id"] = None
            if d.get(f"{end}_place") is None and (
                p := match_place(places, d.get(f"{end}_lat"), d.get(f"{end}_lon"))
            ):
                d[f"{end}_place"] = p["name"]
                d[f"{end}_place_id"] = p["id"]
        return d

    # ----- trips -------------------------------------------------------------------------

    def add_trip(self, trip: dict[str, Any]) -> int:
        return self._insert("trips", TRIP_COLS, _trip_row(trip))

    def add_missed_trip(self, trip: dict[str, Any], next_id: int) -> int:
        """Add a missed trip before trip ``next_id``, in one step. The park before that
        trip really began when the missed driving ended, at a time not known, so its
        park figures are cleared (else the drive counts as battery drain while parked)."""
        with self._lock:
            assert self._conn is not None
            with self._conn as c:
                cur = c.execute(_insert_sql("trips", TRIP_COLS), _trip_row(trip))
                c.execute(
                    "UPDATE trips SET park_hours = NULL, park_drain_hours = NULL, park_soc_drop = NULL, "
                    "park_charged = 0 WHERE id = ?",
                    (next_id,),
                )
                return cur.lastrowid

    def trips(
        self, car: str, start_ts: float, end_ts: float, limit: int = 2000
    ) -> list[dict[str, Any]]:
        rows = self._exec(
            f"SELECT {_TRIP_LIST_COLS} FROM trips WHERE car = ? AND start_ts >= ? AND start_ts < ? "
            "ORDER BY start_ts DESC LIMIT ?",
            (car, start_ts, end_ts, limit),
        )
        places = self.places()
        labels = self._labels(car)
        sent = self._expensed(car)
        defaults = self.place_labels()
        out = []
        for r in rows:
            d = dict(r)
            d["park_charged"] = bool(d["park_charged"])
            d["gap"] = bool(d.get("gap"))
            d = self._name_trip(d, places)
            d["label"] = labels.get(round(d["start_ts"]))
            d["label_auto"] = False
            if d["label"] is None:
                # No label of its own: the destination's default, else the start's.
                auto = defaults.get(d.get("end_place") or "") or defaults.get(d.get("start_place") or "")
                if auto:
                    d["label"] = auto
                    d["label_auto"] = True
            d["expensed_ts"] = sent.get(round(d["start_ts"]))
            out.append(d)
        return out

    # ----- default labels per place ------------------------------------------------------

    def place_labels(self) -> dict[str, str]:
        return {r["location"]: r["label"] for r in self._exec("SELECT location, label FROM place_labels")}

    def set_place_label(self, location: str, label: str | None) -> None:
        if label:
            self._exec(
                "INSERT INTO place_labels (location, label) VALUES (?, ?) "
                "ON CONFLICT (location) DO UPDATE SET label = excluded.label",
                (location, label),
            )
        else:
            self._exec("DELETE FROM place_labels WHERE location = ?", (location,))

    def visited_locations(self) -> list[dict[str, Any]]:
        """Named places trips start or end at, with visit counts (all cars)."""
        places = self.places()
        counts: dict[str, int] = {}
        rows = self._exec(
            "SELECT start_place, start_lat, start_lon, end_place, end_lat, end_lon FROM trips"
        )
        for r in rows:
            d = self._name_trip(dict(r), places)
            for name in {d.get("start_place"), d.get("end_place")}:
                if name:
                    counts[name] = counts.get(name, 0) + 1
        return [{"location": k, "visits": v} for k, v in sorted(counts.items(), key=lambda kv: -kv[1])]

    def ignored_spots(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._exec("SELECT * FROM ignored_spots ORDER BY ignored_ts DESC")]

    def ignore_spot(self, lat: float, lon: float, ts: float) -> int:
        """Stop asking for a name for stops near lat/lon (reuses a spot already close by)."""
        for s in self.ignored_spots():
            if distance_m(lat, lon, s["lat"], s["lon"]) < 25:
                return int(s["id"])
        return self._insert("ignored_spots", ("lat", "lon", "ignored_ts"), (lat, lon, ts))

    def unignore_spot(self, spot_id: int) -> None:
        self._exec("DELETE FROM ignored_spots WHERE id = ?", (spot_id,))

    def unnamed_stops(
        self, since_ts: float = 0, group_m: float = 150, ignored: bool = False
    ) -> list[dict[str, Any]]:
        """Trip ends (and starts) with no place name since since_ts, all cars, grouped
        within group_m of the group's first stop; most visited first. Groups within
        group_m of an ignored spot are left out, or with ignored=True are the only
        ones returned (each with the spot's ignored_id)."""
        places = self.places()
        spots = self.ignored_spots()
        groups: list[dict[str, Any]] = []
        rows = self._exec(
            "SELECT start_ts, end_ts, start_place, start_lat, start_lon, end_place, end_lat, end_lon "
            "FROM trips WHERE start_ts >= ? ORDER BY start_ts DESC",
            (since_ts,),
        )
        for r in rows:
            d = self._name_trip(dict(r), places)
            for end, ts, came_from in (("end", d["end_ts"], d["start_place"]), ("start", d["start_ts"], None)):
                lat, lon = d[f"{end}_lat"], d[f"{end}_lon"]
                if d[f"{end}_place"] or lat is None or lon is None:
                    continue
                g = next((g for g in groups if distance_m(g["lat"], g["lon"], lat, lon) < group_m), None)
                if g is None:
                    g = {"lat": lat, "lon": lon, "visits": 0, "last_ts": ts, "from": {}}
                    groups.append(g)
                g["visits"] += 1
                g["last_ts"] = max(g["last_ts"], ts)
                if came_from:
                    g["from"][came_from] = g["from"].get(came_from, 0) + 1
        kept = []
        for g in groups:
            spot = next((s for s in spots if distance_m(g["lat"], g["lon"], s["lat"], s["lon"]) < group_m), None)
            if (spot is not None) == ignored:
                if spot is not None:
                    g["ignored_id"] = spot["id"]
                kept.append(g)
        kept.sort(key=lambda g: (-g["visits"], -g["last_ts"]))
        for g in kept:
            frm = g.pop("from")
            g["usually_from"] = max(frm, key=frm.get) if frm else None
        return kept

    # ----- trip labels -------------------------------------------------------------------
    # Kept apart from the trips table, keyed by car + start time (whole seconds),
    # so re-importing history (which rebuilds trip rows) never loses them.

    def _labels(self, car: str) -> dict[int, str]:
        return {
            r["start_ts"]: r["label"]
            for r in self._exec("SELECT start_ts, label FROM trip_labels WHERE car = ?", (car,))
        }

    def set_trip_label(self, trip_id: int, label: str | None) -> bool:
        rows = self._exec("SELECT car, start_ts FROM trips WHERE id = ?", (trip_id,))
        if not rows:
            return False
        car, ts = rows[0]["car"], round(rows[0]["start_ts"])
        if label:
            self._exec(
                "INSERT INTO trip_labels (car, start_ts, label) VALUES (?, ?, ?) "
                "ON CONFLICT (car, start_ts) DO UPDATE SET label = excluded.label",
                (car, ts, label),
            )
        else:
            self._exec("DELETE FROM trip_labels WHERE car = ? AND start_ts = ?", (car, ts))
        return True

    # ----- sent to expenses ---------------------------------------------------------------
    # A date per trip, kept apart from the trips table for the same reason as labels.

    def _expensed(self, car: str) -> dict[int, float]:
        return {
            r["start_ts"]: r["sent_ts"]
            for r in self._exec("SELECT start_ts, sent_ts FROM trip_expenses WHERE car = ?", (car,))
        }

    def set_trips_expensed(self, trip_ids: list[int], sent_ts: float | None) -> int:
        """Mark trips as sent to expenses at ``sent_ts``, or clear the mark with None.

        A trip already marked keeps its first date. Returns how many trips were found."""
        found = 0
        with self._lock:
            assert self._conn is not None
            with self._conn:
                for trip_id in trip_ids:
                    row = self._conn.execute(
                        "SELECT car, start_ts FROM trips WHERE id = ?", (trip_id,)
                    ).fetchone()
                    if row is None:
                        continue
                    found += 1
                    key = (row["car"], round(row["start_ts"]))
                    if sent_ts is None:
                        self._conn.execute(
                            "DELETE FROM trip_expenses WHERE car = ? AND start_ts = ?", key
                        )
                    else:
                        self._conn.execute(
                            "INSERT OR IGNORE INTO trip_expenses (car, start_ts, sent_ts) VALUES (?, ?, ?)",
                            (*key, sent_ts),
                        )
        return found

    def carry_expensed(self, car: str, old: list[float], new: list[float]) -> None:
        """After a split or merge: the new trips are sent only if every old one was."""
        marks = self._expensed(car)
        was = [marks.get(round(ts)) for ts in old]
        keep = min(was) if was and all(m is not None for m in was) else None
        with self._lock:
            assert self._conn is not None
            with self._conn:
                self._conn.executemany(
                    "DELETE FROM trip_expenses WHERE car = ? AND start_ts = ?",
                    [(car, round(ts)) for ts in old],
                )
                if keep is not None:
                    self._conn.executemany(
                        "INSERT OR REPLACE INTO trip_expenses (car, start_ts, sent_ts) VALUES (?, ?, ?)",
                        [(car, round(ts), keep) for ts in new],
                    )

    def label_names(self) -> list[str]:
        return [r["label"] for r in self._exec("SELECT DISTINCT label FROM trip_labels ORDER BY label")]

    def trip_points(self, trip_id: int) -> tuple[str, list] | None:
        rows = self._exec("SELECT car, points FROM trips WHERE id = ?", (trip_id,))
        if not rows:
            return None
        return rows[0]["car"], json.loads(rows[0]["points"] or "[]")

    def routes(
        self, car: str, start_ts: float, end_ts: float, limit: int = 300, max_points: int | None = None
    ) -> list[dict[str, Any]]:
        """Route points of every trip in a period (for an all-trips map), newest first.

        With ``max_points``, a longer route keeps evenly spaced points, always with its
        first and last.
        """
        rows = self._exec(
            "SELECT id, start_ts, points FROM trips WHERE car = ? AND start_ts >= ? AND start_ts < ? "
            "ORDER BY start_ts DESC LIMIT ?",
            (car, start_ts, end_ts, limit),
        )
        return [
            {"id": r["id"], "start_ts": r["start_ts"], "points": _thin(json.loads(r["points"] or "[]"), max_points)}
            for r in rows
        ]

    def raw_trip(self, trip_id: int) -> dict[str, Any] | None:
        """A trip row as stored (points decoded, no place names applied)."""
        rows = self._exec("SELECT * FROM trips WHERE id = ?", (trip_id,))
        if not rows:
            return None
        d = dict(rows[0])
        d["points"] = json.loads(d["points"] or "[]")
        return d

    def next_trip(self, car: str, after_ts: float) -> dict[str, Any] | None:
        rows = self._exec(
            "SELECT id FROM trips WHERE car = ? AND start_ts > ? ORDER BY start_ts LIMIT 1",
            (car, after_ts),
        )
        return self.raw_trip(rows[0]["id"]) if rows else None

    def replace_trips(self, trip_ids: list[int], legs: list[dict[str, Any]]) -> None:
        """Swap trips for new ones (split or merge), in one transaction."""
        rows = [_trip_row(t) for t in legs]
        with self._lock:
            assert self._conn is not None
            with self._conn:
                self._conn.executemany("DELETE FROM trips WHERE id = ?", [(i,) for i in trip_ids])
                self._conn.executemany(_insert_sql("trips", TRIP_COLS), rows)

    def set_trip_temps(self, temps: list[tuple[int, float]]) -> None:
        """Fill in outside temperatures found later (from recorder history)."""
        with self._lock:
            assert self._conn is not None
            with self._conn:
                self._conn.executemany("UPDATE trips SET temp_c = ? WHERE id = ?", [(t, i) for i, t in temps])

    def delete_trip(self, trip_id: int) -> None:
        """Delete a trip, keeping its odometer span so it isn't logged again as missed."""
        with self._lock:
            assert self._conn is not None
            with self._conn as c:  # one transaction: never marked deleted but still there
                c.execute(
                    "INSERT INTO deleted_spans (car, odo_start_km, odo_end_km, start_ts, end_ts) "
                    "SELECT car, odo_start_km, odo_end_km, start_ts, end_ts "
                    "FROM trips WHERE id = ? AND odo_start_km IS NOT NULL AND odo_end_km IS NOT NULL",
                    (trip_id,),
                )
                c.execute("DELETE FROM trips WHERE id = ?", (trip_id,))

    def deleted_spans(self, car: str) -> list[tuple[float, float]]:
        rows = self._exec("SELECT odo_start_km, odo_end_km FROM deleted_spans WHERE car = ?", (car,))
        return [(r["odo_start_km"], r["odo_end_km"]) for r in rows]

    def raw_trips(self, car: str, since_ts: float, limit: int | None = None) -> list[dict[str, Any]]:
        """Trips as stored, without route points: oldest first, or the newest ``limit``."""
        cols = ", ".join(["id", *(c for c in TRIP_COLS if c != "points")])
        if limit is None:
            rows = self._exec(
                f"SELECT {cols} FROM trips WHERE car = ? AND start_ts >= ? ORDER BY start_ts", (car, since_ts)
            )
            return [dict(r) for r in rows]
        rows = self._exec(
            f"SELECT {cols} FROM trips WHERE car = ? AND start_ts >= ? ORDER BY start_ts DESC LIMIT ?",
            (car, since_ts, limit),
        )
        return [dict(r) for r in reversed(rows)]

    def last_trip(self, car: str) -> dict[str, Any] | None:
        rows = self._exec(
            "SELECT * FROM trips WHERE car = ? ORDER BY start_ts DESC LIMIT 1", (car,)
        )
        if not rows:
            return None
        d = dict(rows[0])
        d.pop("points", None)
        return self._name_trip(d, self.places())

    # ----- charges -----------------------------------------------------------------------

    def add_charge(self, charge: dict[str, Any]) -> int:
        return self._insert("charges", CHARGE_COLS, _charge_row(charge))

    def set_unplugged(self, car: str, since: float, ts: float) -> int:
        """The cable came out at ts: stamp the charges made since it went in."""
        with self._lock:
            assert self._conn is not None
            with self._conn:
                cur = self._conn.execute(
                    "UPDATE charges SET unplugged_ts = ? WHERE car = ? AND unplugged_ts IS NULL "
                    "AND (connector IS NOT NULL OR plugged_ts IS NOT NULL) AND end_ts >= ? AND start_ts <= ?",
                    (ts, car, since, ts),
                )
            return cur.rowcount

    def set_mercedes_price(
        self, car: str, start_ts: float, end_ts: float, cost: float, station: str | None
    ) -> int:
        """One session's price; see set_mercedes_sessions."""
        return self.set_mercedes_sessions(car, [(start_ts, end_ts, cost, station)])

    def set_mercedes_sessions(self, car: str, sessions: list[tuple[float, float, float, str | None]]) -> int:
        """Keep the paid public sessions Mercedes lists, then give each away-from-home
        charge the total of the sessions that belong to it. A charge that restarted
        within a few minutes is one charge in the logbook but two sessions at Mercedes.

        Sessions are kept by Mercedes' start and end, so the same list arriving again
        changes nothing, a price Mercedes corrects replaces the old one, and a list that
        shows only some sessions (mbapi2020 0.46.0, or just after a restart) can't drop
        the ones seen before. Returns how many charges took a new price or station."""
        with self._lock:
            assert self._conn is not None
            with self._conn as c:
                c.executemany(
                    "INSERT INTO mb_sessions (car, start_ts, end_ts, cost, station) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT (car, start_ts, end_ts) DO UPDATE SET cost = excluded.cost, station = excluded.station",
                    [(car, s, e, cost, station) for s, e, cost, station in sessions],
                )
                return self._price_from_sessions(c, car)

    @staticmethod
    def _price_from_sessions(c: sqlite3.Connection, car: str) -> int:
        """Work out every away charge's Mercedes price again from the kept sessions.
        Each session goes to one charge: the one it overlaps most. A session that
        overlaps none goes to the nearest charge within MERCEDES_MATCH_S (Mercedes counts
        from payment to unplugging, the logbook from charging on to off), but only to a
        charge no session overlaps: one that has its own session isn't also given a
        neighbour's, which belongs to a charge the logbook didn't see.

        A charge whose sessions have all gone to another charge (it was nearest until
        that charge was logged) loses its price again. A price saved before the sessions
        were kept (0.38.0) has no sessions and stays as it is. Call inside a transaction."""
        margin = MERCEDES_MATCH_S
        sessions = c.execute(
            "SELECT start_ts, end_ts, cost, station FROM mb_sessions WHERE car = ? ORDER BY start_ts", (car,)
        ).fetchall()
        matches: list[tuple[sqlite3.Row, int | None]] = []
        overlapped: set[int] = set()
        near: dict[int, list[sqlite3.Row]] = {}
        for i, s in enumerate(sessions):
            best, best_overlap = None, 0.0
            near[i] = []
            for ch in c.execute(
                "SELECT id, start_ts, end_ts FROM charges WHERE car = ? AND at_home = 0 "
                "AND start_ts <= ? AND end_ts >= ?",
                (car, s["end_ts"] + margin, s["start_ts"] - margin),
            ):
                overlap = min(ch["end_ts"], s["end_ts"]) - max(ch["start_ts"], s["start_ts"])
                if overlap > best_overlap:
                    best, best_overlap = ch["id"], overlap
                near[i].append(ch)
            if best is not None:
                overlapped.add(best)
            matches.append((s, best))
        totals: dict[int, list] = {}
        for i, (s, best) in enumerate(matches):
            if best is None:
                # No overlap: the smallest gap, then the nearest start, among charges
                # that have no session of their own.
                free = [ch for ch in near[i] if ch["id"] not in overlapped]
                if not free:
                    continue
                best = max(
                    free,
                    key=lambda ch: (
                        min(ch["end_ts"], s["end_ts"]) - max(ch["start_ts"], s["start_ts"]),
                        -abs(ch["start_ts"] - s["start_ts"]),
                    ),
                )["id"]
            total = totals.setdefault(best, [0.0, None])
            total[0] += s["cost"]
            # The station of the latest session that names one.
            total[1] = s["station"] or total[1]
        changed = 0
        for charge_id, (cost, station) in totals.items():
            cost = round(cost, 4)
            cur = c.execute(
                "UPDATE charges SET mb_cost = ?, mb_station = ?, mb_from_sessions = 1 WHERE id = ? "
                "AND (mb_cost IS NOT ? OR mb_station IS NOT ? OR mb_from_sessions IS NOT 1)",
                (cost, station, charge_id, cost, station),
            )
            changed += cur.rowcount
        # Prices from sessions that now belong to another charge.
        ids = list(totals)
        cur = c.execute(
            "UPDATE charges SET mb_cost = NULL, mb_station = NULL, mb_from_sessions = NULL "
            f"WHERE car = ? AND mb_from_sessions = 1 AND id NOT IN ({', '.join('?' for _ in ids)})",
            (car, *ids),
        )
        return changed + cur.rowcount

    def charges(
        self, car: str, start_ts: float, end_ts: float, limit: int = 2000
    ) -> list[dict[str, Any]]:
        rows = self._exec(
            "SELECT * FROM charges WHERE car = ? AND start_ts >= ? AND start_ts < ? "
            "ORDER BY start_ts DESC LIMIT ?",
            (car, start_ts, end_ts, limit),
        )
        places = self.places()
        rates = self._rates_by_location()
        out = []
        for r in rows:
            d = dict(r)
            d["at_home"] = bool(d["at_home"])
            d["place_id"] = None
            if d.get("place") is None and (p := match_place(places, d.get("lat"), d.get("lon"))):
                d["place"] = p["name"]
                d["place_id"] = p["id"]
            d["kwh"], d["kwh_source"] = charge_energy(d)
            d["station"] = d.pop("mb_station", None)
            d.pop("mb_from_sessions", None)
            self._apply_rate(d, rates)
            out.append(d)
        return out

    @staticmethod
    def _apply_rate(d: dict[str, Any], rates: dict[str, list[dict[str, Any]]]) -> None:
        """Metered cost wins; otherwise cost the charge at its place's rate then."""
        d["rate"] = None
        if d.get("cost") is not None:
            # "meter" (home charger meter) or "power" (car's charging power x live price)
            d["cost_source"] = d.get("cost_basis") or "meter"
            return
        d["cost_source"] = None
        kwh = d.get("kwh")
        entry = rate_at(rates.get(d.get("place") or "", []), d["start_ts"])
        if entry is None or kwh is None:
            # No rate of the user's own: the price Mercedes listed for a public charge.
            if d.get("mb_cost") is not None:
                d["cost"] = d["mb_cost"]
                d["cost_source"] = "mercedes"
            return
        rate = rate_for(entry, d["start_ts"], d.get("end_ts"))
        d["rate"] = round(rate, 5)
        d["cost"] = round(kwh * rate, 4)
        d["cost_source"] = "free" if rate == 0 else "rate"

    def last_charge(self, car: str) -> dict[str, Any] | None:
        rows = self.charges(car, 0, 1e12, limit=1)
        return rows[0] if rows else None

    def replace_between(
        self, car: str, start_ts: float, end_ts: float, trips: list[dict[str, Any]], charges: list[dict[str, Any]]
    ) -> None:
        """Swap in imported history: drop this car's rows in the window, insert new ones.

        A replayed trip the user had deleted (its odometer span is in ``deleted_spans``)
        stays deleted.
        """
        charge_rows = [_charge_row(c) for c in charges]
        with self._lock:
            assert self._conn is not None
            with self._conn:  # one transaction
                spans = self._conn.execute(
                    "SELECT odo_start_km, odo_end_km, start_ts, end_ts FROM deleted_spans WHERE car = ?", (car,)
                ).fetchall()
                trip_rows = [_trip_row(t) for t in trips if not _was_deleted(t, spans)]
                window = (car, start_ts, end_ts)
                priced = self._conn.execute(
                    "SELECT start_ts, end_ts, mb_cost, mb_station, mb_from_sessions FROM charges "
                    "WHERE car = ? AND start_ts >= ? "
                    "AND start_ts < ? AND mb_cost IS NOT NULL ORDER BY start_ts",
                    window,
                ).fetchall()
                self._conn.execute("DELETE FROM trips WHERE car = ? AND start_ts >= ? AND start_ts < ?", window)
                self._conn.execute("DELETE FROM charges WHERE car = ? AND start_ts >= ? AND start_ts < ?", window)
                self._conn.executemany(_insert_sql("trips", TRIP_COLS), trip_rows)
                self._conn.executemany(_insert_sql("charges", CHARGE_COLS), charge_rows)
                # The new charges take back the prices Mercedes listed for them: first
                # as they were (prices saved before 0.39.0 have no sessions kept), then
                # worked out again from the kept sessions.
                # Each old price goes to the new charge it overlaps most. Two old charges
                # that are one charge now both add their price to it (0.38.0 prices have
                # no sessions to work it out again from).
                carried: dict[int, list] = {}
                for old in priced:
                    row = self._conn.execute(
                        "SELECT id FROM charges WHERE car = ? AND at_home = 0 AND start_ts >= ? AND start_ts < ? "
                        "AND start_ts < ? AND end_ts > ? ORDER BY MIN(end_ts, ?) - MAX(start_ts, ?) DESC LIMIT 1",
                        (car, start_ts, end_ts, old["end_ts"], old["start_ts"], old["end_ts"], old["start_ts"]),
                    ).fetchone()
                    if row is None:
                        continue
                    acc = carried.setdefault(row["id"], [0.0, None, 1])
                    acc[0] += old["mb_cost"]
                    acc[1] = old["mb_station"] or acc[1]
                    if old["mb_from_sessions"] != 1:
                        acc[2] = None  # part of it can't be worked out again: keep it
                self._conn.executemany(
                    "UPDATE charges SET mb_cost = ?, mb_station = ?, mb_from_sessions = ? WHERE id = ?",
                    [(round(cost, 4), station, flag, cid) for cid, (cost, station, flag) in carried.items()],
                )
                self._price_from_sessions(self._conn, car)

    def first_ts(self, car: str) -> float | None:
        rows = self._exec(
            "SELECT MIN(start_ts) AS t FROM (SELECT start_ts FROM trips WHERE car = ? "
            "UNION ALL SELECT start_ts FROM charges WHERE car = ?)",
            (car, car),
        )
        return rows[0]["t"] if rows else None

    # ----- totals ------------------------------------------------------------------------

    def totals(self, car: str, start_ts: float, end_ts: float) -> dict[str, Any]:
        t = self._exec(
            "SELECT COUNT(*) AS n, COALESCE(SUM(distance_km), 0) AS km, "
            "COALESCE(SUM(CASE WHEN soc_start > soc_end THEN soc_start - soc_end END), 0) AS soc_used, "
            "COALESCE(SUM(CASE WHEN soc_start >= soc_end THEN distance_km END), 0) AS km_with_soc "
            "FROM trips WHERE car = ? AND start_ts >= ? AND start_ts < ?",
            (car, start_ts, end_ts),
        )[0]
        # Charges go through charges() so place names and rate costs are applied.
        ch = self.charges(car, start_ts, end_ts, limit=100000)
        return {
            "trips": t["n"],
            "distance_km": t["km"],
            "soc_used": t["soc_used"],
            "distance_km_with_soc": t["km_with_soc"],
            "charges": len(ch),
            "charged_kwh": sum((c.get("kwh") or 0) for c in ch),
            "charge_cost": sum((c.get("cost") or 0) for c in ch),
        }

    def idle_parks(
        self, car: str, since_ts: float, min_hours: float, until_ts: float = 1e12
    ) -> list[tuple]:
        """(hours, soc_drop) for uncharged parks that ended between since_ts and until_ts."""
        # Drain is measured after any charge (park_drain_hours); rows from before
        # that column existed only count when the park had no charge.
        rows = self._exec(
            "SELECT COALESCE(park_drain_hours, park_hours) AS h, park_soc_drop FROM trips "
            "WHERE car = ? AND start_ts >= ? AND start_ts < ? AND park_soc_drop IS NOT NULL "
            "AND (park_drain_hours IS NOT NULL OR park_charged = 0) "
            "AND COALESCE(park_drain_hours, park_hours) >= ?",
            (car, since_ts, until_ts, min_hours),
        )
        return [(r["h"], r["park_soc_drop"]) for r in rows]
