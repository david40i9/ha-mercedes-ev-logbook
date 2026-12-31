"""Per-car trip and charging-session detection.

Trips: a trip starts when the ignition leaves "off" and ends once it has been
off for ``stop_minutes``. Distance comes from the odometer (the car's own
"since start" counters only reset after a long park, so they can't split
trips). Short blips that don't move the odometer are dropped and the car is
treated as still parked.

Parks: the gap before each trip. If the car didn't charge in that gap, the
battery % lost is the idle drain.

Charging: follows the car's "charging active" sensor. If a charger energy
meter is configured and the car is in the home zone, the meter's increase
(and its cost at the live price) is credited to this car's session.

Plug: if the car has mbapi2020's Charge Coupler AC/DC Status sensors, each charge
also records AC or DC and when the cable was plugged in and taken out.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
import sqlite3
import time
from typing import Any

from homeassistant.components.zone import async_active_zone
from homeassistant.const import ATTR_LATITUDE, ATTR_LONGITUDE, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.util import slugify
from homeassistant.util.unit_conversion import EnergyConverter, PowerConverter

from .const import (
    CHARGE_GAP_MINUTES,
    CONF_CAPACITY,
    CONF_CHARGE_POWER,
    CONF_CHARGER_ENERGY,
    CONF_CHARGING,
    CONF_CURRENCY,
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
    KM_PER_MI,
    MB_SESSION_SUFFIX,
    MB_SESSION_TYPE_PUBLIC,
    PLUG_IN,
    PLUG_KEYS,
    PLUG_OUT,
    SIGNAL_UPDATED,
    STORAGE_VERSION,
    UNKNOWN_STATES,
)
from . import gaps, rules
from .db import LogbookDB, distance_m
from .temperature import temp_c, temp_source

_LOGGER = logging.getLogger(__name__)


def _ts(value: Any) -> float | None:
    """A timestamp attribute (a datetime, or an ISO string once stored) as epoch seconds."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None:
        return None
    return value.timestamp()


def _mb_public(a: Any, currency: str | None) -> tuple[float, float, float, str | None] | None:
    """(start, end, cost, station) for one session from mbapi2020, when it is a priced
    public session in the logbook's currency; else None."""
    if not isinstance(a, dict):
        return None
    start, end, cost = _ts(a.get("start")), _ts(a.get("end")), a.get("cost")
    if a.get("type") != MB_SESSION_TYPE_PUBLIC or start is None or end is None:
        return None
    if not isinstance(cost, (int, float)) or isinstance(cost, bool) or cost < 0:
        return None
    if a.get("currency") and currency and a["currency"] != currency:
        return None
    station = a.get("location") if isinstance(a.get("location"), str) and a.get("location") else None
    return start, end, float(cost), station


def mb_public_sessions(state: State | None, currency: str | None) -> list[tuple[float, float, float, str | None]]:
    """The priced public sessions on mbapi2020's Last charging session sensor: the
    last session, plus every session in its ``sessions`` list (this month and last,
    mbapi2020 0.46.1+), which also holds sessions Mercedes listed late. The list is
    empty until mbapi2020's first read after a restart: that means "not read yet",
    never "no sessions", and only adds nothing."""
    if state is None:
        return []
    found: dict[tuple[float, float], tuple[float, float, float, str | None]] = {}
    listed = state.attributes.get("sessions")
    for a in [*(listed if isinstance(listed, list) else []), state.attributes]:
        if (session := _mb_public(a, currency)) is not None:
            found[session[:2]] = session
    return list(found.values())


def _num(state: State | None) -> float | None:
    if state is None or state.state in UNKNOWN_STATES:
        return None
    try:
        return float(state.state)
    except (TypeError, ValueError):
        return None


# Without an ignition sensor, a position jump this big counts as the car moving.
MOVE_TRIGGER_M = 200.0
# With an ignition sensor: no movement for this long ends the trip anyway. The car
# can lose signal before it reports ignition off (underground car parks), leaving
# the ignition stuck on until the next drive.
STALE_MINUTES = 30
# Ending a trip waits this long for an unavailable odometer (after a restart).
END_RETRY_SECONDS = 60
END_RETRIES = 30
# A trip or charge the database refused (disk full, locked) is kept and tried again.
WRITE_RETRY_MINUTES = 5


def _moved_m(old: State | None, new: State | None) -> float:
    """Distance between two tracker states' positions (0 if either is unknown)."""
    try:
        a = (float(old.attributes["latitude"]), float(old.attributes["longitude"]))
        b = (float(new.attributes["latitude"]), float(new.attributes["longitude"]))
    except (AttributeError, KeyError, TypeError, ValueError):
        return 0.0
    return distance_m(a[0], a[1], b[0], b[1])


# Price sensors in a currency's minor unit (pence, cents, öre...) per kWh.
_MINOR_UNITS = {"p", "gbx", "pence", "c", "ct", "cent", "cents", "öre", "ore", "øre", "rp", "gr", "grosz", "kop", "hal"}


def _in_unit(state: State | None, converter: type, to_unit: str) -> float | None:
    """A sensor's value in ``to_unit``, from whatever unit it reports in (W, Wh, MWh, ...).
    No unit, or one Home Assistant can't convert, is taken as ``to_unit`` already."""
    value = _num(state)
    if value is None:
        return None
    unit = state.attributes.get("unit_of_measurement")
    if unit and unit != to_unit and unit in converter.VALID_UNITS:
        return converter.convert(value, unit, to_unit)
    return value


def _kw(state: State | None) -> float | None:
    """A charging power sensor's value in kW."""
    return _in_unit(state, PowerConverter, UnitOfPower.KILO_WATT)


def _kwh(state: State | None) -> float | None:
    """An energy meter's value in kWh."""
    return _in_unit(state, EnergyConverter, UnitOfEnergy.KILO_WATT_HOUR)


def _price_of(state: State | None) -> float | None:
    """A price sensor's value in whole currency per kWh, whatever unit it reports in:
    £/kWh, p/kWh, c/kWh, ct/kWh, öre/kWh, €/MWh, ..."""
    value = _num(state)
    if value is None:
        return None
    unit = str(state.attributes.get("unit_of_measurement") or "").strip()
    money, _, energy = unit.partition("/")
    if energy.strip().lower() == "mwh":
        value /= 1000
    elif energy.strip().lower() == "wh":
        value *= 1000
    # "GBp" is pence but "GBP" is pounds, so only that one is case-sensitive.
    m = money.strip()
    if m == "GBp" or (m != "GBP" and m.lower() in _MINOR_UNITS):
        value /= 100
    return value


def _to_km(value: float | None, state: State | None) -> float | None:
    if value is None or state is None:
        return None
    unit = (state.attributes.get("unit_of_measurement") or "km").lower()
    return value * KM_PER_MI if unit in ("mi", "miles") else value


