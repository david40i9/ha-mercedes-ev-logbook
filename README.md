<p align="center">
  <img src="https://raw.githubusercontent.com/david40i9/ha-mercedes-ev-logbook/main/custom_components/mb_logbook/brand/icon@2x.png" width="112" alt="">
</p>

<h1 align="center">Mercedes EV Logbook</h1>

<p align="center">
  A permanent trip, mileage, charging and battery logbook for Mercedes-Benz electric cars in Home Assistant.
</p>

<!-- ha-marketplace:exclude-start -->
<p align="center">
  <a href="https://github.com/david40i9/ha-mercedes-ev-logbook/releases"><img src="https://img.shields.io/github/v/release/david40i9/ha-mercedes-ev-logbook?style=flat-square&label=release" alt="release"></a>
  <a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=david40i9&repository=ha-mercedes-ev-logbook&category=integration"><img src="https://img.shields.io/badge/HACS-default-41BDF5?style=flat-square" alt="HACS default"></a>
  <a href="https://github.com/david40i9/ha-mercedes-ev-logbook/actions/workflows/validate.yml"><img src="https://img.shields.io/github/actions/workflow/status/david40i9/ha-mercedes-ev-logbook/validate.yml?style=flat-square&label=validation" alt="validation"></a>
  <img src="https://img.shields.io/badge/Home%20Assistant-2026.3%2B-18BCF2?style=flat-square" alt="Home Assistant 2026.3+">
  <a href="https://github.com/david40i9/ha-mercedes-ev-logbook/blob/main/LICENSE"><img src="https://img.shields.io/badge/licence-MIT-97CA00?style=flat-square" alt="MIT licence"></a>
</p>
<!-- ha-marketplace:exclude-end -->

<p align="center">
  Built on <a href="https://github.com/ReneNulschDE/mbapi2020">MercedesME 2020 (mbapi2020)</a> by <a href="https://github.com/ReneNulschDE">@ReneNulschDE</a>. Thank you, René!
</p>

Every drive, park and charge of your EQA, EQB, EQE, EQS, EQV, electric CLA or other Mercedes EV, kept in Home Assistant for as long as you like: where you went, how far, how much battery and energy it took, what the car lost while parked, and what each charge cost. Label trips Business, Commute or Personal and export them for mileage claims.

It reads your car from René's integration and never talks to Mercedes itself. Everything stays on your Home Assistant.

<p align="center">
  <img src="https://raw.githubusercontent.com/david40i9/ha-mercedes-ev-logbook/main/docs/images/overview.png" alt="The Mercedes EV Logbook overview page: Business distance first, then monthly figures, mileage by label, and charts">
</p>

> *Screenshots use made-up demo data.*

## Highlights

| | |
|---|---|
| 🚗 **Trips** | Start and end, distance, battery used, kWh, efficiency, outside temperature and the route on a map |
| 🅿️ **Parked drain** | What the car lost between trips, and an idle-drain sensor in % per day |
| ⚡ **Charging** | Every session with kWh, peak power and cost, from your own rates per place (with an optional off-peak window) or a live price sensor; rate history keeps old costs right |
| 🏷️ **Mileage claims** | Business / Commute / Personal labels, a default label per place, column filters, mileage by label and CSV export |
| 📍 **Your own places** | Name any stop with a draggable, resizable circle; the name reaches back through all your history |
| 🔥 **Where you go** | Every route, and a heat map of every stop, for any month, 3 months, year or all time |
| 🔋 **Battery health** | The range the car predicts at 100%, month by month |
| 🌡️ **Efficiency vs temperature** | How much winter really costs you, from Home Assistant's own weather |
| 🕘 **Your past trips too** | On install it rebuilds earlier trips and charges from Home Assistant's history |
| 🛠️ **Fix the odd bad trip** | Split, merge or delete |
| 🚙🚙 **Several cars** | Add each car; the card and page switch between them |

## Screenshots

**On a phone:** the Overview leads with Business distance, trips read as a timeline under day headings in each label's colour, and every charge shows how far the battery filled.

<img src="https://raw.githubusercontent.com/david40i9/ha-mercedes-ev-logbook/main/docs/images/phone.png" alt="Overview, Trips and Charging on a phone">

**Trips:** labels (picked or automatic from the place), charges shown between trips, sortable columns and CSV export.

