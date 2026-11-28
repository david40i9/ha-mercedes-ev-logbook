"""Random mixes of drives, quick stops, charges, restarts and sensors dropping out.

Each case plays a made-up day for the simulated car, from a fixed seed, then checks
what any day must give, however the events fell:

- every km the odometer went up is in exactly one trip (missed trips included),
  apart from jumps under 3 km, which are taken for rounding,
- no trip overlaps another, and none has an impossible speed,
- nothing is left open, set apart or unsaved,
- no charge ends lower than it started.

A failure prints the seed and the steps, with the time of each, so it can be replayed.
"""

from __future__ import annotations

import os
import random

import pytest
from homeassistant.util import dt as dt_util

from custom_components.mb_logbook.gaps import GAP_MIN_KM

from .conftest import AWAY, BASE_CONF, HOME, add_car, charges, set_car, trips

SPOTS = [HOME, AWAY, (52.05, -1.05), (52.15, -1.2), (51.95, -0.9)]
MAX_KMH = 250
# 15 days of each kind on every run. For a wider sweep: MBL_SEEDS=0-1000 pytest tests/test_scenarios.py
_lo, _, _hi = os.environ.get("MBL_SEEDS", "0-15").partition("-")
SEEDS = range(int(_lo), int(_hi))
READING_S = 120  # the longest the simulated car goes between readings while driving


