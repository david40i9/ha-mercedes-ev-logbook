"""Park and battery rules shared by the live logger and the history importer.

A park runs from the end of one trip to the start of the next.

- ``park_hours`` is the whole park.
- If the car charged during the park, the park is marked charged, and idle
  drain is measured only from the end of the (last) charge:
  ``park_drain_hours`` and ``park_soc_drop`` cover that part.
- A rise of 2% or more with no recorded charge can only be an unrecorded
  charge; the park is marked charged and no drain is measured for it.

Park state: {"ts": park start, "drain_ts": drain baseline time,
             "soc": drain baseline %, "charged": bool}
"""

from __future__ import annotations

from typing import Any

from .const import MAX_METER_STEP_KWH

# The most a home charger delivers (22 kW three-phase), with headroom.
MAX_HOME_KW = 25.0


def new_park(ts: float, soc: float | None, charging: bool) -> dict[str, Any]:
    """Park starting when a trip ends (charging if a charge already began)."""
    return {"ts": ts, "drain_ts": ts, "soc": soc, "charged": charging}


def charging_into_park(charge: dict[str, Any] | None, off_ts: float | None) -> bool:
    """Did this charge start after the trip ended (plugged in on arrival)?

    A session that started earlier is left over from before the drive (it is
    only closed after a gap), so it doesn't belong to the new park.
    """
    if not charge:
        return False
    return off_ts is None or charge.get("start_ts", 0) >= off_ts - 120


def after_charge(park: dict[str, Any] | None, ts: float, soc: float | None) -> dict[str, Any]:
    """A charge ended: keep the park, restart the drain baseline from here."""
    if park and park.get("ts") and ts < park["ts"]:
        return park  # it finished before this park began: it belonged to the last one
    park = dict(park or new_park(ts, soc, True))
    park["charged"] = True
    park["drain_ts"] = ts
    park["soc"] = soc
    return park


def park_fields(park: dict[str, Any] | None, now: float, soc: float | None) -> dict[str, Any]:
    """Fields recorded on the trip that ends this park."""
    park = park or {}
    ts = park.get("ts")
    drain_ts = park.get("drain_ts") or ts
    base = park.get("soc")
    charged = bool(park.get("charged"))
    drop = round(base - soc, 1) if base is not None and soc is not None else None
    if drop is not None and drop <= -2:
        # Battery went up without a recorded charge (or after one): unmeasurable.
        charged = True
        drop = None
    return {
        "park_hours": round((now - ts) / 3600, 2) if ts else None,
        "park_drain_hours": round((now - drain_ts) / 3600, 2) if drain_ts else None,
        "park_soc_drop": drop,
        "park_charged": charged,
    }


def add_power_sample(
    charge: dict[str, Any], ts: float, power_kw: float | None, price: float | None
) -> None:
    """Integrate the car's charging power into energy and cost.

    Used when there's no home charger meter: each interval is costed at the
    price in force during it. The car only reports power when it changes, so a
    steady charge has long intervals; a gap is capped at 6 h so a stale reading
    can't run away.
    """
    last = charge.get("pw_last")
    if last:
        dt_h = min(max(ts - last[0], 0.0), 6 * 3600) / 3600
        kwh = (last[1] or 0.0) * dt_h
        charge["kwh_power"] = (charge.get("kwh_power") or 0.0) + kwh
        if last[2] is not None:
            charge["cost_power"] = (charge.get("cost_power") or 0.0) + kwh * last[2]
            charge["priced_kwh_power"] = (charge.get("priced_kwh_power") or 0.0) + kwh
    charge["pw_last"] = [ts, power_kw if power_kw is not None else (last[1] if last else 0.0), price]


def last_seen(charge: dict[str, Any]) -> float:
    """The last moment a charge was seen running, for one that stopped out of sight
    (sensors unavailable, or Home Assistant down): the later of when the charging
    sensor was lost, the last meter step and the last power reading."""
    pw = charge.get("pw_last")
    return max(charge.get("lost_ts") or 0, charge.get("last_ts") or 0, pw[0] if pw else 0) or charge["start_ts"]


def meter_step(old: float | None, new: float, elapsed_s: float) -> float:
    """kWh a total-energy meter added since its last good reading (0 for a glitch).

    A drop means the meter reset or glitched; a jump bigger than a home charger
    could deliver in the time since the last good reading is a glitch too. The
    caller rebases on the new reading either way.
    """
    if old is None:
        return 0.0
    step = new - old
    allowed = MAX_METER_STEP_KWH + MAX_HOME_KW * max(elapsed_s, 0.0) / 3600
    return step if 0 < step <= allowed else 0.0


def charge_cost(charge: dict[str, Any], has_price: bool) -> tuple[float | None, str | None]:
    """(cost, basis) for a finished session at the live price sensor: home meter first,
    else charging power. Without a price sensor there is no live cost (None), and the
    charge is costed at its place's rate from the Charging tab instead."""
    if not has_price:
        return None, None
    meter = charge.get("kwh_meter") or 0.0
    if meter > 0:
        cost = _whole_session(charge.get("cost") or 0.0, meter, charge.get("priced_kwh"), "priced_kwh" in charge)
        return (None, None) if cost is None else (cost, "meter")
    power = charge.get("kwh_power") or 0.0
    if charge.get("at_home") and power > 0:
        cost = _whole_session(
            charge.get("cost_power") or 0.0, power, charge.get("priced_kwh_power"), "priced_kwh_power" in charge
        )
        return (None, None) if cost is None else (cost, "power")
    return None, None


def _whole_session(cost: float, kwh: float, priced: float | None, counted: bool) -> float | None:
    """The cost of all ``kwh`` when only ``priced`` of them had a price reading: the
    rest is costed at the average price seen. None when no kWh had a price (then the
    place's rate is used). Sessions saved before the priced kWh were counted are
    taken as fully priced."""
    if not counted:
        return round(cost, 4)
    if not priced:
        return None
    return round(cost * kwh / priced if priced < kwh else cost, 4)


def trip_soc_end(
    soc_now: float | None, charge: dict[str, Any] | None, off_ts: float | None
) -> float | None:
    """Battery at the end of a trip.

    If charging began before the trip was closed, the current reading already
    includes charge; the level when charging began is the trip's end level.
    """
    if charging_into_park(charge, off_ts) and charge.get("soc_start") is not None:
        return charge["soc_start"]
    return soc_now