<img src="https://raw.githubusercontent.com/david40i9/ha-mercedes-ev-logbook/main/docs/images/trips.png" alt="Trips tab">

**Naming a place:** click *unnamed · name it* on any stop. Drag the pin and the circle's edge to fit the spot, type a name or press **Suggest names** for nearby shops and venues (from OpenStreetMap, only when you press it), and every past and future trip there takes the name.

<img src="https://raw.githubusercontent.com/david40i9/ha-mercedes-ev-logbook/main/docs/images/name-place.png" alt="Naming a place: map with a resizable circle and suggested business names">

**Where you go:** the routes you drove and a heat map of every stop, side by side, for any month, 3 months, year or all time (step back with the arrows). Places you visit most glow hottest.

<img src="https://raw.githubusercontent.com/david40i9/ha-mercedes-ev-logbook/main/docs/images/heatmap.png" alt="Heat map of stops on the overview page (demo data)">

**Charging:** sessions with a battery bar, AC or DC, energy, peak power and cost, and charging rates per place (here Home with an off-peak window) with their history.

<img src="https://raw.githubusercontent.com/david40i9/ha-mercedes-ev-logbook/main/docs/images/charging.png" alt="Charging tab">

**Places:** stops that still need a name (the Places tab shows how many; **Ignore** one that doesn't need a name, and put it back from *Ignored places*), then named places and Home Assistant zones in one table, each with its default trip label. Open **Map** to drag a place's pin or resize its circle.

<img src="https://raw.githubusercontent.com/david40i9/ha-mercedes-ev-logbook/main/docs/images/places.png" alt="Places tab">

## Install

**Home Assistant 2026.11 and later:** go to **Settings → Marketplace**, search for **Mercedes EV Logbook** and select **Install**. Its setup opens straight away (no restart needed for a first install): pick your car.

<!-- ha-marketplace:exclude-start -->
[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=david40i9&repository=ha-mercedes-ev-logbook&category=integration)

**Home Assistant 2026.3 to 2026.10, with HACS:**

1. In **HACS**, search for **Mercedes EV Logbook** (or use the button above).
2. Select **Download**, then restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Mercedes EV Logbook** ([open it](https://my.home-assistant.io/redirect/config_flow_start/?domain=mb_logbook)) and pick your car.

<details>
<summary>Manual install</summary>

Download `mb_logbook.zip` from the latest [release](https://github.com/david40i9/ha-mercedes-ev-logbook/releases), unzip it into `config/custom_components/mb_logbook` and restart Home Assistant.
</details>
<!-- ha-marketplace:exclude-end -->

The **Mercedes EV Logbook** page appears in the sidebar, and the card is registered for your dashboards automatically.

## Setup

Pick the car from the Mercedes integration and its sensors are filled in for you, along with the **usable battery capacity** for its model (check it: capacities changed between model years):

| Model | Usable kWh (approx.) |
|---|---|
| EQA / EQB | 66.5 |
| CLA (electric) | 85 |
| EQC | 80 |
| EQE saloon / SUV | 89 – 90.6 |
| EQS saloon / SUV | 107.8 – 108.4 |
| EQV | 90 |

Check your model year's spec sheet; capacities changed between versions. Choose the **currency** for charging costs (it starts as Home Assistant's). Everything can be changed later with **Configure**.

### What it uses

| | Needed? | What it adds |
|---|---|---|
| Odometer, battery %, GPS tracker | **Yes** | Trips, distance, energy and routes |
| Ignition state | Optional | The most precise trip start and end (otherwise trips are detected from the car moving) |
| Trip distance counter | Optional | 0.1-mile/km trip distances when the odometer only reports whole units |
| Charging active, charging power | Optional | Charging sessions, peak power, and home kWh when there is no charger meter |
| Electricity price sensor | Optional | Live price for home charges (per kWh or MWh, pounds, pence, euros, cents, öre…; converted automatically). Without one, home charges use the rates you set in the Charging tab |
| Home charger energy meter | Optional | The most accurate home energy, losses included (any total-kWh sensor: Zappi, Wallbox, Ohme, smart plug, CT clamp…). Without one, home kWh comes from the car's charging power over the session, else its battery % |
| Charge Coupler AC/DC Status | Automatic | AC or DC, and when the cable was plugged in and taken out, for each charge. Found by itself on mbapi2020 0.41 or later, for cars that report it |
| Last charging session (mbapi2020) | Automatic | The real price and station name for public charges paid through Mercedes me Charge. Found by itself on mbapi2020 0.46 or later, only on a Mercedes account that has charging history. See [Prices from Mercedes](#prices-from-mercedes-for-public-charges) |
| Outside temperature | Optional | Defaults to Home Assistant's weather for your home; or pick any temperature sensor |

Any car that provides these entities works, not only Mercedes. Pick them yourself in the setup form.

## Using it

**Sidebar page.** *Overview* leads with Business distance for the month and the tax year, and how much is not yet sent to expenses; then shows this month against last; mileage by label for any week, month, 3 months or year; 12-month charts of distance, energy, charging cost and efficiency; battery health; efficiency against outside temperature; this month's routes; your most-visited places; and a heat map of where you go. *Logbook* is the full card for the selected car.

**Trips.** Click a trip to see its route. Choose a label from the dropdown, or give a place a default label (Places tab) and trips there are labelled automatically. Press **Filter** to narrow the list by place, distance, or charged or not, and to change the sort order, or use the label buttons; the totals follow, and **Export CSV** saves the trips shown. Once trips are on an expenses claim, choose their label and press **Mark as sent** (or open one trip and press **Sent to expenses**): they get a green *sent* tick, **Filter** can show only the ones not yet sent, and the CSV has the date in a *Sent to expenses* column. On a phone each trip is a stacked block with the distance in large figures. The Charging tab filters the same way, by place (or home / away) and how each charge was costed.

**Places.** A stop outside your Home Assistant zones shows as *unnamed · name it*. Name it and drag the circle to fit (later, **Edit** on the Places tab opens its name, radius and map again); every past and future trip or charge there takes the name. Home Assistant zones work the same way: rename, move or resize a zone and past trips and charges follow it within a few seconds, along with its charging rates and default trip label. Press **Suggest names** for nearby shops and venues from OpenStreetMap. A stop that doesn't need a name (a lay-by, a friend's road) can be ignored from the *Needs a name* list instead; it stays unnamed but stops being counted, and *Ignored places* puts it back.

**Charging rates.** Give any charging place, Home included, a price per kWh (or mark it free) from a date, with an optional off-peak price and time window for EV tariffs (for example 7p from 00:30 to 05:30). Each charge is costed at the rate in force when it started, split by how much of it fell in the off-peak window, so a new rate never changes older charges. No price sensor or energy integration is needed. Costs are shown in the currency chosen in the car's options.

**Prices from Mercedes for public charges.** Optional and automatic: see [Prices from Mercedes for public charges](#prices-from-mercedes-for-public-charges) below.

**Fixing trips.** Open a trip for **Split at the stop** (two drives logged as one, for example after the car lost signal in an underground car park), **Merge with next trip**, or **Delete this trip**.

**Several cars.** Add each car as its own entry; the card and page get a car switcher. Rename a car (for example to "Sam's CLA") under **Configure**: the name shows in the switcher, the device and its sensors, while entity IDs stay the same. Cars on the same home charger meter share it by charging power, never counted twice.

**Monthly summary** (optional, in the car's options): last month's trips, distance, energy, charging and idle drain, sent on the 1st at 09:00 as a Home Assistant notification or through any notify service. The **Send monthly summary** action sends it now.

<details>
<summary>Dashboard card</summary>

The card is registered as a dashboard resource automatically; add it from the card picker or in YAML:

```yaml
type: custom:mb-logbook-card
period: month     # week, month, quarter or year
# car: EQS        # optional: lock the card to one car (by name)
```

If your dashboards are in YAML mode, the resource can't be added for you, so the card is loaded another way that some browsers (Firefox) can cache without it. If the card doesn't show, add `/mb_logbook/mb-logbook-card.js` as a JavaScript module under `resources:` in your Lovelace YAML.
</details>

<details>
<summary>Sensors (per car)</summary>

| Sensor | |
|---|---|
| Trips, distance, energy used, efficiency | This month |
| Last trip distance, energy, efficiency | With from, to and battery as attributes |
| Idle drain | % per day lost while parked (uncharged parks of 6 h or more, last 30 days) |
| Last charge energy and cost | |
| Charged, charging cost | This month |
| Trip in progress, charging session | Binary sensors |
</details>

<details>
<summary>Actions</summary>

- **Import history**: rebuild trips and charges from Home Assistant's recorded history for the time before the car was added. It runs once automatically; re-running replaces what is logged for that time, so splits, merges and deletions there are undone. **Warning:** if you remove a car and add it again, trips and charges logged before you re-added it are replaced too, with only what Home Assistant's history can still rebuild. Back up `mb_logbook.db` first.
- **Fill in missed trips**: add driving that wasn't logged, for example while Home Assistant was offline (see below). Safe to run again.
- **Send monthly summary**: send last month's summary now.
</details>

<details>
<summary>How trips are detected</summary>

A trip starts when the ignition leaves "off" and ends when it has been off for a few minutes (3 by default). If the car stops moving for 30 minutes while its ignition still says "on" (it can lose signal before reporting the ignition off), the trip ends at the last movement and the next drive starts a new one.

Without an ignition sensor, a trip starts when the car moves (odometer or trip counter up, or a position jump of 200 m or more) and ends after the same few minutes without movement.

Ignition events that don't move the car, such as pre-conditioning, are ignored.

**Distance and odometer are the car's own readings.** Nothing is worked out from GPS or estimated:

- **Odometer start and end** are the car's odometer at the moment the trip started and ended. They show on the trip page and in the CSV export.
- **Distance** comes from the car's "distance since start" trip counter, which counts in tenths. The logbook adds up how far it moved during the trip.
- **Why the distance has a decimal and the odometer often doesn't:** most Mercedes odometers only report whole miles or km, so the odometer difference alone could be up to 1 out either way on a short trip. The trip counter is more precise, so it's used for the distance and checked against the odometer. If the two disagree by more than about 2 km (say the counter missed an update while Home Assistant was down), the odometer difference is used instead, and the distance shows as a whole number. The odometer is shown as precisely as the car reports it: whole numbers stay whole, and a car that reports tenths keeps its decimal.

**Missed trips.** If Home Assistant is offline (or the car's connection is down) while you drive, nothing sees the trip, but the odometer still moves. When the next trip ends, the logbook compares its starting odometer with where the last trip ended; a jump of more than 3 km is logged as a *missed* trip with that distance, from where the car was parked to where it was next seen. Its time is the window the recorder can narrow it to, there's no route, and several drives in one gap become one trip, so split the distance or relabel it if you need to. For a gap that's already behind you, run **Fill in missed trips**.

Data is stored in `config/mb_logbook.db` (SQLite), which is included in Home Assistant backups.
</details>

## Prices from Mercedes for public charges

When you charge at a public charger, the logbook knows where, when and how much energy went in, but not what you paid, unless you've set a rate for that place. Since 0.38.0 it can take the price from Mercedes instead.

**How it works**

1. You charge at a public charger and pay through **Mercedes me Charge** (the Mercedes app or the charging card).
2. The logbook spots and logs the charge itself, as it always has, from the car's sensors.
3. Mercedes adds the session to your charging history. MercedesME 2020 reads that history about once an hour and shows the newest session in its **Last charging session** sensor (and, from 0.46.1, every session from this month and last).
4. For each **public** session there, the logbook looks for the charge it logged away from home at the same time (within half an hour either side) and gives it Mercedes' price. The charging station's name appears under the place.
5. On the Charging tab, that charge's cost basis says **Mercedes**, and **Filter** can show just those.

**What you need**

- MercedesME 2020 (mbapi2020) **0.46.0 or newer**.
- Home Assistant signed in to a Mercedes account that **has charging history**. That is normally the account you use in the Mercedes app. A separate account made just for Home Assistant has no history, so nothing changes for it.
- Nothing to set up in the logbook. If the *Last charging session* sensor exists for your car, it is used. If it appeared after Home Assistant started, restart once.

**What it never does**

- **It never decides whether a charge happened.** Every charge is still found from the car itself. Mercedes only adds a price to a charge the logbook already has, and never adds or removes charges.
- **It never overrides your own prices.** A rate you've set for the place in the Charging tab always comes first. Mercedes' price only fills a charge that would otherwise have none.
- **It never touches home charges.** Mercedes prices home charging at the single flat rate set in its app; the logbook's own home cost (your meter, live price or rates with off-peak times) is more accurate, so it stays.
- **It ignores prices in another currency** from the one set for the car.

**Charges Mercedes doesn't know about**

Mercedes only lists public charges paid through Mercedes me Charge. A charge paid by contactless card, another app (for example Shell Recharge or Pod Point), or free charging such as at work isn't in its list. Those charges are still logged as normal and keep their place rate, or show no price, exactly as before. Nothing is marked missing because Mercedes doesn't list it.

**Good to know**

- The price can appear up to an hour or so after the charge. If Mercedes lists it later still, even days later, it is still matched to the right charge, because the match uses the session's own start and end times, not when it arrived. A price Mercedes corrects later replaces the old one. If a charge stops and starts again within a few minutes, the logbook counts one charge and Mercedes lists two sessions; the charge shows the two prices added together.
- With MercedesME 2020 0.46.0, the sensor only shows the session that ended last. A public charge that Mercedes lists only after a newer charge is already showing (for example, two charges within the hour, or a home charge the same evening) never becomes "last", so it doesn't get its price, and keeps its place rate, or no price, as before. MercedesME 2020 0.46.1 and newer also list every session from this month and last on the same sensor, and the logbook reads that whole list, so late charges are found too.
- Only the price and station name are used. Nothing is sent anywhere: the logbook only reads a sensor that MercedesME 2020 already has in Home Assistant.

## External connections

The integration itself makes **one** outside connection, and only when you ask for it. It never talks to Mercedes, and it sends no analytics or usage data anywhere.

| Connection | When | What is sent | Why |
|---|---|---|---|
| [Photon](https://photon.komoot.io) (OpenStreetMap data, run by Komoot) | Only when you press **Suggest names** while naming a place | The one point you are naming and the search radius, with a `User-Agent` naming this integration and its version | To list shops and venues near that point, so you can pick a name |
| [Overpass API](https://overpass-api.de) (OpenStreetMap data) | Only if Photon fails during that same lookup | The same point and radius | A fallback for the same lookup |

No car, trip, account or Home Assistant data goes with a lookup. If you never press **Suggest names**, the integration makes no outside connections at all.

Things that connect out but are not this integration:

- **Your car's data** comes from René's [mbapi2020](https://github.com/ReneNulschDE/mbapi2020) integration, which is what talks to Mercedes. This integration only reads the entities it creates in Home Assistant, including the charging history sensor used for public charge prices.
- **Route and heat maps** use Home Assistant's own map component, so the tiles come from wherever your Home Assistant gets its map tiles (since 2026.9, its [Map tiles](https://www.home-assistant.io/integrations/map_tiles/) integration, from the OpenStreetMap Foundation's servers).
- **Outside temperature** is read from a Home Assistant entity (your weather integration by default). This integration doesn't fetch the weather itself.
- **Installing and updating** downloads the files from GitHub, through the Marketplace (HACS before 2026.11) or by hand.

## Privacy

Everything stays in Home Assistant. Places are named from your own zones and the places you name, apart from the optional lookup above.

Everyone with a login to your Home Assistant can open the logbook page and see trips, routes and charges. Only administrators can change or delete anything.

## Limits

- Mercedes reports battery % in whole numbers, so kWh for short trips is approximate (1% of a large battery is about 1 kWh).
- The car sends its position about every two minutes while driving, so routes are drawn point to point.

## Thanks

This integration depends entirely on [MercedesME 2020 (mbapi2020)](https://github.com/ReneNulschDE/mbapi2020), which [René Nulsch (@ReneNulschDE)](https://github.com/ReneNulschDE) builds and maintains, connecting Mercedes me to Home Assistant. Every trip, charge and battery reading here comes through his work. If it helps you, consider supporting his project.

## Contributing

Bug reports and ideas are welcome in [Issues](https://github.com/david40i9/ha-mercedes-ev-logbook/issues). Planned work is in [TODO.md](https://github.com/david40i9/ha-mercedes-ev-logbook/blob/main/TODO.md).

The tests run Home Assistant itself with a simulated car (trips, charging, restarts, the history import and the card's commands). They need Python 3.14:

```bash
pip install -r requirements_test.txt
ruff check .
pytest
```

---

**Not affiliated with Mercedes-Benz.** This is an independent community project. Mercedes-Benz and EQ are trademarks of Mercedes-Benz Group AG, used here only to say which cars it works with. Licensed under the [MIT licence](https://github.com/david40i9/ha-mercedes-ev-logbook/blob/main/LICENSE).
