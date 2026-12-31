# To do

Ideas and planned work for Mercedes EV Logbook. Ranked roughly by value for effort, keeping it local-only and multi-car.

## Open

1. **Drain detail**: idle drain by place and by month (where the car loses most while parked), flagging parks with pre-climate. *(TeslaMate vampire drain dashboard; the "Stats" app shows drain per location.)*
2. **Off-peak share and saving**: how much home charging fell in the off-peak window, and what it would have cost at the peak rate. Uses the off-peak rates from the Charging tab or the live price recorded per session. *(evcc's cheapest-slot planning, turned into a report.)*
3. **Day-by-day timeline** of trips and stops (the heat map part is done). *(TeslaMate "visited" dashboard.)*
4. **Charging curve** for rapid charges: store power samples during a session and plot power against battery %. *(TeslaMate charge detail.)* Needs more frequent data than the car may send.

## Known limits

Small gaps in the logic, known and left for now because they are rare. Fix one if it ever bites.

- **A deleted trip hides an offline drive next to it.** Since 0.36.2 the missed-trip check skips any odometer gap that touches a deleted trip, so a deleted trip never comes back. If Home Assistant was also offline for a drive in the same gap, that drive isn't logged as missed either. Fix: in `gaps.missed_km`, subtract the deleted spans from the gap and log only what is left, if it's over the minimum distance. *(Noted 24 Nov 2026.)*
- **A charge costed across a price gap isn't marked as estimated.** Since 0.36.2, kWh with no price reading are costed at the session's average price, but the charge looks the same as one priced throughout. Fix: save a separate cost basis (for example `meter_est`) and teach the card's Cost filter, the CSV "Cost basis" column and the basis labels about it. *(Noted 24 Nov 2026.)*

## Not planned

- **Charging efficiency (gross vs net)**: needs a home charger meter, which most setups lack.
- **Events for automations** (`mb_logbook_trip_ended` / `mb_logbook_charge_ended`): would depend on each user's own automations.
- **Hour-range filter and previous-period comparison** on the stats.
- **Sending live data to A Better Route Planner**: it sends location and battery data to an outside service, against the local-only aim. Could only ever be opt-in, off by default.

## Done

- [x] Multi-car trips, parked drain, charging sessions (0.1)
- [x] Named places with draggable, resizable circles (0.2 – 0.4)
- [x] Import earlier trips and charges from the recorder (0.3)
- [x] Charges shown between trips; parks keep their charged flag (0.5)
- [x] Sidebar page with overview charts and routes map (0.6)
- [x] Period arrows, delete trip, charging rates per place with history (0.7)
- [x] Suggest names for unnamed places from OpenStreetMap, on request only (0.8)
- [x] Places keep the stops they were named from (0.9)
- [x] Works without a charger meter (cost from the car's charging power) or an ignition sensor (trips from movement) (0.10)
- [x] Trip labels, label filter with totals, trips CSV export (0.11)
- [x] Default trip label per place (0.12)
- [x] Mileage by label on the overview (0.13)
- [x] Sortable columns, business mileage chart (0.14)
- [x] End trips stuck with the ignition on (underground car parks); split a trip at its stop (0.15)
- [x] Battery health trend, efficiency vs outside temperature, monthly summary, merge trips, charges CSV export (0.16)
- [x] Outside temperature from Home Assistant's own weather; stored with each trip (0.17)
- [x] Renamed to Mercedes EV Logbook; brand icon; HACS and hassfest validation; GitHub releases (0.18)
- [x] Price sensors in pence, cents or per MWh converted (0.19)
- [x] Costs from your own rates with an optional off-peak window, no price sensor needed; currency per car (0.20)
- [x] Per-kWh prices shown as entered, up to 4 decimals (0.20.2)
- [x] Two cars on one home charger meter: the meter is split between the cars charging at home by their charging power, never counted twice (0.21)
- [x] Without a charger meter, home kWh and costs come from the car's charging power over the session instead of battery % (0.22)
- [x] "Where you go" heat map of trip ends on the overview; battery size pre-filled from the car model at setup (0.23)
- [x] Rename cars under Configure; heat map grouped by place with log weighting so busy places don't drown out the rest (0.24)
- [x] In the HACS default list (24 Oct 2026); README shown in HACS updated (0.24.1)
- [x] Column filters on Trips (place, label, distance, charged) and Charging (place, home/away, cost basis); totals and CSV follow them (0.25)
- [x] Automated tests (Home Assistant with a simulated car) and a CI test job; fixes they found: power-only charges kept when the battery % lags, charges no longer cut by a restart or counted through downtime, meter readings measured across an unavailable spell, resumed charges keep counting power, no-price sessions fall back to the rate, off-peak share right on the nights the clocks change, monthly summary drain limited to the month, split trips mark a charged stop (0.25.1)
- [x] More tests (130, covering trip counters, restarts, away charges, imports and set-up); the logbook page is removed with the last car and comes back when one is added; YAML-mode dashboards log how to add the card by hand; trip lists load faster (0.25.2)
- [x] Places tab: named places and Home Assistant zones in one table, with each place's default trip label on its own row; a "Needs a name" list of unnamed stops from the last 12 months, with a count on the Places tab (0.26)
- [x] Zone changes follow through: renaming, moving, resizing, adding or removing a Home Assistant zone updates past trips and charges, and a rename carries the zone's rates and default trip label (0.27)

- [x] Ignore a place that doesn't need a name: it leaves the "Needs a name" list and count, sits under "Ignored places" and can be put back; the ignore list is kept in Home Assistant, so the Android app shares it (0.28)
- [x] Missed trips: driving while Home Assistant was offline is logged from the odometer jump, with a **Fill in missed trips** action for past gaps; shown as *missed* on the card and in the CSV (0.30)
- [x] Each release carries `mb_logbook.zip` for HACS, ready for the HACS default list (0.30.1)
- [x] New icon: an open logbook with a charging bolt (0.30.2)
- [x] Charge plug: each charge records AC or DC and when the cable went in and came out, from mbapi2020's Charge Coupler sensors (0.41+), found automatically; shown on the Charging tab and in the CSV (0.31)
- [x] One consistent look for the card and the overview page: one family of buttons, Material icons in place of emoji, trip labels as coloured chips with the same colour everywhere (Business is blue), figures that line up, icons on the tiles, charts with gridlines and a figure on every bar, and placeholders while loading. No layout changes (0.32)
- [x] Trips and Charging on a phone: on a narrow card each trip and each charge is a stacked block (date, route, label, distance or cost in large figures) with no sideways scrolling; a Filter button with a panel for the filters and the sort order in place of the row of dropdowns; the opened trip shows its figures (time, average speed, odometer, outside temperature) under the map (0.33)
- [x] Places as a readable list (name, default label, radius, visits) with one Edit that opens the name, radius and map together; a clear Name it button on unnamed stops; the rates form as labelled fields; questions (delete, split, merge, a new label) asked in the card's own style and errors shown as Home Assistant toasts, in place of browser pop-ups (0.34)
- [x] Sent to expenses: tick trips once they are on a claim (one trip from its opened row, or every trip shown for a label with **Mark as sent**), filter by sent or not yet sent, and a "Sent to expenses" date column in the CSV; the card asks before changing a trip that has been sent (0.35.0)
- [x] Overview leads with Business: a card with Business distance this month and this tax year (from 6 April when Home Assistant is set to the United Kingdom, else the calendar year) and how much is not yet sent to expenses; figures large with a small unit; mileage by label as one split bar with a line per label; every section folds away from its heading and stays folded (0.36.0)
- [x] Trips on a phone as a short timeline (from above to, joined in the label's colour) under day headings that carry the day's distance and stay at the top while scrolling, with the facts as labelled figures; the desktop table is unchanged (0.36.0)
- [x] Charges show a battery bar (what was there, what was added) and an AC or DC badge; places lead with how often the car stops there (0.36.0)
- [x] Routes on the Overview map and a trip's own map are drawn in the trip label's colour, with a key; a map with nothing to show closes up to one line (0.36.0)
- [x] Small motion: the Business figure counts up and chart bars rise, both off under "reduce motion"; changing a label or the sent mark on an opened trip leaves it open (0.36.0)
- [x] Restore on an ignored place works again: the spot now goes in `spot_id`, as `id` is the websocket message's own number (0.36.1)
- [x] Long periods (Year, All) show every trip and charge, not just the newest 2000; a deleted trip is no longer logged again as a missed trip; a charge whose price sensor dropped out for part of the session is costed in full at the average price seen (0.36.2)
- [x] Small fixes: a place can't be renamed to a name another place has; a free charge shows a cost of 0; Configure refuses a battery size of 0; a failed rate delete says so; CSV cells can't run as spreadsheet formulas; the import description warns that re-running undoes edits; month names are three letters on every chart; the release action is pinned (0.36.3)
- [x] Records that came out wrong around charging and restarts: a charge closed after driving off keeps the battery level it reached; a trip open across a restart waits for the odometer instead of being dropped, and ends at the last movement seen; the card ignores a slower earlier load when you switch period or car; a trip or charge the database refuses is kept and saved later; several cars set up at once share one database; a steady charge records its first power reading as the peak; the importer counts late meter readings; a new rate defaults to the local date; places can't take a zone's name; suggest_names is admin-only; card CSV tests (0.36.4)
- [x] Second review of 0.36.4: a restart before a trip closes still closes it; a new drive while the last trip waits for the odometer is its own trip; driving on unseen during downtime ends at the restart; waiting in the car while charging keeps the charge end battery; failed writes are rolled back; no missed trip while a trip is unsaved; renaming an old place with a zone name leaves the zone its rates; the heat map and mileage chart ignore late loads (0.36.5)
- [x] Deleting a place deletes its rates and default type; zone re-matching yields every 500 stops; a clearer impossible-date message; the CSV guard covers "-1+..." (0.36.6)
- [x] Third review and random days: a trip notes where it stopped (place, battery, range, mileage) and is closed with that; a deleted place keeps its rates for when it comes back; two drives with no odometer between them are one trip; an old restart time is forgotten once the car drives on; an odometer back from "unavailable" counts as moving (live and import); driving while HA was down after the car stopped is a missed trip; place rename and delete are one database step each; `tests/test_scenarios.py` checks random days of driving, charging and restarts (0.36.7)
- [x] Fourth review: only a short odometer dropout counts as movement; an older reading no longer stands in for the one at the stop; "driven on" needs the odometer noted at the stop and a distance big enough to be a missed trip; a late parking fix moves the end position (0.36.8)
- [x] A car reporting both charge couplers connected: AC or DC goes by the peak charging power (0.36.8)
- [x] Panel maps load when the app opens straight on the page; one period picker (month, 3 months, year, all time, with arrows) for the routes and heat maps; routes without a dot per point; Import history splits a shared home meter by power and keeps deleted trips deleted; Marketplace categories and install steps (0.37.0)
- [x] Trip page shows the odometer at the start and end; odometer readings keep the car's decimal on the trip page and in the CSV (0.37.1)
- [x] Labels easier to find: "Add label" and "Default label" instead of an empty box, and a tip above the trips until one has a label (0.37.2)
- [x] Public charges take the price and station Mercedes lists (mbapi2020 0.46+, main Mercedes account), unless the place has a rate (0.38.0)
- [x] A public charge Mercedes bills as several sessions costs all of them; Import history keeps Mercedes prices; deleting a trip is one transaction (0.39.0)
- [x] Charges end where they were last seen when sensors drop out; a restart in a charging pause keeps the rest; each Mercedes payment lands on one charge only; card: naming a stop, route races, Enter in the type box (0.40.0)
- [x] Efficiency counts flat short trips; W and Wh sensors converted; re-import keeps a short trip by a deleted one; card heading follows the trips shown and reloads itself; cleared options, second rename, fill-gaps park, shutdown save, legacy price merge; card load errors, DST weeks, custom type colours, keyboard (0.41.0)
