"""Rebuild trips and charges from Home Assistant's recorder history.

Replays the car's recorded states through the same rules the live logger
uses, for the period before the logbook was set up. Re-running replaces the
previously imported rows (everything before the cut-off) and never touches
rows the live logger wrote.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.components.recorder import get_instance, history
from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util

from .const import (
    CHARGE_GAP_MINUTES,
    CONF_CAPACITY,
    CONF_CHARGE_POWER,
    CONF_CHARGER_ENERGY,
    CONF_CHARGING,
    CONF_HOME_ZONE,
    CONF_IGNITION,
    CONF_MIN_DISTANCE,
    CONF_ODOMETER,
    CONF_PRICE,
    CONF_RANGE,
    CONF_SOC,
    CONF_STOP_MINUTES,
    CONF_TRACKER,
    CONF_TRIP_DISTANCE,
    DEFAULT_HOME_ZONE,
    DEFAULT_MIN_DISTANCE_KM,
    DEFAULT_STOP_MINUTES,
    DOMAIN,
    IGNITION_OFF,
    UNKNOWN_STATES,
)
from . import rules
from .temperature import temp_c, temp_source
from .logger import MOVE_TRIGGER_M, STALE_MINUTES, CarLogger, _kw, _kwh, _moved_m, _num, _price_of, _to_km

_LOGGER = logging.getLogger(__name__)


def _fetch(hass: HomeAssistant, start: datetime, end: datetime, ids: list[str]):
    return history.get_significant_states(
        hass,
        start,
        end,
        ids,
        include_start_time_state=True,
        significant_changes_only=False,
        minimal_response=False,
        no_attributes=False,
    )


class _Replay:
    """The live logger's rules, driven by recorded states instead of events."""

    def __init__(self, logger: CarLogger) -> None:
        self.lg = logger
        self.temp_id: str | None = None
        self.conf = logger.conf
        self.cur: dict[str, State] = {}
        self.trip: dict[str, Any] | None = None
        self.charge: dict[str, Any] | None = None
        self.park: dict[str, Any] = {"ts": None, "soc": None, "charged": False}
        self.trips: list[dict[str, Any]] = []
        self.charges: list[dict[str, Any]] = []
        self.stop = float(self.conf.get(CONF_STOP_MINUTES, DEFAULT_STOP_MINUTES)) * 60
        self.min_km = float(self.conf.get(CONF_MIN_DISTANCE, DEFAULT_MIN_DISTANCE_KM))
        self.odo_last_km: float | None = None  # the last odometer reading, across "unavailable"
        self.odo_lost_ts = 0.0  # when it went unavailable
        # Replays of the other cars on the same home meter, fed the same moments,
        # so a shared meter step is split as the live logger splits it.
        self.peers: list[_Replay] = []

    # value helpers from the replayed "current" states
    def _val(self, key: str) -> float | None:
        eid = self.conf.get(key)
        return _num(self.cur.get(eid)) if eid else None

    def _kw(self) -> float | None:
        """The charging power now, in kW."""
        eid = self.conf.get(CONF_CHARGE_POWER)
        return _kw(self.cur.get(eid)) if eid else None

    def _price(self) -> float | None:
        eid = self.conf.get(CONF_PRICE)
        return _price_of(self.cur.get(eid)) if eid else None

    def _km(self, key: str) -> float | None:
        eid = self.conf.get(key)
        st = self.cur.get(eid) if eid else None
        return _to_km(_num(st), st)

    def _pos(self):
        st = self.cur.get(self.conf[CONF_TRACKER])
        if st is None:
            return None
        lat, lon = st.attributes.get("latitude"), st.attributes.get("longitude")
        if lat is None or lon is None:
            return None
        return float(lat), float(lon), st.attributes.get("timestamp")

    def _place(self, lat, lon):
        return self.lg._place(lat, lon)  # HA zones as they are now

    # ----- trips -----
    def start_trip(self, ts: float, odo_start_km: float | None = None) -> None:
        pos = self._pos()
        lat, lon = (pos[0], pos[1]) if pos else (None, None)
        soc = self._val(CONF_SOC)
        self._freeze_charge_soc()
        self.trip = {
            "start_ts": ts,
            "odo_start_km": odo_start_km if odo_start_km is not None else self._km(CONF_ODOMETER),
            "counter_last": self._km(CONF_TRIP_DISTANCE),
            "counter_km": 0.0,
            "soc_start": soc,
            "range_start_km": self._km(CONF_RANGE),
            "start_lat": lat,
            "start_lon": lon,
            "start_place": self._place(lat, lon)[0],
            "points": [[round(ts), lat, lon]] if pos else [],
            "last_fix": pos[2] if pos else None,
            "moved_ts": ts,
            "temp_c": temp_c(self.cur.get(self.temp_id)) if self.temp_id else None,
            **rules.park_fields(self.park, ts, soc),
        }

    def _freeze_charge_soc(self) -> None:
        """Driving before the charge is closed: the live logger's rule."""
        if self.charge and "off_ts" in self.charge and self.charge.get("soc_end") is None:
            self.charge["soc_end"] = self._val(CONF_SOC)

    def end_trip(self) -> None:
        t = self.trip
        self.trip = None
        odo_end = self._km(CONF_ODOMETER)
        odo_km = (
            odo_end - t["odo_start_km"]
            if odo_end is not None and t["odo_start_km"] is not None
            else None
        )
        counter = t["counter_km"] if self.conf.get(CONF_TRIP_DISTANCE) else None
        if counter is not None and (odo_km is None or abs(counter - odo_km) <= 2.0):
            distance = counter
        else:
            distance = odo_km or 0.0
        if distance < self.min_km:
            return
        pos = self._pos()
        lat, lon = (pos[0], pos[1]) if pos else (None, None)
        pts = t["points"]
        if pos and (not pts or pts[-1][1:] != [lat, lon]):
            pts.append([round(t["off_ts"]), lat, lon])
        soc_end = rules.trip_soc_end(self._val(CONF_SOC), self.charge, t["off_ts"])
        self.trips.append(
            {
                "car": self.lg.car_id,
                "start_ts": t["start_ts"],
                "end_ts": t["off_ts"],
                "odo_start_km": t["odo_start_km"],
                "odo_end_km": odo_end,
                "distance_km": round(distance, 3),
                "soc_start": t["soc_start"],
                "soc_end": soc_end,
                "range_start_km": t["range_start_km"],
                "range_end_km": self._km(CONF_RANGE),
                "start_lat": t["start_lat"],
                "start_lon": t["start_lon"],
                "end_lat": lat,
                "end_lon": lon,
                "start_place": t["start_place"],
                "end_place": self._place(lat, lon)[0],
                "park_hours": t["park_hours"],
                "park_drain_hours": t["park_drain_hours"],
                "park_soc_drop": t["park_soc_drop"],
                "park_charged": t["park_charged"],
                "points": pts,
                "temp_c": t.get("temp_c"),
            }
        )
        # A charge that started before the trip was closed belongs to this park.
        self.park = rules.new_park(
            t["off_ts"], soc_end, rules.charging_into_park(self.charge, t["off_ts"])
        )

    # ----- charges -----
    def start_charge(self, ts: float) -> None:
        pos = self._pos()
        lat, lon = (pos[0], pos[1]) if pos else (None, None)
        name, zone_id = self._place(lat, lon)
        self.charge = {
            "start_ts": ts,
            "soc_start": self._val(CONF_SOC),
            "place": name,
            "lat": lat,
            "lon": lon,
            "at_home": zone_id == self.conf.get(CONF_HOME_ZONE, DEFAULT_HOME_ZONE),
            "kwh_meter": 0.0,
            "cost": 0.0,
            "priced_kwh": 0.0,
            "priced_kwh_power": 0.0,
            "max_power_kw": 0.0,
            "last_ts": ts,
        }
        if self.conf.get(CONF_CHARGE_POWER):
            power = self._kw() or 0.0
            rules.add_power_sample(self.charge, ts, power, self._price())
            self.charge["max_power_kw"] = max(power, 0.0)  # the live logger's rule
        self.park["charged"] = True

    def end_charge(self) -> None:
        c = self.charge
        self.charge = None
        soc_end = c["soc_end"] if c.get("soc_end") is not None else self._val(CONF_SOC)
        cap = float(self.conf.get(CONF_CAPACITY) or 0)
        kwh_car = (
            round((soc_end - c["soc_start"]) / 100 * cap, 2)
            if soc_end is not None and c["soc_start"] is not None and cap
            else None
        )
        meter = c["kwh_meter"]
        rules.add_power_sample(c, c.get("off_ts", c["last_ts"]), 0.0, None)
        kwh_power = (c.get("kwh_power") or 0.0) if c["at_home"] else 0.0
        if meter <= 0 and kwh_power <= 0 and (kwh_car is None or kwh_car <= 0):
            return
        cost, basis = rules.charge_cost(c, bool(self.conf.get(CONF_PRICE)))
        self.charges.append(
            {
                "car": self.lg.car_id,
                "start_ts": c["start_ts"],
                "end_ts": c.get("off_ts", c["last_ts"]),  # when charging really stopped
                "soc_start": c["soc_start"],
                "soc_end": soc_end,
                "kwh_car": kwh_car,
                "kwh_meter": round(meter, 3) if meter > 0 else None,
                "kwh_power": round(kwh_power, 3) if kwh_power > 0 else None,
                "cost": cost,
                "cost_basis": basis,
                "max_power_kw": c["max_power_kw"] or None,
                "place": c["place"],
                "at_home": c["at_home"],
                "lat": c["lat"],
                "lon": c["lon"],
            }
        )
        # Same park, now charged; drain is measured from the end of the charge.
        self.park = rules.after_charge(self.park, c.get("off_ts", c["last_ts"]), soc_end)

    def home_charge_power(self) -> float | None:
        """The live logger's ``_home_charge_power``, from the replayed states."""
        c = self.charge
        if c is None or not c["at_home"]:
            return None
        if "off_ts" in c:
            return 0.0
        if self.conf.get(CONF_CHARGE_POWER):
            return self._kw() or 0.0
        return 1.0

    def meter_share(self) -> float:
        """The live logger's ``_meter_share``: cars on one meter split it by power."""
        mine = self.home_charge_power()
        if mine is None:
            return 0.0
        powers = [mine] + [p for p in (o.home_charge_power() for o in self.peers) if p is not None]
        if len(powers) == 1:
            return 1.0
        total = sum(powers)
        return mine / total if total > 0 else 1.0 / len(powers)

    # ----- driver -----
    def feed(self, ts: float, eid: str, st: State) -> None:
        if self.trip and "off_ts" in self.trip and ts >= self.trip["off_ts"] + self.stop:
            self.end_trip()
        if self.charge and "off_ts" in self.charge and ts >= self.charge["off_ts"] + CHARGE_GAP_MINUTES * 60:
            self.end_charge()
        c = self.conf
        if (
            c.get(CONF_IGNITION) and self.trip and "off_ts" not in self.trip
            and ts - self.trip["moved_ts"] >= STALE_MINUTES * 60
        ):
            # Ignition stuck on with the car still (lost signal): the live stale check.
            self.trip["off_ts"] = self.trip["moved_ts"]
            self.end_trip()
        old = self.cur.get(eid)
        self.cur[eid] = st
        odo_rose, odo_before = False, None
        if eid == c[CONF_ODOMETER]:
            # As live: a reading back from "unavailable" is compared with the last one
            # (without an ignition sensor, only after a short dropout).
            a = _to_km(_num(st), st)
            b = _to_km(_num(old), old)
            if a is None and b is not None:
                self.odo_lost_ts = ts
            odo_before = b
            if b is None and (c.get(CONF_IGNITION) or ts - self.odo_lost_ts <= self.stop):
                odo_before = self.odo_last_km
            odo_rose = odo_before is not None and a is not None and a > odo_before
            if a is not None:
                self.odo_last_km = a
        # The car moved: the tracker jumped, or its trip counter went up.
        moved = (eid == c[CONF_TRACKER] and _moved_m(old, st) >= MOVE_TRIGGER_M) or (
            eid == c.get(CONF_TRIP_DISTANCE) and (_num(st) or 0) > (_num(old) or 0)
        )
        if c.get(CONF_IGNITION):
            moved = moved or odo_rose  # the live logger's rule
            if moved:
                ign = self.cur.get(c[CONF_IGNITION])
                if self.trip is None and ign is not None and ign.state not in IGNITION_OFF and ign.state not in UNKNOWN_STATES:
                    self.start_trip(ts)
                if self.trip is not None:
                    self.trip["moved_ts"] = ts
                    self._freeze_charge_soc()
        else:
            # No ignition sensor: the same movement rules as the live logger.
            moved = moved or odo_rose
            if moved:
                if self.trip is None:
                    self.start_trip(ts, odo_before if odo_rose else None)
                self.trip["off_ts"] = ts
                self._freeze_charge_soc()
        if eid == c.get(CONF_IGNITION):
            if st.state in UNKNOWN_STATES:
                return
            if st.state not in IGNITION_OFF:
                if self.trip is None:
                    self.start_trip(ts)
                else:
                    self.trip.pop("off_ts", None)
            elif self.trip is not None and "off_ts" not in self.trip:
                self.trip["off_ts"] = ts
        elif eid == c[CONF_TRACKER]:
            if self.trip is None:
                return
            pos = self._pos()
            if pos is None or (pos[2] is not None and pos[2] == self.trip["last_fix"]):
                return
            pts = self.trip["points"]
            if not pts or pts[-1][1:] != [pos[0], pos[1]]:
                pts.append([round(ts), pos[0], pos[1]])
                self.trip["last_fix"] = pos[2]
                self.trip["moved_ts"] = ts
        elif eid == c.get(CONF_TRIP_DISTANCE):
            if self.trip is None:
                return
            value = self._km(CONF_TRIP_DISTANCE)
            if value is None:
                return
            last = self.trip["counter_last"]
            if last is not None:
                self.trip["counter_km"] += value - last if value >= last else value
            self.trip["counter_last"] = value
        elif eid == c.get(CONF_CHARGING):
            if st.state in UNKNOWN_STATES:
                if self.charge is not None and "off_ts" not in self.charge:
                    self.charge.setdefault("lost_ts", ts)  # the live logger's rule
                return
            if st.state == "on":
                if self.charge is None:
                    self.start_charge(ts)
                elif "off_ts" not in self.charge:
                    self.charge.pop("lost_ts", None)  # charging all along
                elif self.charge.pop("off_ts", None) is not None:
                    # Resumed within the gap: the live logger's rule.
                    self.charge.pop("soc_end", None)
                    if c.get(CONF_CHARGE_POWER):
                        rules.add_power_sample(self.charge, ts, self._kw() or 0.0, self._price())
            elif self.charge is not None and "off_ts" not in self.charge:
                # Stopped while out of sight: at the last moment it was seen running.
                off = rules.last_seen(self.charge) if "lost_ts" in self.charge else ts
                self.charge.pop("lost_ts", None)
                self.charge["off_ts"] = off
                rules.add_power_sample(self.charge, off, 0.0, self._price())
        elif eid == c.get(CONF_PRICE):
            if self.charge is not None and "off_ts" not in self.charge and self.charge.get("pw_last"):
                rules.add_power_sample(self.charge, ts, None, _price_of(st))
        elif eid == c.get(CONF_CHARGER_ENERGY):
            # Readings after charging stopped still count (slow meters), as live.
            if self.charge is None or not self.charge["at_home"]:
                return
            n = _kwh(st)
            if n is None:
                return  # unavailable: measure across it from the last good reading
            o = self.charge.get("meter_last")
            if o is None:
                o = _kwh(old)
            step = rules.meter_step(o, n, ts - self.charge.get("meter_last_ts", ts))
            self.charge["meter_last"], self.charge["meter_last_ts"] = n, ts
            step *= self.meter_share()
            if step <= 0:
                return
            self.charge["kwh_meter"] += step
            price = self._price()
            if price is not None:
                self.charge["cost"] += step * price
                self.charge["priced_kwh"] += step
            self.charge["last_ts"] = ts
        elif eid == c.get(CONF_CHARGE_POWER) and self.charge is not None:
            p = _kw(st)
            if p is not None and p > self.charge["max_power_kw"]:
                self.charge["max_power_kw"] = p
            if p and p > 0:
                self.charge["last_ts"] = ts
            if p is not None and "off_ts" not in self.charge:
                if "lost_ts" in self.charge:
                    if p <= 0:
                        return  # the live logger's rule: "off" ends it when last seen
                    self.charge.pop("lost_ts")
                rules.add_power_sample(self.charge, ts, p, self._price())