class Day:
    def __init__(self, ha, advance, entry, rng: random.Random, ignition: bool) -> None:
        self.ha, self.advance, self.entry, self.rng, self.ignition = ha, advance, entry, rng, ignition
        self.odo, self.soc, self.pos = 1000, 80.0, HOME
        self.steps: list[str] = []

    def log(self, text: str) -> None:
        self.steps.append(f"{dt_util.utcnow():%d %H:%M:%S} {text}")

    def show(self) -> None:
        """Put every sensor back to the car's true values."""
        set_car(self.ha, odometer=self.odo, soc=round(self.soc), pos=self.pos)

    async def minutes(self, n: int) -> None:
        for _ in range(n):
            await self.advance(minutes=1)

    async def segment(self) -> None:
        # At most 60 km/h, and always within the stop time (3 min in the tests).
        mins = self.rng.choice([1, 2])
        await self.advance(minutes=mins)
        self.odo += self.rng.randint(1, mins)
        self.log(f"    odometer {self.odo}")
        self.soc -= 1
        self.pos = self.rng.choice([p for p in SPOTS if p != self.pos])
        set_car(self.ha, pos=self.pos)
        set_car(self.ha, odometer=self.odo, soc=round(self.soc))

    async def drive(self, allow_restart: bool = True) -> None:
        self.log("drive")
        if self.ignition:
            set_car(self.ha, ignition="4")
            await self.advance(minutes=1)
        for _ in range(self.rng.randint(2, 5)):
            r = self.rng.random()
            if r < 0.15:
                self.log("  odometer drops out for a minute")
                self.ha.states.async_set("sensor.car_odometer", "unavailable")
                await self.advance(minutes=1)
                self.odo += 1
                self.show()
            elif r < 0.25 and allow_restart:
                await self.restart(driving=True)
            await self.segment()
        if self.ignition:
            set_car(self.ha, ignition="0")
            if self.rng.random() < 0.2:
                self.log("  quick stop")
                await self.advance(minutes=1)
                set_car(self.ha, ignition="4")
                await self.segment()
                set_car(self.ha, ignition="0")
        await self.advance(minutes=1)

    async def restart(self, driving: bool = False) -> None:
        drive_while_down = self.rng.random() < 0.5
        drop = [e for e in ("sensor.car_odometer", "sensor.car_ignition", "device_tracker.car")
                if self.rng.random() < 0.5]
        self.log(f"  restart (driving={driving}, drove while down={drive_while_down}, unavailable={drop})")
        await self.ha.config_entries.async_unload(self.entry.entry_id)
        await self.ha.async_block_till_done()
        down = self.rng.randint(2, 90)
        await self.advance(minutes=down)
        if drive_while_down:
            if self.ignition and not driving:
                set_car(self.ha, ignition="4")
            self.odo += self.rng.randint(1, max(1, min(15, down // 2)))
            self.pos = self.rng.choice([p for p in SPOTS if p != self.pos])
            self.show()
            if self.ignition and not driving:
                set_car(self.ha, ignition="0")
        for entity_id in drop:
            if self.ignition or entity_id != "sensor.car_ignition":
                self.ha.states.async_set(entity_id, "unavailable")
        assert await self.ha.config_entries.async_setup(self.entry.entry_id)
        await self.ha.async_block_till_done()
        await self.minutes(self.rng.randint(0, 5))
        self.show()
        if self.ignition:
            set_car(self.ha, ignition="4" if driving else "0")

    async def park(self) -> None:
        hours = self.rng.choice([0, 0, 1, 3, 9])
        self.log(f"park {hours} h")
        await self.minutes(5)
        if hours:
            await self.advance(hours=hours)
        await self.minutes(3)

    async def charge(self) -> None:
        power = self.rng.choice([7, 150])
        sit_in_car = self.ignition and self.rng.random() < 0.3
        self.log(f"charge at {power} kW (sitting in the car={sit_in_car})")
        set_car(self.ha, charging="on", power=power)
        if sit_in_car:
            set_car(self.ha, ignition="4")
        await self.minutes(2)
        await self.advance(minutes=30)
        self.soc = min(100.0, self.soc + 20)
        set_car(self.ha, soc=round(self.soc), power=0, charging="off")
        await self.advance(minutes=1)
        if sit_in_car:
            await self.segment()
            set_car(self.ha, ignition="0")
            await self.advance(minutes=1)
        elif self.rng.random() < 0.5:
            self.log("  drives off before the charge closes")
            await self.drive(allow_restart=False)
        await self.minutes(12)


async def play(ha, advance, seed: int, ignition: bool):
    conf = BASE_CONF if ignition else {k: v for k, v in BASE_CONF.items() if k != "ignition_entity"}
    entry = await add_car(ha, conf)
    day = Day(ha, advance, entry, random.Random(seed), ignition)
    await day.drive(allow_restart=False)  # a first trip to measure later gaps from
    await day.park()
    for _ in range(day.rng.randint(4, 8)):
        action = day.rng.choice(["drive", "drive", "park", "restart", "charge"])
        if action == "restart":
            await day.restart()
        else:
            await getattr(day, action)()
    day.show()
    if ignition:
        set_car(ha, ignition="0")
    await day.minutes(35)  # anything still waiting gives up by now
    await day.drive(allow_restart=False)  # a last trip, so driving missed before it is counted
    await day.minutes(10)
    return entry, day


@pytest.mark.parametrize("ignition", [True, False], ids=["ignition", "movement"])
@pytest.mark.parametrize("seed", SEEDS)
async def test_random_day(ha, advance, seed, ignition):
    entry, day = await play(ha, advance, seed, ignition)
    steps = "\n".join(day.steps)
    rows = sorted(await trips(ha, entry), key=lambda t: (t["start_ts"], t["odo_start_km"]))
    state = entry.runtime_data._state

    assert state.get("trip") is None and not state.get("ending") and not state.get("unsaved"), steps
    assert rows and rows[0]["odo_start_km"] == 1000 and rows[-1]["odo_end_km"] == day.odo, steps
    for t in rows:
        assert t["distance_km"] == t["odo_end_km"] - t["odo_start_km"], f"trip {t['id']}\n{steps}"
    for a, b in zip(rows, rows[1:], strict=False):
        # Under GAP_MIN_KM a jump is taken for rounding or a late reading, not a drive.
        assert 0 <= b["odo_start_km"] - a["odo_end_km"] < GAP_MIN_KM, (
            f"{b['odo_start_km'] - a['odo_end_km']} km between trips {a['id']} and {b['id']}\n{steps}"
        )
    for a, b in zip(rows, rows[1:], strict=False):
        assert b["start_ts"] >= a["end_ts"] - 1, f"overlap: {a['id']} and {b['id']}\n{steps}"
    for t in rows:
        if t.get("gap"):
            continue  # a missed trip's times are only a window
        assert t["end_ts"] >= t["start_ts"], f"trip {t['id']} ends before it starts\n{steps}"
        # A trip starts at the first reading that shows it moving, so the driving up to
        # that reading (up to one reading interval, 2 min here) comes before its start.
        hours = (t["end_ts"] - t["start_ts"] + READING_S) / 3600
        assert t["distance_km"] / hours <= MAX_KMH, f"trip {t['id']}: {t['distance_km'] / hours:.0f} km/h\n{steps}"
    for c in await charges(ha, entry):
        if c["soc_start"] is not None and c["soc_end"] is not None:
            assert c["soc_end"] >= c["soc_start"], f"charge {c['id']} went down\n{steps}"
