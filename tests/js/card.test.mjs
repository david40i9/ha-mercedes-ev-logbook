// Behaviour tests for the dashboard card, run with `node --test tests/js/`.
// The card is plain JavaScript for the browser, so it is loaded here with just
// enough of a fake page around it; nothing is drawn.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const CARD = new URL("../../custom_components/mb_logbook/frontend/mb-logbook-card.js", import.meta.url);

function loadCard() {
  const saved = [];
  const fakeRoot = { innerHTML: "", querySelectorAll: () => [], querySelector: () => null, getElementById: () => null };
  const ctx = {
    console: { ...console, info: () => {} },
    setTimeout,
    Promise,
    Date,
    Intl,
    Map,
    Set,
    Blob,
    URL: { createObjectURL: (blob) => (saved.push(blob), "blob:x"), revokeObjectURL: () => {} },
    HTMLElement: class {
      attachShadow() {
        this.shadowRoot = fakeRoot;
      }
    },
    customElements: { define() {}, get() {} },
    document: { createElement: () => ({ click() {}, remove() {} }), body: { appendChild() {} } },
  };
  ctx.window = ctx;
  ctx.window.customCards = [];
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(CARD, "utf8") + "\nthis.Card = MBLogbookCard;", ctx);
  const card = new ctx.Card();
  card.setConfig({});
  card._render = () => {};
  card._showMap = () => {};
  card._toast = () => {};
  return { card, saved };
}

const trip = (id, label, km, day) => ({
  id, label, distance_km: km, start_ts: Date.UTC(2026, 10, day, 9) / 1000, end_ts: Date.UTC(2026, 10, day, 10) / 1000,
  start_place: "Home", end_place: label === "=Business" ? "=HYPERLINK()" : "Office",
  odo_start_km: 1000, odo_end_km: 1000 + km, soc_start: 80, soc_end: 70,
});

test("a slower earlier load never replaces the period picked after it", async () => {
  const { card } = loadCard();
  card._car = { entry_id: "e1", name: "Car", unit: "km" };
  const wait = (ms, value) => new Promise((r) => setTimeout(() => r(value), ms));
  let period = "year";
  card._hass = {
    callWS: (m) => {
      if (m.type === "mb_logbook/trips") return period === "year" ? wait(60, [trip(1, "Business", 5, 1)]) : wait(5, [trip(2, "Business", 7, 2)]);
      return wait(1, m.type === "mb_logbook/rates" ? { locations: [], rates: [] } : []);
    },
  };
  card._period = "year";
  const first = card._load();
  period = card._period = "week";
  const second = card._load();
  await Promise.all([first, second]);
  assert.deepEqual(card._trips.map((t) => t.id), [2]);
});

test("the trips CSV has only the filtered trips, oldest first, in miles, formulas defused", async () => {
  const { card, saved } = loadCard();
  card._hass = { locale: { language: "en-GB" } };
  card._car = { entry_id: "e1", name: "Car", unit: "mi" };
  card._trips = [trip(1, "Business", 16.09344, 3), trip(2, "Personal", 50, 2), trip(3, "Business", 8.04672, 1)];
  card._labelFilter = "Business";
  card._exportCsv();
  const text = (await saved[0].text()).replace(/^﻿/, "");
  const lines = text.split("\r\n");
  assert.equal(lines.length, 3);
  assert.match(lines[0], /"Distance \(mi\)"/);
  const cells = lines.slice(1).map((l) => l.split(",").map((c) => c.replace(/^"|"$/g, "")));
  assert.deepEqual(cells.map((c) => c[5]), ["5.0", "10.0"]);
  assert.deepEqual(cells.map((c) => c[8]), ["Business", "Business"]);

  card._trips = [trip(4, "=Business", 10, 4)];
  card._labelFilter = "all";
  card._exportCsv();
  const row = (await saved[1].text()).split("\r\n")[1];
  assert.match(row, /"'=HYPERLINK\(\)"/);
  assert.match(row, /"'=Business"/);

  // A leading minus is a formula too, unless the cell is just a negative number.
  card._trips = [{ ...trip(5, "Business", 10, 5), start_place: "-1+HYPERLINK()", soc_start: -3.5 }];
  card._exportCsv();
  const row2 = (await saved[2].text()).split("\r\n")[1];
  assert.match(row2, /"'-1\+HYPERLINK\(\)"/);
  assert.match(row2, /"-3\.5"/);
});

test("odometer readings show as precise as the car gave them, start and end", async () => {
  const { card, saved } = loadCard();
  card._hass = { locale: { language: "en-GB" } };
  card._car = { entry_id: "e1", name: "Car", unit: "mi" };
  // Whole miles, as most cars report them, stay whole after the km round trip.
  assert.equal(card._odo(12340 * 1.609344), "12340");
  // A car that reports tenths keeps its decimal.
  assert.equal(card._odo(12340.4 * 1.609344), "12340.4");
  assert.equal(card._odo(null), "");
  card._car.unit = "km";
  assert.equal(card._odo(20512.3), "20512.3");
  assert.equal(card._odo(20512), "20512");

  card._trips = [{ ...trip(1, "Business", 12.5, 3), odo_start_km: 20500, odo_end_km: 20512.5 }];
  card._labelFilter = "all";
  card._exportCsv();
  const cells = (await saved[0].text()).split("\r\n")[1].split(",").map((c) => c.replace(/^"|"$/g, ""));
  assert.deepEqual(cells.slice(5, 8), ["12.5", "20500", "20512.5"]);
});