class CarLogger:
    """Watches one car's entities and writes trips and charges to the DB."""

    def __init__(
        self, hass: HomeAssistant, car_id: str, conf: dict[str, Any], db: LogbookDB
    ) -> None:
        self.hass = hass
        self.car_id = car_id
        self.conf = conf
        self.db = db
        self._store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{car_id}")
        self._state: dict[str, Any] = {}
        self._unsubs: list = []
        self._end_timer = None
        self._end_tries = 0
        self._stale_timer = None
        self._charge_end_timer = None
        self._retry_timer = None
        self._plugs: dict[str, str] = {}  # plug sensor entity_id -> "AC" / "DC"
        self._mb_session: str | None = None  # mbapi2020's Last charging session sensor
        # The last odometer reading seen, and when it went unavailable, so a reading that
        # comes back higher after a short spell of that still counts as the car moving.
        self._odo_last_km: float | None = None
        self._odo_lost_ts = 0.0
        # When this logger started watching (see the no-movement check).
        self._watch_from = 0.0

    # ----- public state used by entities -------------------------------------------

    @property
    def trip_active(self) -> bool:
        return self._state.get("trip") is not None

    @property
    def charge_active(self) -> bool:
        return self._state.get("charge") is not None

    @property
    def current_trip(self) -> dict[str, Any] | None:
        return self._state.get("trip")

    @property
    def imported(self) -> bool:
        return bool(self._state.get("imported"))

    @callback
    def adopt_imported_park(self, park: dict[str, Any], cutoff_ts: float) -> None:
        """After an import, measure the next park from the last imported trip.

        Only while nothing has happened live since set-up; otherwise the live
        park is newer and already right.
        """
        self._state["imported"] = True
        live = self._state.get("park") or {}
        nothing_live = live.get("ts") is None or live.get("ts", 0) <= cutoff_ts + 600
        if park.get("ts") and nothing_live and not self._state.get("trip"):
            adopted = dict(park)
            adopted["charged"] = bool(park.get("charged")) or bool(live.get("charged"))
            self._state["park"] = adopted
        self._save()
        self._notify()

    # ----- lifecycle ----------------------------------------------------------------

    async def async_start(self) -> None:
        self._state = await self._store.async_load() or {}
        # Without an ignition sensor, trips are detected from the car moving.
        watched = [self.conf[CONF_TRACKER], self.conf[CONF_ODOMETER]]
        if self.conf.get(CONF_IGNITION):
            watched.append(self.conf[CONF_IGNITION])
        if self.conf.get(CONF_CHARGING):
            watched.append(self.conf[CONF_CHARGING])
        if self.conf.get(CONF_TRIP_DISTANCE):
            watched.append(self.conf[CONF_TRIP_DISTANCE])
        self._plugs = self._find_plugs()
        watched.extend(self._plugs)
        self._unsubs.append(
            async_track_state_change_event(self.hass, watched, self._on_change)
        )
        self._mb_session = self._find_mb_session()
        if self._mb_session:
            self._unsubs.append(
                async_track_state_change_event(self.hass, [self._mb_session], self._on_mb_session)
            )
        if self.conf.get(CONF_CHARGER_ENERGY):
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [self.conf[CONF_CHARGER_ENERGY]], self._on_meter
                )
            )
        if self.conf.get(CONF_CHARGE_POWER):
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, [self.conf[CONF_CHARGE_POWER]], self._on_power
                )
            )
            if self.conf.get(CONF_PRICE):
                self._unsubs.append(
                    async_track_state_change_event(
                        self.hass, [self.conf[CONF_PRICE]], self._on_price
                    )
                )
        # Home Assistant shutting down doesn't unload the car, so note the charge so
        # far then too: the delayed save is written out as it stops.
        self._unsubs.append(self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._on_ha_stop))
        self._watch_from = time.time()
        trip = self._state.get("trip")
        odo = self._odo_km()
        self._odo_last_km = odo if odo is not None else (trip or {}).get("moved_odo_km")
        if odo is None:
            self._odo_lost_ts = self._watch_from
        self._resync()
        if self._state.get("unsaved"):
            self._schedule_write_retry(60)

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        for timer in (self._end_timer, self._stale_timer, self._charge_end_timer, self._retry_timer):
            if timer:
                timer()
        self._retry_timer = None
        self._note_going_down()
        await self._store.async_save(self._state)

    @callback
    def _on_ha_stop(self, _event: Event) -> None:
        self._note_going_down()
        self._save()

    @callback
    def _note_going_down(self) -> None:
        charge = self._state.get("charge")
        if charge and "off_ts" not in charge and "lost_ts" not in charge:
            if charge.get("pw_last"):
                # Still charging as we stop: count the power up to now, so if it ends
                # while we're down, the session ends here rather than at the last change.
                rules.add_power_sample(charge, time.time(), None, self._price())
            # Out of sight from now: if it is found stopped later, it stopped here.
            charge["lost_ts"] = time.time()

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(lambda: self._state, 5)

    @callback
    def _notify(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_UPDATED.format(self.car_id))

    @callback
    def _resync(self) -> None:
        """Bring saved state in line with the car after a restart."""
        trip = self._state.get("trip")
        now = time.time()
        stop = self._stop_seconds()
        if self.conf.get(CONF_IGNITION):
            ign = self.hass.states.get(self.conf[CONF_IGNITION])
            ign_off = ign is not None and ign.state in IGNITION_OFF
            if trip and "off_ts" in trip and not ign_off:
                # The ignition went off, then HA restarted before the trip was closed.
                if self._ignition_on(ign) and now < trip["off_ts"] + stop:
                    self._reopen(trip)  # back on within the stop time: the same trip
                    self._watch_stale()
                elif self._ignition_on(ign):
                    self._end_overdue_trip()  # a new drive has begun since
                else:
                    # Sensors not loaded yet; the "off" that comes later changes nothing.
                    self._schedule_trip_end(max(0.0, trip["off_ts"] + stop - now))
            elif trip and ign_off:
                if "off_ts" not in trip:
                    # Ended while HA was down: close it at the last movement seen (not
                    # now, which would count the downtime), unless the odometer shows it
                    # drove on unseen (see _async_end_trip).
                    trip["off_ts"] = trip.get("moved_ts") or trip["start_ts"]
                    trip["off_latest"] = now
                    self._snapshot_end(trip)
                else:
                    # It stopped before HA went down, and what was noted then stands:
                    # the car may have driven somewhere else since.
                    self._snapshot_end(trip, fill_only=True)
                self._schedule_trip_end(0)
            elif not trip and self._ignition_on(ign):
                self._start_trip()
            elif trip:
                self._watch_stale()
        elif trip:
            # Movement mode: wait out the stop time from the last movement seen.
            last = trip.get("off_ts") or trip["start_ts"]
            trip["off_ts"] = last
            trip.setdefault("off_latest", now)
            self._snapshot_end(trip, fill_only=True)
            self._schedule_trip_end(max(0.0, last + stop - now))
        if self._state.get("ending") and self._odo_km() is not None:
            self.hass.async_create_task(self._async_finish_ending())
        if self.conf.get(CONF_CHARGING):
            chg = self.hass.states.get(self.conf[CONF_CHARGING])
            charge = self._state.get("charge")
            if chg is None or chg.state in UNKNOWN_STATES:
                # The car's sensors are often unavailable for a while after a restart;
                # that says nothing about charging. Wait for a real state.
                pass
            elif chg.state == "on" and not charge:
                self._start_charge()
            elif chg.state == "on" and "off_ts" in charge:
                # It had paused just before the restart and is charging again.
                if now < charge["off_ts"] + CHARGE_GAP_MINUTES * 60:
                    self._resume_charge(charge)  # within the gap: the same charge
                else:
                    self.hass.async_create_task(self._async_end_then_start_charge())
            elif chg.state == "on":
                charge.pop("lost_ts", None)  # still charging, as when we went down
            elif chg.state != "on" and charge:
                if "off_ts" not in charge:
                    # It stopped while Home Assistant was down: end it at the last thing
                    # we saw, so the downtime isn't counted as charging.
                    charge["off_ts"] = rules.last_seen(charge)
                    charge.pop("lost_ts", None)
                    rules.add_power_sample(charge, charge["off_ts"], 0.0, None)
                self._schedule_charge_end(0)
        for entity_id, kind in self._plugs.items():
            self._on_plug(entity_id, kind, self.hass.states.get(entity_id), resync=True)
        self._check_mb_session()
        if "park" not in self._state:
            self._state["park"] = self._park_snapshot()
        self._save()

    # ----- helpers --------------------------------------------------------------------

    def _stop_seconds(self) -> float:
        return self.conf.get(CONF_STOP_MINUTES, DEFAULT_STOP_MINUTES) * 60

    def _overdue(self, trip: dict[str, Any] | None) -> bool:
        """Is this trip past its stop time, still open only because it's waiting to end
        (for the odometer after a restart)? Then movement now is a new drive."""
        return bool(trip) and "off_ts" in trip and time.time() >= trip["off_ts"] + self._stop_seconds()

    def _mark_moved(self, trip: dict[str, Any]) -> None:
        """The car was seen moving: when, and the odometer then (see _async_end_trip)."""
        if trip.get("off_latest") or trip.get("off_ts", time.time()) < self._watch_from:
            # It stopped before HA restarted, or HA didn't see whether it did: the first
            # readings since may be driving done while HA was down, so they stay out of
            # the last movement seen until the trip is taken up again (_reopen,
            # _on_movement), and a drive made meanwhile isn't added to it.
            return
        trip["moved_ts"] = time.time()
        odo = self._odo_km()
        if odo is not None:
            trip["moved_odo_km"] = odo

    def _snapshot_end(self, trip: dict[str, Any], fill_only: bool = False) -> None:
        """Note where the trip stopped, as it stops: position, battery, range and the
        odometer, as far as they can be read. Closing the trip later uses these where
        the car can't be read then, or has driven on since (see _async_end_trip)."""
        end = trip.setdefault("end", {})
        pos = self._position()
        now = {
            "lat": pos[0] if pos else None,
            "lon": pos[1] if pos else None,
            "soc": self._soc(),
            "range_km": self._range_km(),
            "odo_km": self._odo_km(),
        }
        if not fill_only and now["odo_km"] is None:
            end.pop("odo_km", None)  # an earlier reading isn't where it stopped
        for key, value in now.items():
            if value is not None and not (fill_only and end.get(key) is not None):
                end[key] = value

    @staticmethod
    def _reopen(trip: dict[str, Any]) -> None:
        """Driving on within the stop time: the same trip, still open."""
        trip.pop("off_ts", None)
        trip.pop("end", None)
        trip.pop("off_latest", None)  # a restart time from earlier no longer applies

    def _freeze_charge_soc(self) -> None:
        """Driving after a charge stopped but before it closed: the battery is now being
        used, so the charge ends at the level as the car moves off."""
        charge = self._state.get("charge")
        if charge and "off_ts" in charge and charge.get("soc_end") is None:
            charge["soc_end"] = self._soc()

    def _ignition_on(self, state: State | None) -> bool:
        return (
            state is not None
            and state.state not in UNKNOWN_STATES
            and state.state not in IGNITION_OFF
        )

    def _odo_km(self) -> float | None:
        st = self.hass.states.get(self.conf[CONF_ODOMETER])
        return _to_km(_num(st), st)

    def _counter_km(self) -> float | None:
        """The car's 'distance since start' counter (0.1 resolution)."""
        if not self.conf.get(CONF_TRIP_DISTANCE):
            return None
        st = self.hass.states.get(self.conf[CONF_TRIP_DISTANCE])
        return _to_km(_num(st), st)

    def _soc(self) -> float | None:
        return _num(self.hass.states.get(self.conf[CONF_SOC]))

    def _range_km(self) -> float | None:
        if not self.conf.get(CONF_RANGE):
            return None
        st = self.hass.states.get(self.conf[CONF_RANGE])
        return _to_km(_num(st), st)

    def _position(self) -> tuple[float, float, str | None] | None:
        st = self.hass.states.get(self.conf[CONF_TRACKER])
        if st is None:
            return None
        lat = st.attributes.get(ATTR_LATITUDE)
        lon = st.attributes.get(ATTR_LONGITUDE)
        if lat is None or lon is None:
            return None
        return float(lat), float(lon), st.attributes.get("timestamp")

    def _place(self, lat: float | None, lon: float | None) -> tuple[str | None, str | None]:
        """(zone name, zone entity_id) for a position, from HA's own zones."""
        if lat is None or lon is None:
            return None, None
        zone = async_active_zone(self.hass, lat, lon, 0)
        if zone is None:
            return None, None
        return zone.name, zone.entity_id

    def _at_home(self) -> bool:
        pos = self._position()
        if pos is None:
            return False
        _, zone_id = self._place(pos[0], pos[1])
        return zone_id == self.conf.get(CONF_HOME_ZONE, DEFAULT_HOME_ZONE)

    def _park_snapshot(self) -> dict[str, Any]:
        return rules.new_park(time.time(), self._soc(), False)

    # ----- trips ----------------------------------------------------------------------

    @callback
    def _on_change(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        new = event.data["new_state"]
        old = event.data["old_state"]
        moving_mode = not self.conf.get(CONF_IGNITION)
        if entity_id == self.conf.get(CONF_IGNITION):
            self._on_ignition(new)
        elif entity_id == self.conf[CONF_TRACKER]:
            if _moved_m(old, new) >= MOVE_TRIGGER_M:
                self._on_movement() if moving_mode else self._on_drive()
            self._on_position()
        elif entity_id == self.conf.get(CONF_CHARGING):
            self._on_charging(new)
        elif entity_id in self._plugs:
            self._on_plug(entity_id, self._plugs[entity_id], new)
        elif entity_id == self.conf.get(CONF_TRIP_DISTANCE):
            if (_num(new) or 0) > (_num(old) or 0):
                self._on_movement() if moving_mode else self._on_drive()
            self._on_counter()
        elif entity_id == self.conf[CONF_ODOMETER]:
            after = _to_km(_num(new), new)
            before = _to_km(_num(old), old)
            if after is None and before is not None:
                self._odo_lost_ts = time.time()
            if before is None and (not moving_mode or time.time() - self._odo_lost_ts <= self._stop_seconds()):
                # Back from "unavailable": compare with the last reading. Without an ignition
                # sensor only after a short dropout: after a longer one, when the driving
                # happened is unknown, so it's left as a missed trip.
                before = self._odo_last_km
            if after is not None:
                self._odo_last_km = after
            if self._state.get("ending") and after is not None:
                self.hass.async_create_task(self._async_finish_ending())
            if before is not None and after is not None and after > before:
                # With an ignition sensor this only marks the car as moving, so a trip
                # that ends while HA is down ends at the last movement seen.
                self._on_movement(before) if moving_mode else self._on_drive()

    @callback
    def _on_movement(self, odo_before_km: float | None = None) -> None:
        """No ignition sensor: the car moved, so a trip is on until it stops moving."""
        if self._overdue(self._state.get("trip")):
            self._end_overdue_trip(odo_before_km)
            return
        if self._state.get("trip") is None:
            self._start_trip(odo_before_km)
        trip = self._state["trip"]
        trip["off_ts"] = time.time()  # last movement; the trip ends after the stop time
        trip.pop("off_latest", None)  # driving now: an earlier restart time no longer applies
        self._mark_moved(trip)
        self._snapshot_end(trip)
        self._freeze_charge_soc()
        self._save()
        self._schedule_trip_end(self._stop_seconds())

    @callback
    def _on_drive(self) -> None:
        """Ignition mode: the car moved. Restart a trip the stale check closed."""
        ign = self.hass.states.get(self.conf[CONF_IGNITION])
        if self._overdue(self._state.get("trip")) and self._ignition_on(ign):
            self._end_overdue_trip()
            return
        if self._state.get("trip") is None:
            if not self._ignition_on(ign):
                return
            self._start_trip()
        self._mark_moved(self._state["trip"])
        self._freeze_charge_soc()
        self._watch_stale()

    @callback
    def _watch_stale(self) -> None:
        """(Re)arm the no-movement check for an ignition-mode trip."""
        if self._stale_timer:
            self._stale_timer()
            self._stale_timer = None
        trip = self._state.get("trip")
        if trip is None or not self.conf.get(CONF_IGNITION):
            return
        due = trip.get("moved_ts", trip["start_ts"]) + STALE_MINUTES * 60 - time.time()

        @callback
        def _fire(_now) -> None:
            self._stale_timer = None
            t = self._state.get("trip")
            if t is None or "off_ts" in t:
                return
            last = t.get("moved_ts", t["start_ts"])
            if time.time() - last < STALE_MINUTES * 60 - 1:
                self._watch_stale()
                return
            _LOGGER.info("%s: no movement for %d min with the ignition on; ending the trip", self.car_id, STALE_MINUTES)
            t["off_ts"] = last
            if last < self._watch_from:
                # Last seen moving before HA restarted: if the odometer shows it drove on
                # meanwhile, it stopped some time before HA came back (see _async_end_trip).
                t["off_latest"] = self._watch_from
            self._snapshot_end(t)
            self.hass.async_create_task(self._async_end_trip())

        self._stale_timer = async_call_later(self.hass, timedelta(seconds=max(1.0, due)), _fire)

    @callback
    def _on_counter(self) -> None:
        """Accumulate the trip counter; it resets to 0 after a long park."""
        trip = self._state.get("trip")
        value = self._counter_km()
        if trip is None or value is None:
            return
        last = trip.get("counter_last")
        if last is not None:
            step = value - last if value >= last else value  # reset: count from 0
            trip["counter_km"] = (trip.get("counter_km") or 0.0) + step
        trip["counter_last"] = value
        self._save()

    @callback
    def _on_ignition(self, new: State | None) -> None:
        if new is None or new.state in UNKNOWN_STATES:
            return  # connectivity blips say nothing about driving
        trip = self._state.get("trip")
        if self._ignition_on(new):
            if self._overdue(trip):
                self._end_overdue_trip()  # a new drive, not the end of the old one
                return
            if self._end_timer:
                self._end_timer()
                self._end_timer = None
            if trip is None:
                self._start_trip()
            else:
                self._reopen(trip)
                self._save()
        elif trip is not None and "off_ts" not in trip:
            trip["off_ts"] = time.time()
            self._snapshot_end(trip)
            self._save()
            self._schedule_trip_end(self._stop_seconds())

    @callback
    def _end_overdue_trip(self, odo_before_km: float | None = None) -> None:
        """The car is driving again while the last trip waits to be closed: close that one
        now, with what is known, and start the new one after it."""
        trip = self._state.get("trip")
        if trip is None:
            return
        if self._end_timer:
            self._end_timer()
            self._end_timer = None
        self._state["trip"] = None  # set apart, so this drive isn't added to it
        self._end_tries = 0
        if trip.get("off_latest"):
            # HA restarted without seeing it stop, so it may have driven on unseen before
            # this: what the car reads now is the best end known (it ended by the restart;
            # see _async_end_trip), and the new drive starts from here.
            trip.setdefault("end", {}).pop("odo_km", None)
            self._snapshot_end(trip)
            odo_before_km = None
        else:
            self._snapshot_end(trip, fill_only=True)  # the car is still about where it stopped

        @callback
        def _start_new() -> None:
            if self._state.get("trip") is not None:
                return  # already started by a later event
            if self.conf.get(CONF_IGNITION):
                if self._ignition_on(self.hass.states.get(self.conf[CONF_IGNITION])):
                    self._start_trip()
            else:
                self._on_movement(odo_before_km)

        if (
            trip["end"].get("odo_km") is None
            and trip.get("odo_start_km") is not None
            and not self._state.get("ending")
        ):
            # No odometer reading since it stopped: it ends at the first one, which is
            # also where the new drive starts (see _async_finish_ending).
            self._state["ending"] = trip
            _start_new()
            self._save()
            return

        async def _run() -> None:
            await self._async_end_trip(trip, force=True)
            _start_new()

        self.hass.async_create_task(_run())

    async def _async_finish_ending(self) -> bool:
        """Close the trip set apart for the odometer, and give the drive since then the
        same reading as its start (and its park, which ended with that trip)."""
        trip = self._state.pop("ending", None)
        if trip is None:
            return False
        odo = self._odo_km()
        cur = self._state.get("trip")
        if cur is not None and "off_ts" in cur and cur.get("odo_start_km") is None:
            # The drive since has ended too, still with no reading in between: the two
            # can't be split, so they are logged as one trip rather than lost.
            _LOGGER.warning(
                "%s: no odometer reading between two drives; logging them as one trip", self.car_id
            )
            merged = {**trip, "off_ts": cur["off_ts"], "end": cur.get("end") or {}}
            merged["points"] = (trip.get("points") or []) + (cur.get("points") or [])
            merged["counter_km"] = (trip.get("counter_km") or 0.0) + (cur.get("counter_km") or 0.0)
            for key in ("moved_ts", "moved_odo_km"):
                if key in cur:
                    merged[key] = cur[key]
            merged.pop("off_latest", None)
            self._state["trip"] = merged
            await self._async_end_trip()
            return True
        await self._async_end_trip(trip, force=True)
        if cur is not None and cur.get("odo_start_km") is None and odo is not None:
            cur["odo_start_km"] = cur["moved_odo_km"] = odo
        if cur is not None:
            cur.update(rules.park_fields(self._state.get("park"), cur["start_ts"], cur.get("soc_start")))
        self._save()
        return False

    @callback
    def _schedule_trip_end(self, delay: float) -> None:
        if self._end_timer:
            self._end_timer()

        @callback
        def _fire(_now) -> None:
            self._end_timer = None
            self.hass.async_create_task(self._async_end_trip())

        self._end_timer = async_call_later(self.hass, timedelta(seconds=delay), _fire)

    @callback
    def _start_trip(self, odo_start_km: float | None = None) -> None:
        pos = self._position()
        lat, lon = (pos[0], pos[1]) if pos else (None, None)
        place, _ = self._place(lat, lon)
        now = time.time()
        soc = self._soc()
        self._freeze_charge_soc()
        odo = odo_start_km if odo_start_km is not None else self._odo_km()
        self._state["trip"] = {
            "start_ts": now,
            "odo_start_km": odo,
            "counter_last": self._counter_km(),
            "counter_km": 0.0,
            "soc_start": soc,
            "range_start_km": self._range_km(),
            "start_lat": lat,
            "start_lon": lon,
            "start_place": place,
            "points": [[round(now), lat, lon]] if pos else [],
            "last_fix": pos[2] if pos else None,
            "moved_ts": now,
            "moved_odo_km": odo,
            "temp_c": temp_c(self.hass.states.get(temp_source(self.hass, self.conf) or "")),
            **rules.park_fields(self._state.get("park"), now, soc),
        }
        self._save()
        self._notify()
        self._watch_stale()

    @callback
    def _on_position(self) -> None:
        trip = self._state.get("trip")
        pos = self._position()
        if trip is None or pos is None:
            return
        lat, lon, fix = pos
        if fix is not None and fix == trip.get("last_fix"):
            return  # the car re-sent the same fix
        pts = trip["points"]
        if pts and pts[-1][1] == lat and pts[-1][2] == lon:
            return
        pts.append([round(time.time()), lat, lon])
        trip["last_fix"] = fix
        if (
            "off_ts" in trip
            and not trip.get("off_latest")
            and trip["off_ts"] >= self._watch_from
            and time.time() < trip["off_ts"] + self._stop_seconds()
        ):
            # The parking fix can arrive after the stop: the trip ends there.
            trip.setdefault("end", {}).update(lat=lat, lon=lon)
        self._mark_moved(trip)
        self._save()
        self._watch_stale()

    async def _async_end_trip(self, trip: dict[str, Any] | None = None, force: bool = False) -> None:
        """Close the open trip (or `trip`, already set apart). force: don't wait for an
        unavailable odometer, because the car is driving again."""
        set_apart = trip is not None
        if not set_apart and self._state.get("ending"):
            # The trip before this one goes first, and it needs the odometer.
            if self._odo_km() is None and not force and self._end_tries < END_RETRIES:
                self._end_tries += 1
                self._schedule_trip_end(END_RETRY_SECONDS)
                return
            if await self._async_finish_ending():
                return  # joined with this one, and logged
        trip = trip or self._state.get("trip")
        if trip is None:
            return
        end = trip.get("end") or {}
        odo_now = self._odo_km()
        # The last reading seen while the trip was watched. With HA running, every rise
        # moves it on (late readings after the stop included), so if the odometer was
        # noted at the stop, a reading further on than this means the car was driven
        # again while HA was down. That drive is not this trip's: it shows as a missed
        # trip, unless it's too short to be one, when it stays with this trip.
        seen = [v for v in (end.get("odo_km"), trip.get("moved_odo_km")) if v is not None]
        last_seen = max(seen) if seen else None
        drove_on = (
            not set_apart
            and "off_ts" in trip
            and not trip.get("off_latest")
            and odo_now is not None
            and end.get("odo_km") is not None
            and odo_now - last_seen >= gaps.gap_min_km(self.conf)
        )
        # A trip set apart was closed because the car drove on: what it reads now is the
        # new drive's, so the values noted when it stopped come first.
        noted = set_apart or drove_on
        if drove_on:
            odo_end = last_seen
        elif set_apart:
            odo_end = end.get("odo_km") if end.get("odo_km") is not None else odo_now
        else:
            odo_end = odo_now
            if odo_end is None and (not trip.get("off_latest") or force or self._end_tries >= END_RETRIES):
                # The reading noted as it stopped. Not straight after a restart that
                # didn't see it stop (off_latest), though: it may have driven on since,
                # so wait for the odometer first.
                odo_end = end.get("odo_km")
            if odo_end is None and (force or self._end_tries >= END_RETRIES):
                odo_end = trip.get("moved_odo_km")  # at least keep the distance seen
        odo_start = trip.get("odo_start_km")
        if odo_end is None and odo_start is not None and not force and self._end_tries < END_RETRIES:
            # The car's sensors are often unavailable for a while after a restart.
            # Ending now would make the distance 0 and drop the trip: wait for them.
            self._end_tries += 1
            self._schedule_trip_end(END_RETRY_SECONDS)
            return
        if odo_end is None and odo_start is not None:
            _LOGGER.warning(
                "%s: odometer still unavailable after %d min; ending the trip without it",
                self.car_id, END_RETRIES * END_RETRY_SECONDS // 60,
            )
        self._end_tries = 0
        odo_km = odo_end - odo_start if odo_end is not None and odo_start is not None else None
        counter = trip.get("counter_km") if self.conf.get(CONF_TRIP_DISTANCE) else None
        # The counter has 0.1 resolution; the odometer may only report whole miles.
        # Trust the counter unless it disagrees with the odometer by more than that
        # rounding (e.g. a counter update was missed while HA was down).
        if counter is not None and (odo_km is None or abs(counter - odo_km) <= 2.0):
            distance = counter
        else:
            distance = odo_km or 0.0
        min_km = self.conf.get(CONF_MIN_DISTANCE, DEFAULT_MIN_DISTANCE_KM)
        if self._state.get("trip") is trip:
            self._state["trip"] = None
        end_ts = trip.get("off_ts") or time.time()
        moved_odo = trip.get("moved_odo_km")
        if trip.get("off_latest") and odo_end is not None and moved_odo is not None and odo_end - moved_odo > 2.0:
            # It drove on after the last movement seen, while HA was down: it ended some
            # time before HA came back. That is the best known end; the last movement
            # would give an impossible speed.
            end_ts = trip["off_latest"]
        if distance < min_km:
            # Ignition without driving (pre-climate, sitting in the car): still parked.
            _LOGGER.debug("%s: dropped %.2f km trip", self.car_id, distance)
            self._save()
            self._notify()
            return

        points = trip.get("points") or []
        pos = None if noted else self._position()
        if pos:
            lat, lon = pos[0], pos[1]
        elif end.get("lat") is not None:
            lat, lon = end["lat"], end["lon"]
        elif noted and points:
            lat, lon = points[-1][1], points[-1][2]
        else:
            lat, lon = None, None
        place, _ = self._place(lat, lon)
        if lat is not None and (not points or points[-1][1:] != [lat, lon]):
            points.append([round(end_ts), lat, lon])

        def _now_or_noted(read, key):
            value = None if noted else read()
            return value if value is not None else end.get(key)

        soc_end = rules.trip_soc_end(
            _now_or_noted(self._soc, "soc"), self._state.get("charge"), trip.get("off_ts")
        )
        range_end = _now_or_noted(self._range_km, "range_km")
        record = {
            "car": self.car_id,
            "start_ts": trip["start_ts"],
            "end_ts": end_ts,
            "odo_start_km": odo_start,
            "odo_end_km": odo_end,
            "distance_km": round(distance, 3),
            "soc_start": trip.get("soc_start"),
            "soc_end": soc_end,
            "range_start_km": trip.get("range_start_km"),
            "range_end_km": range_end,
            "start_lat": trip.get("start_lat"),
            "start_lon": trip.get("start_lon"),
            "end_lat": lat,
            "end_lon": lon,
            # Looked up again in case a zone changed during the trip.
            "start_place": self._place(trip["start_lat"], trip["start_lon"])[0]
            if trip.get("start_lat") is not None
            else trip.get("start_place"),
            "end_place": place,
            "park_hours": trip.get("park_hours"),
            "park_drain_hours": trip.get("park_drain_hours"),
            "park_soc_drop": trip.get("park_soc_drop"),
            "park_charged": trip.get("park_charged"),
            "points": points,
            "temp_c": trip.get("temp_c"),
        }
        # An earlier trip the database refused goes in first, so it isn't seen as missed driving.
        await self._async_retry_unsaved()
        if not any(kind == "trip" for kind, _ in self._state.get("unsaved") or []):
            # (With a trip still unsaved, its distance would look like missed driving.)
            await self._async_fill_gap(record)
        await self._async_write("trip", record)
        # A charge that started before the trip was closed belongs to this park.
        self._state["park"] = rules.new_park(
            record["end_ts"],
            soc_end,
            rules.charging_into_park(self._state.get("charge"), trip.get("off_ts")),
        )
        self._save()
        self._notify()

    async def _async_write(self, kind: str, record: dict[str, Any]) -> None:
        """Save a finished trip or charge. If the database refuses it, keep it in the
        saved state and try again later, rather than losing it."""
        add = self.db.add_trip if kind == "trip" else self.db.add_charge
        try:
            await self.hass.async_add_executor_job(add, record)
        except sqlite3.Error:
            _LOGGER.exception(
                "%s: couldn't save a %s; trying again in %d min", self.car_id, kind, WRITE_RETRY_MINUTES
            )
            self._state.setdefault("unsaved", []).append([kind, record])
            self._schedule_write_retry(WRITE_RETRY_MINUTES * 60)

    async def _async_retry_unsaved(self) -> None:
        pending = self._state.get("unsaved")
        if not pending:
            return
        self._state["unsaved"] = []
        for kind, record in pending:
            await self._async_write(kind, record)  # back on the list if it fails again
        if not self._state["unsaved"]:
            _LOGGER.info("%s: saved %d record(s) the database refused earlier", self.car_id, len(pending))
        self._save()
        self._notify()

    @callback
    def _schedule_write_retry(self, delay: float) -> None:
        if self._retry_timer:
            self._retry_timer()

        @callback
        def _fire(_now) -> None:
            self._retry_timer = None
            self.hass.async_create_task(self._async_retry_unsaved())

        self._retry_timer = async_call_later(self.hass, timedelta(seconds=delay), _fire)

    async def _async_fill_gap(self, record: dict[str, Any]) -> None:
        """Log driving the odometer shows since the last trip as a missed trip.

        Happens when Home Assistant, or the car's connection, was down for a drive.
        """
        try:
            last = await self.hass.async_add_executor_job(self.db.raw_trips, self.car_id, 0, 1)
            prev = last[0] if last else None
            deleted = await self.hass.async_add_executor_job(self.db.deleted_spans, self.car_id)
            km = gaps.missed_km(prev, record, gaps.gap_min_km(self.conf), deleted)
            if km is None:
                return
            lo, hi = await gaps.async_window(self.hass, self.conf, prev, record["start_ts"], record["odo_start_km"])
            await self.hass.async_add_executor_job(
                self.db.add_trip, gaps.missed_trip(self, prev, record, lo, hi)
            )
        except Exception:  # noqa: BLE001 - never lose the trip itself over this
            _LOGGER.exception("%s: couldn't log the missed driving before this trip", self.car_id)
            return
        _LOGGER.warning("%s: %.1f km driven while not watched; logged as a missed trip", self.car_id, km)
        # The park before this trip began when the missed driving ended, at an unknown time.
        for key in ("park_hours", "park_drain_hours", "park_soc_drop"):
            record[key] = None
        record["park_charged"] = False

    # ----- charging -------------------------------------------------------------------

    @callback
    def _on_charging(self, new: State | None) -> None:
        charge = self._state.get("charge")
        if new is None or new.state in UNKNOWN_STATES:
            if charge and "off_ts" not in charge and "lost_ts" not in charge:
                # Out of sight: if it is "off" when seen again, it stopped about now.
                charge["lost_ts"] = time.time()
                self._save()
            return
        if new.state == "on":
            if self._charge_end_timer:
                self._charge_end_timer()
                self._charge_end_timer = None
            if not charge:
                self._start_charge()
            elif "off_ts" in charge:
                self._resume_charge(charge)
            else:
                charge.pop("lost_ts", None)  # charging all along
        elif charge:
            if "off_ts" not in charge:
                # When it really stopped: now, or when it was last seen running if the
                # sensor was unavailable meanwhile (that time wasn't charging).
                charge["off_ts"] = rules.last_seen(charge) if "lost_ts" in charge else time.time()
                charge.pop("lost_ts", None)
            # No power flows while stopped (in case charging resumes within the gap).
            rules.add_power_sample(charge, charge["off_ts"], 0.0, self._price())
            self._save()
            self._schedule_charge_end(max(0.0, charge["off_ts"] + CHARGE_GAP_MINUTES * 60 - time.time()))

    @callback
    def _resume_charge(self, charge: dict[str, Any]) -> None:
        """Charging again within the gap after a pause: the same charge."""
        charge.pop("off_ts", None)
        charge.pop("lost_ts", None)
        charge.pop("soc_end", None)  # charging again, so it ends later
        if self.conf.get(CONF_CHARGE_POWER):
            # Power flows again at the current reading, which may not change (and so
            # send no event) after the pause.
            power = _kw(self.hass.states.get(self.conf[CONF_CHARGE_POWER]))
            rules.add_power_sample(charge, time.time(), power or 0.0, self._price())
        self._save()

    async def _async_end_then_start_charge(self) -> None:
        """Charging again after the gap had passed while Home Assistant was down: the
        paused charge is over, and this is a new one."""
        await self._async_end_charge()
        if self._state.get("charge") is None:
            self._start_charge()

    @callback
    def _start_charge(self) -> None:
        pos = self._position()
        place, _ = self._place(pos[0], pos[1]) if pos else (None, None)
        self._state["charge"] = {
            "start_ts": time.time(),
            "soc_start": self._soc(),
            "place": place,
            "lat": pos[0] if pos else None,
            "lon": pos[1] if pos else None,
            "at_home": self._at_home(),
            "kwh_meter": 0.0,
            "cost": 0.0,
            "priced_kwh": 0.0,
            "priced_kwh_power": 0.0,
            "max_power_kw": 0.0,
        }
        if plug := self._state.get("plug"):
            self._state["charge"]["connector"] = plug["kind"]
            self._state["charge"]["plugged_ts"] = plug.get("ts")
            self._state["charge"]["both_plugs"] = plug.get("both", False)
        # Start the power integration with the current reading, if any.
        if self.conf.get(CONF_CHARGE_POWER):
            power = _kw(self.hass.states.get(self.conf[CONF_CHARGE_POWER]))
            rules.add_power_sample(self._state["charge"], time.time(), power or 0.0, self._price())
            # A steady session may send no further reading: this one counts for the peak.
            self._state["charge"]["max_power_kw"] = max(power or 0.0, 0.0)
        park = self._state.setdefault("park", self._park_snapshot())
        park["charged"] = True
        self._save()
        self._notify()

    @callback
    def _schedule_charge_end(self, delay: float) -> None:
        if self._charge_end_timer:
            self._charge_end_timer()

        @callback
        def _fire(_now) -> None:
            self._charge_end_timer = None
            self.hass.async_create_task(self._async_end_charge())

        self._charge_end_timer = async_call_later(
            self.hass, timedelta(seconds=delay), _fire
        )

    async def _async_end_charge(self) -> None:
        charge = self._state.get("charge")
        if charge is None:
            return
        self._state["charge"] = None
        # Saved when a trip began before the charge was closed (see _start_trip).
        soc_end = charge["soc_end"] if charge.get("soc_end") is not None else self._soc()
        soc_start = charge.get("soc_start")
        cap = self.conf.get(CONF_CAPACITY) or 0
        kwh_car = (
            round((soc_end - soc_start) / 100 * cap, 2)
            if soc_end is not None and soc_start is not None and cap
            else None
        )
        meter = charge.get("kwh_meter") or 0.0
        # Close the power integration at the moment charging stopped.
        rules.add_power_sample(charge, charge.get("off_ts") or time.time(), 0.0, None)
        kwh_power = (charge.get("kwh_power") or 0.0) if charge.get("at_home") else 0.0
        if meter <= 0 and kwh_power <= 0 and (kwh_car is None or kwh_car <= 0):
            self._save()
            self._notify()
            return  # nothing was actually added
        cost, basis = rules.charge_cost(charge, bool(self.conf.get(CONF_PRICE)))
        connector = charge.get("connector")
        if charge.get("both_plugs"):
            # Go by the power: more than a home charger can give is DC. No reading, no guess.
            peak = charge.get("max_power_kw")
            connector = ("DC" if peak >= rules.MAX_HOME_KW else "AC") if peak else None
        record = {
            "car": self.car_id,
            "start_ts": charge["start_ts"],
            "end_ts": charge.get("off_ts") or charge.get("last_ts") or time.time(),
            "soc_start": soc_start,
            "soc_end": soc_end,
            "kwh_car": kwh_car,
            "kwh_meter": round(meter, 3) if meter > 0 else None,
            "kwh_power": round(kwh_power, 3) if kwh_power > 0 else None,
            "cost": cost,
            "cost_basis": basis,
            "max_power_kw": charge.get("max_power_kw") or None,
            "place": self._place(charge["lat"], charge["lon"])[0]
            if charge.get("lat") is not None and charge.get("lon") is not None
            else charge.get("place"),
            "at_home": charge.get("at_home"),
            "lat": charge.get("lat"),
            "lon": charge.get("lon"),
            "connector": connector,
            "plugged_ts": charge.get("plugged_ts"),
            "unplugged_ts": charge.get("unplugged_ts"),
        }
        await self._async_write("charge", record)
        # Mercedes may already list this session (it is read hourly, so usually later).
        self._check_mb_session()
        # Same park, now charged; drain is measured from the end of the charge.
        self._state["park"] = rules.after_charge(self._state.get("park"), record["end_ts"], soc_end)
        self._save()
        self._notify()

    # ----- Mercedes' price for public charges -------------------------------------------

    def _find_mb_session(self) -> str | None:
        """mbapi2020's Last charging session sensor (0.46+) on the same car as the odometer.
        It only exists on a Mercedes account that has charging history."""
        reg = er.async_get(self.hass)
        odo = reg.async_get(self.conf[CONF_ODOMETER])
        if not (odo and odo.platform == "mbapi2020" and "_" in odo.unique_id):
            return None
        vin = odo.unique_id.partition("_")[0]
        return reg.async_get_entity_id("sensor", "mbapi2020", slugify(f"{vin}_{MB_SESSION_SUFFIX}"))

    @callback
    def _on_mb_session(self, event: Event[EventStateChangedData]) -> None:
        self._check_mb_session()

    @callback
    def _check_mb_session(self) -> None:
        """Mercedes lists a paid public session: put its price on the matching charge.
        Only public sessions in this car's currency; home charges keep the logbook's own
        cost, and a charge Mercedes doesn't list keeps working as before."""
        state = self.hass.states.get(self._mb_session) if self._mb_session else None
        sessions = mb_public_sessions(state, self.conf.get(CONF_CURRENCY) or self.hass.config.currency)
        if sessions:
            self.hass.async_create_task(self._async_mb_price(sessions))

    async def _async_mb_price(self, sessions: list[tuple[float, float, float, str | None]]) -> None:
        def save() -> int:
            return self.db.set_mercedes_sessions(self.car_id, sessions)

        try:
            changed = await self.hass.async_add_executor_job(save)
        except sqlite3.Error:
            _LOGGER.exception("%s: couldn't save Mercedes' price for a charge", self.car_id)
            return
        if changed:
            self._notify()

    # ----- plug -------------------------------------------------------------------------

    def _find_plugs(self) -> dict[str, str]:
        """The car's Charge Coupler AC/DC Status sensors: set in the config, or the
        mbapi2020 sensors on the same car as the odometer (mbapi2020 0.41+)."""
        found: dict[str, str] = {}
        reg = er.async_get(self.hass)
        odo = reg.async_get(self.conf[CONF_ODOMETER])
        vin = (
            odo.unique_id.partition("_")[0]
            if odo and odo.platform == "mbapi2020" and "_" in odo.unique_id
            else None
        )
        for conf_key, (kind, suffix) in PLUG_KEYS.items():
            entity_id = self.conf.get(conf_key) or (
                vin and reg.async_get_entity_id("sensor", "mbapi2020", f"{vin}_{suffix}")
            )
            if entity_id:
                found[entity_id] = kind
        return found

    @callback
    def _on_plug(self, entity_id: str, kind: str, new: State | None, resync: bool = False) -> None:
        """Cable in or out. After a restart (resync) the time it changed isn't known."""
        state = None if new is None else str(new.state)
        plug = self._state.get("plug")
        charge = self._state.get("charge")
        now = time.time()
        if state == PLUG_IN and not plug:
            plug = self._state["plug"] = {"kind": kind, "ts": None if resync else now, "seen": now}
            if charge:
                charge.setdefault("connector", kind)
                if not resync:
                    # The charge was seen first: the cable was in by the time it started.
                    charge.setdefault("plugged_ts", min(now, charge["start_ts"]))
            self._save()
        elif state == PLUG_IN and plug["kind"] != kind:
            # Some cars report both couplers connected, so neither says which it is.
            plug["both"] = True
            if charge:
                charge["both_plugs"] = True
            self._save()
        elif state in PLUG_OUT and plug and plug["kind"] == kind:
            self._state["plug"] = None
            if not resync:
                if charge:
                    charge["unplugged_ts"] = now
                else:
                    since = plug.get("ts") or plug.get("seen") or now
                    self.hass.async_create_task(self._async_unplugged(since, now))
            self._save()

    async def _async_unplugged(self, since: float, ts: float) -> None:
        if await self.hass.async_add_executor_job(self.db.set_unplugged, self.car_id, since, ts):
            self._notify()

    def _home_charge_power(self) -> float | None:
        """This car's charging power now, while it has a home charge running (else None)."""
        charge = self._state.get("charge")
        if charge is None or not charge.get("at_home"):
            return None
        if "off_ts" in charge:
            return 0.0  # stopped; the session closes shortly (a lone car keeps the meter's tail)
        if self.conf.get(CONF_CHARGE_POWER):
            return _kw(self.hass.states.get(self.conf[CONF_CHARGE_POWER])) or 0.0
        return 1.0  # no power sensor: counts as an equal share

    def _meter_share(self) -> float:
        """This car's share of a home meter step. Cars on the same meter that are both
        charging at home split it by their charging power, so nothing is counted twice."""
        mine = self._home_charge_power()
        if mine is None:
            return 0.0
        powers = [mine]
        meter = self.conf.get(CONF_CHARGER_ENERGY)
        for entry in self.hass.config_entries.async_loaded_entries(DOMAIN):
            other = entry.runtime_data
            if other is self or not isinstance(other, CarLogger) or other.conf.get(CONF_CHARGER_ENERGY) != meter:
                continue
            p = other._home_charge_power()
            if p is not None:
                powers.append(p)
        if len(powers) == 1:
            return 1.0
        total = sum(powers)
        return mine / total if total > 0 else 1.0 / len(powers)

    @callback
    def _on_meter(self, event: Event[EventStateChangedData]) -> None:
        charge = self._state.get("charge")
        if charge is None or not charge.get("at_home"):
            return
        new = _kwh(event.data["new_state"])
        if new is None:
            return  # unavailable: measure across it from the last good reading
        old = charge.get("meter_last")
        if old is None:
            old = _kwh(event.data["old_state"])
        now = time.time()
        step = rules.meter_step(old, new, now - (charge.get("meter_last_ts") or now))
        charge["meter_last"], charge["meter_last_ts"] = new, now
        step *= self._meter_share()
        if step <= 0:
            return
        price = None
        if self.conf.get(CONF_PRICE):
            price = _price_of(self.hass.states.get(self.conf[CONF_PRICE]))
        charge["kwh_meter"] = (charge.get("kwh_meter") or 0.0) + step
        if price is not None:
            charge["cost"] = (charge.get("cost") or 0.0) + step * price
            charge["priced_kwh"] = (charge.get("priced_kwh") or 0.0) + step
        charge["last_ts"] = time.time()
        self._save()

    @callback
    def _on_power(self, event: Event[EventStateChangedData]) -> None:
        charge = self._state.get("charge")
        power = _kw(event.data["new_state"])
        if charge is None or power is None or "off_ts" in charge:
            return
        if "lost_ts" in charge:
            if power <= 0:
                return  # stopped out of sight: the charging sensor's "off" ends it then
            charge.pop("lost_ts")  # power flowing, so it was charging all along
        if power > (charge.get("max_power_kw") or 0):
            charge["max_power_kw"] = power
        rules.add_power_sample(charge, time.time(), power, self._price())
        self._save()

    @callback
    def _on_price(self, event: Event[EventStateChangedData]) -> None:
        """Price changed mid-charge: start a new interval at the new price."""
        charge = self._state.get("charge")
        if charge is None or "off_ts" in charge or not charge.get("pw_last"):
            return
        rules.add_power_sample(charge, time.time(), None, _price_of(event.data["new_state"]))
        self._save()

    def _price(self) -> float | None:
        if not self.conf.get(CONF_PRICE):
            return None
        return _price_of(self.hass.states.get(self.conf[CONF_PRICE]))