async def async_import_history(
    hass: HomeAssistant, logger: CarLogger, cutoff: datetime, days: int = 365
) -> dict[str, int]:
    """Replay recorder history before ``cutoff`` and store it. Returns counts."""
    conf = logger.conf
    keys = (
        CONF_IGNITION, CONF_TRACKER, CONF_ODOMETER, CONF_SOC, CONF_RANGE,
        CONF_TRIP_DISTANCE, CONF_CHARGING, CONF_CHARGER_ENERGY, CONF_PRICE,
        CONF_CHARGE_POWER,
    )

    def ids_of(c: dict[str, Any]) -> list[str]:
        return [c[k] for k in keys if c.get(k)]

    ids = ids_of(conf)
    temp_id = temp_source(hass, conf)
    if temp_id:
        ids.append(temp_id)

    replay = _Replay(logger)
    replay.temp_id = temp_id
    # Other cars charging from the same home meter (two cars on one wallbox). They
    # are replayed alongside, only so this car takes its share of each meter step.
    meter = conf.get(CONF_CHARGER_ENERGY)
    feeds: list[tuple[_Replay, set[str]]] = []
    if meter:
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            other = entry.runtime_data
            if (
                not isinstance(other, CarLogger) or other is logger
                or other.conf.get(CONF_CHARGER_ENERGY) != meter
                or other.conf.get(CONF_CHARGING) == conf.get(CONF_CHARGING)  # the same car
            ):
                continue
            peer = _Replay(other)
            replay.peers.append(peer)
            feeds.append((peer, set(ids_of(other.conf))))
    feeds.append((replay, set(ids)))
    # This car's own entities first and in their usual order: updates at the same
    # moment are replayed in this order.
    all_ids = list(dict.fromkeys([*ids, *(i for r in replay.peers for i in ids_of(r.conf))]))

    start = cutoff - timedelta(days=days)
    states = await get_instance(hass).async_add_executor_job(_fetch, hass, start, cutoff, all_ids)

    events: list[tuple[float, int, str, State]] = []
    # Priority keeps simultaneous updates in a sensible order: values first,
    # then ignition/charging, so a trip starts with the values of that moment.
    prio = {i: 0 for i in all_ids}
    for r, _ in feeds:
        for k in (CONF_IGNITION, CONF_CHARGING):
            if r.conf.get(k):
                prio[r.conf[k]] = 1
    for eid, rows in states.items():
        for st in rows:
            events.append((st.last_updated.timestamp(), prio.get(eid, 0), eid, st))
    events.sort(key=lambda e: (e[0], e[1]))

    for ts, _, eid, st in events:
        # The other cars first, so a meter step sees them as they are at that moment.
        for r, f in feeds:
            if eid in f:
                r.feed(ts, eid, st)
    # Close anything that had finished before the cut-off.
    end_ts = cutoff.timestamp()
    if replay.trip and "off_ts" in replay.trip and end_ts >= replay.trip["off_ts"] + replay.stop:
        replay.end_trip()
    if replay.charge and "off_ts" in replay.charge:
        replay.end_charge()

    # Replace only what the recorder could rebuild. Older rows may be all that's left
    # of them, so they stay, and with no history at all nothing is deleted.
    first_ts = next((ts for ts, _, eid, _ in events if eid in ids and eid != temp_id), None)
    if first_ts is None:
        _LOGGER.info("%s: no recorded history before the cut-off, so the log is unchanged", logger.car_id)
    else:
        await hass.async_add_executor_job(
            logger.db.replace_between, logger.car_id, max(first_ts, start.timestamp()), end_ts,
            replay.trips, replay.charges,
        )
    logger.adopt_imported_park(replay.park, end_ts)
    _LOGGER.info(
        "%s: imported %d trips and %d charges from history (%s to %s)",
        logger.car_id, len(replay.trips), len(replay.charges),
        dt_util.as_local(start).date(), dt_util.as_local(cutoff).date(),
    )
    return {"trips": len(replay.trips), "charges": len(replay.charges)}