test("the labelling tip shows until a trip has a label or it is closed", () => {
  const { card } = loadCard();
  card._hass = { user: { is_admin: true }, locale: { language: "en-GB" } };
  card._car = { entry_id: "e1", name: "Car", unit: "km" };
  card._labels = ["Business", "Personal", "Commute"];
  card._trips = [{ ...trip(1, null, 5, 1) }];
  assert.match(card._labelTip(), /Business, Personal or Commute/);
  assert.match(card._labelCell(card._trips[0]), />Add label</);
  card._trips = [{ ...trip(1, "Business", 5, 1) }];
  assert.equal(card._labelTip(), "");
  card._trips = [{ ...trip(1, null, 5, 1) }];
  card._hass.user.is_admin = false;
  assert.equal(card._labelTip(), "");
});

test("a route that arrives after another trip was opened is not drawn on it", async () => {
  const { card } = loadCard();
  const box = { style: {}, innerHTML: "" };
  card.shadowRoot = { getElementById: (id) => (id === "mapbox" ? box : null) };
  card._trips = [trip(1, "Business", 5, 1), trip(2, "Business", 7, 2)];
  let release;
  card._hass = { callWS: () => new Promise((r) => (release = r)) };
  const drawn = [];
  card._drawMap = (opts) => drawn.push(opts);
  card._slot = () => 0;
  card._open = 1;
  const showing = card.constructor.prototype._showMap.call(card, 1);
  card._open = 2; // trip 2 opened before trip 1's route arrived
  release([[0, 52, -1], [1, 52.1, -1.1]]);
  await showing;
  assert.equal(drawn.length, 0);
});

test("naming a stop starts the circle on that stop, even before its route loads", async () => {
  const { card } = loadCard();
  card.shadowRoot = { getElementById: () => null };
  const t = { ...trip(1, "Business", 5, 1), start_lat: 51.5, start_lon: -0.12, end_lat: 52.52, end_lon: -0.1 };
  const e = card._stopEdit(t, "start");
  assert.deepEqual([e.lat, e.lon, e.radius], [51.5, -0.12, 100]);
  assert.equal(card._stopEdit({ ...t, end_lat: null }, "end"), null);
});

test("a failed load keeps the trips on screen with the period they belong to", async () => {
  const { card } = loadCard();
  card._car = { entry_id: "e1", name: "Car", unit: "km" };
  const toasts = [];
  card._toast = (m) => toasts.push(m);
  card._hass = { callWS: async (m) => (m.type === "mb_logbook/rates" ? { locations: [], rates: [] } : []) };
  await card._load();
  const shown = card._shownLabel();
  card._hass = { callWS: async () => Promise.reject(new Error("offline")) };
  card._offset = 1; // "Previous" pressed
  await card._load();
  assert.equal(card._offset, 0);
  assert.equal(card._shownLabel(), shown);
  assert.ok(!card._error);
  assert.match(toasts[0], /offline/);
});

test("a first load that fails offers to try again", async () => {
  const { card } = loadCard();
  card._car = { entry_id: "e1", name: "Car", unit: "km" };
  card._hass = { callWS: async () => Promise.reject(new Error("offline")) };
  await card._load();
  assert.match(card._error, /offline/);
  assert.equal(typeof card._retry, "function");
});

test("the card reloads when a trip ends or the period moves on, unless in the middle of something", () => {
  const { card } = loadCard();
  const loads = [];
  card._load = (keep) => loads.push(keep);
  card.shadowRoot = { querySelector: () => null, activeElement: null };
  card._car = { trip_entity: "binary_sensor.trip", charge_entity: "binary_sensor.charge" };
  const states = { "binary_sensor.trip": { state: "on" }, "binary_sensor.charge": { state: "off" } };
  card._hass = { states };
  const { start } = card._range();
  card._shown = { start };
  card._live = card._liveKey();
  card._watch();
  assert.equal(loads.length, 0); // nothing changed
  states["binary_sensor.trip"] = { state: "off" };
  card._watch();
  assert.deepEqual(loads, [true]); // the trip ended
  assert.equal(card._car.trip_active, false);
  card._shown = { start: start - 86400 }; // loaded yesterday
  card._naming = { kind: "trip", id: 1 };
  card._watch();
  assert.equal(loads.length, 1); // naming a place: not now
  card._naming = null;
  card._watch();
  assert.equal(loads.length, 2);
});

test("the week heading has seven days when the clocks go forward", () => {
  process.env.TZ = "Europe/London";
  const { card } = loadCard();
  card._period = "week";
  const RealDate = Date;
  // Thursday 26 March 2026, in the week the clocks went forward (29 March).
  card._offset = Math.round((RealDate.now() - new RealDate(2026, 2, 26).getTime()) / (7 * 86400000));
  const { start, label } = card._range();
  const monday = new RealDate(start * 1000);
  if (monday.getFullYear() === 2026 && monday.getMonth() === 2 && monday.getDate() === 23) assert.match(label, /^23–.*29/);
  delete process.env.TZ;
});
