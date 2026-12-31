# Changelog

What changed in each release, in plain words. The newest is at the top.

## 0.41.0 (January 2027)

Fairer efficiency figures, more charger sensors understood, and the card keeps up by itself. Update, then reload the page.

- **Efficiency no longer reads too high when you make lots of short trips.** The battery only shows whole percentages, so a short trip often shows no drop at all, and the energy it used turns up in a later trip. Those trips' miles were left out, which made efficiency look better than it was (in one test, 33 kWh/100 km instead of 20). Every trip with a battery reading now counts. **This changes past months too**, usually by a little, and most for months with many short trips. Mileage is not affected.
- **Charger meters in Wh and power sensors in W are read correctly.** A meter reporting in Wh, or a charging power sensor in W, was read as if it were kWh or kW, so a charge could show 1,000 times too much energy. Any unit Home Assistant knows is now converted, both as you charge and in Import history.
- **Import history keeps a short trip next to one you deleted.** A short trip that started where a deleted trip ended could be dropped as part of it when Import history ran. The logbook now also remembers when a deleted trip was driven, so only that trip stays deleted. Trips deleted before this update work as before.
- **The month heading always matches the trips shown, and the card refreshes itself.** If the card was left open past midnight at the end of a month, the next click could show the new month's name above the old month's trips (and "Mark as sent" and the CSV file named the wrong month). The heading now always goes with the trips on screen. The card also reloads by itself when a trip or charge starts or ends, when you come back to the page, and when the day moves on, unless you are in the middle of naming a place or typing.
- **A sensor you clear in Configure stays cleared.** Removing a sensor (the ignition sensor, for example) in the car's settings used to bring it back the next time you opened them.
- **Renaming a car a second time shows straight away.** The first new name reached the car's device and sensors, but a second rename only did after a restart.
- **"Fill in missed trips" no longer counts the drive as battery drain.** After a missed trip was filled in, the trip after it still counted the whole time since the earlier trip as parked, including the drive, so idle drain looked much higher than it was.
- **Charging so far is saved when Home Assistant shuts down.** On a restart of Home Assistant itself (not just reloading the integration), the charge up to that moment wasn't saved, so a charge that finished while it was off could miss its energy and cost.
- **Two old Mercedes prices on one charge are both kept.** In a rare case, running Import history could join two public charges priced by 0.38.0 into one and keep only one of the two prices. It now adds them together.
- **The card recovers when a load fails.** If Home Assistant didn't answer, the card could stay blank, stay on "isn't loaded", or show the wrong month at the next click. It now keeps what was on screen and says it couldn't load, or offers *Try again* if there was nothing to show yet.
- **Week headings are right when the clocks change.** The week the clocks go forward read one day short (for example "23–28 Mar" instead of "23–29 Mar"), on the card and on the Overview page.
- **Your own trip types have their colours on the Overview.** In *Mileage by label*, types you added yourself were grey. They now use the same colours as everywhere else.
- **The trips table works with a keyboard.** Trip rows and the sortable column headings can now be reached with Tab and opened or sorted with Enter or Space.

## 0.40.0 (December 2026)

Charges logged more accurately, Mercedes prices on the right charge, and three fixes on the dashboard card. Update, then reload the page.

- **A home charge no longer counts time when the car couldn't be seen.** If the car's sensors went unavailable while it was charging (or Home Assistant was off), and it had finished by the time they came back, the logbook used to count all the hours in between as charging at the last power it saw. A one-hour charge could show five times the kWh and cost. The charge now ends when it was last seen charging. If it is still charging when the sensors come back, nothing changes.
- **A restart during a short pause in charging no longer loses the rest of the charge.** If charging paused, Home Assistant restarted in the next few minutes, and the car then carried on charging, everything after the restart was missed. It is now added to the same charge. If the restart came more than 10 minutes after the pause, the first charge ends at the pause and the new charging is logged as a charge of its own.
- **Each Mercedes payment goes on the right charge, and only once.** Two cases are put right. If Mercedes listed a payment in the few minutes before its charge was saved, it could be put on an earlier charge nearby as well, and stay there. And a charge that already had its own payment could take a second one, 20 minutes later, that belonged to a charge the logbook never saw. Now a charge with its own payment never takes a neighbour's, and a price that moves to the right charge is taken off the wrong one. Prices from 0.38.0, which were saved before payments were kept, stay as they are.
- **Naming a stop puts the place in the right spot, even if you're quick.** On the Trips tab, typing a name and pressing Save before the map had loaded could save the place where another place's editor had last been. The circle now starts on the stop straight away.
- **A trip's route can no longer appear on another trip.** Opening one trip and then another before the first route had loaded could show the first trip's route on the second.
- **Enter saves a new trip type.** Choosing "Other…", typing a name and pressing Enter (or Done on a phone keyboard) used to close the box without saving. It now saves, as OK does.

## 0.39.0 (December 2026)

Mercedes prices for public charges, put right in three cases. Update, then reload the page.

- **A charge that stopped and started again costs both parts.** If a public charger stops and you (or the car) start it again within a few minutes, the logbook counts it as one charge, but Mercedes bills it as two sessions. Until now the charge only showed the price of one of them, usually the second. It now shows the two added together, for example £5 + £13 = £18.
- **Prices don't jump about.** The logbook now keeps each session Mercedes lists, so seeing the same list again changes nothing, and a list that shows only some sessions (MercedesME 2020 0.46.0 only shows the last one, and newer versions show an empty list for a while after a restart) can't lower a total it already worked out. If Mercedes corrects a session's price, the new price still replaces the old one, even when it is lower.
- **When two charges are close together, each price goes to the right one.** A session is matched to the charge it overlaps most, and only to the nearest one when it overlaps none.
- **Import history keeps Mercedes' prices.** Running Import history again replaces the charges in that time, and their Mercedes price used to be lost. It now comes back straight away.
- **Deleting a trip can't be left half done.** It now happens in one step, so a crash at the wrong moment can't leave a trip in place that the logbook thinks you deleted.

Prices Mercedes listed before this update are kept as they are. A split charge from before the update is put right the next time Mercedes lists both of its sessions (this month's and last month's charges, with MercedesME 2020 0.46.1 or newer).

## 0.38.0 (December 2026)

Real prices for public charges, from Mercedes. Update, then reload the page.

- **Public charges can fill in their own price.** If you use MercedesME 2020 0.46.0 or newer, and Home Assistant is signed in to a Mercedes account that has charging history, the logbook now reads Mercedes' *Last charging session* sensor. When it lists a paid public charge, the logbook finds the charge it logged at the same time and gives it the price Mercedes charged you, with the charging station's name under the place. The Charging tab shows these as *Mercedes* in the cost basis column, and **Filter** can pick them out.
- **Your own prices still win.** A charging rate you've set for a place is always used first. Home charges keep the logbook's own cost (Mercedes only knows the single flat rate set in its app).
- **Nothing is lost if Mercedes doesn't know about a charge.** Mercedes only lists charges paid through Mercedes me Charge, so a charge paid by contactless card or another app, free charging at work, and every charge on an account without charging history work exactly as before. The logbook still finds every charge itself; Mercedes only adds a price.
- **Late listings are caught with newer MercedesME 2020.** Mercedes sometimes lists a charge late, after a newer one. MercedesME 2020 0.46.0 only shows the newest session, so a late one is missed there. MercedesME 2020 0.46.1 shows every session from this month and last, and the logbook checks them all, so late public charges get their price too. Thanks to René for adding it so quickly.
- **How it works, what you need and what it won't do** are explained step by step in the README, under *Prices from Mercedes for public charges*.

## 0.37.2 (December 2026)

Trip labels are easier to find, especially on a phone. Update, then reload the page.

- **"Add label" on every trip.** A trip without a label used to show a small, empty "–" box, which was easy to miss. It now says *Add label*, so it's clear you can tap it to mark the trip Business, Personal or Commute (or your own label).
- **A tip until you start.** While none of the trips shown has a label, a short note above the list explains labels, with a button to the Places tab, where giving a place a default label labels every trip there for you. It goes away once a trip has a label, or when you tap *Got it*.
- **"Default label" on the Places tab.** The empty "–" box next to each place now says *Default label*, so it's clear what it's for.

Thanks to @Igelix1492, whose question showed these were too easy to miss (#45).

## 0.37.1 (December 2026)

Odometer readings on the trip page. Update, then reload the page.

- **Start and end odometer on every trip.** Opening a trip now shows the car's odometer when it set off and when it stopped, for example "12340 → 12352 mi". Before, only the end reading was shown. Both are the car's own readings, not worked out from the distance. Thanks to @Igelix1492 for the idea (#45).
- **Odometer as precise as the car gives it.** If your car reports tenths of a mile or km, the trip page and the CSV export now keep that decimal. Most cars report whole numbers, and those still show whole.
- **The README explains where the numbers come from.** Under "How trips are detected": the odometer and the distance are both the car's own readings, and why the distance has a decimal when the odometer often doesn't.

## 0.37.0 (December 2026)

The maps on the logbook page, and two fixes for Import history. Update, then reload the page.

- **The maps show without a detour.** When the Home Assistant app opened straight on the logbook page, the maps stayed blank until you had visited a dashboard such as Maps. They now load on their own. Thanks to @snapet for reporting it (#38).
- **One date picker for both maps.** The routes map and the "Where you go" heat map now sit side by side under one picker: a month, 3 months, a year or all time, with arrows to step back and forward. Before, the routes only showed this month. A long period shows up to the latest 1000 routes, drawn a little simpler so the map stays quick.
- **No more big dots on the routes.** The map put a dot on every recorded point of a route, which buried the routes on a phone. The routes are now plain lines. Thanks to @snapet for the idea (#39).
- **Two cars, one home charger: no double counting.** When you add a car, the logbook fills in its past year from Home Assistant's history. If two cars charge from the same home charger, a night when both charged was given in full to each car, so that night's kWh and cost were counted twice. They're now shared out by how fast each car was charging, as the everyday logging already does. If you'd already added a second car on the same charger, run Import history for it again to put its charges right.
- **A deleted trip stays deleted.** Running Import history again brought back trips you had deleted. They now stay deleted.
- **Ready for the Marketplace.** The integration now says what it is for (cars and EV charging), and the install steps start with Settings › Marketplace on Home Assistant 2026.11 and later.

## 0.36.8 (28 November 2026)

Fixes for trips recorded wrongly when the car's data drops out. Update, then reload the page.

- Trips are no longer cut short, split or logged as taking no time after a gap in the mileage.
- A late parking position is now used as the trip's end.
- A home AC charge is no longer labelled DC when the car reports both plugs as connected; the charging power now decides. Charges already logged keep their old label.
- Very short drives made while Home Assistant was off are no longer lost.

**Please note:** Import history replaces records. If you removed a car and added it again, it also replaces trips and charges logged before you re-added it. Back up `mb_logbook.db` first.

## 0.36.7 (28 November 2026)

Fixes from a third review, and from a new test that plays out a thousand made-up days of driving, charging, restarts and sensors dropping out, then checks the logbook adds up. On 0.36.6, about one day in ten came out wrong somewhere, almost always around a Home Assistant restart. On 0.36.7 they all come out right. Nothing to change in your setup: update and reload the page.

- **Deleting a place keeps its charging rates.** 0.36.6 deleted them, so the charges there lost their cost for good. They are now kept, out of sight, and come back if you name a place the same again. The delete box says so.
- **A trip ends where you stopped.** When a trip had to wait for the car's mileage while you set off again, it was closed with where the car had got to by then, and the battery level from then. A trip now notes where it stopped, the battery and the mileage, as it stops, and is closed with those.
- **Two drives with no mileage in between are kept.** If the car's mileage stayed unavailable across two drives, both could be thrown away. They are now logged as one trip.
- **No more impossible speeds from an old restart.** A Home Assistant restart early in a drive could later make that drive end at the time of the restart, so 46 km showed as taking 5 minutes. That time is now forgotten once the car is seen driving on.
- **A mileage reading after a signal gap counts.** When the car's mileage dropped out for a minute and came back higher, that wasn't counted as driving, so a trip could end early or show as taking no time. It counts now, in the live log and when importing history.
- **Driving while Home Assistant was down is not added to the wrong trip.** If you parked, Home Assistant restarted, and the car was driven before it came back, that drive was added to the trip before, at an impossible speed. It now shows as a missed trip, and the trip before ends where you parked.
- **Renaming or deleting a place can't stop halfway.** Each is now saved in one step, so a database error can't leave its rates behind under the old name.

## 0.36.6 (28 November 2026)

The last small points from the review. Nothing to change in your setup: update and reload the page.

- **Deleting a place deletes its rates too.** Its charging rates and default trip type were left behind, and showed up on the Places tab as if they belonged to a Home Assistant zone. A place that shares a zone's name leaves them with the zone.
- **Home Assistant stays responsive while zones are re-matched.** After a zone change, or when Home Assistant starts, the logbook checks every logged stop against your zones. With years of history that could hold Home Assistant up briefly. It now takes short breaks.
- **A clearer message for a date that doesn't exist.** A rate from 30 February now says the date isn't on the calendar, instead of only asking for a date like 2026-10-22.
- **Exported CSVs are safer still.** A place or label starting with a minus sign followed by a formula, such as -1+HYPERLINK(…), could still run in a spreadsheet. Only a plain negative number is now left as it is.

## 0.36.5 (28 November 2026)

Fixes for gaps a second review found in 0.36.4, all around restarts and charging. Nothing to change in your setup: update and reload the page.

- **A trip always closes after a restart.** If Home Assistant restarted just after you switched the car off, before the trip was saved, the trip could stay open for good, and your next drive was added to it. It now closes as it should.
- **A new drive is never added to the last one.** While a trip waits for the car's sensors after a restart, setting off again now starts a new trip instead of carrying on the old one, so the parked time between them is kept.
- **No impossible speeds after downtime.** If the car kept driving while Home Assistant was down, the trip used to end at the last movement seen, so 100 km could show as taking 5 minutes. When the mileage shows it drove on, the trip now ends when Home Assistant came back, as before 0.36.4.
- **Waiting in the car while it charges no longer spoils the charge.** If you sat in the car with the ignition on during a rapid charge, then drove off, the charge still took its end battery level from after the drive. The level as you move off is now kept. Re-importing history does the same.
- **A trip can't be saved twice.** If the database was busy at the wrong moment, a trip that was saved again later could appear twice. A failed save is now undone completely.
- **Missed driving isn't double counted.** While a trip is still waiting to be saved, the logbook no longer mistakes its miles for driving it missed.
- **Renaming an old place called "Home" leaves Home's rates alone.** A place made before 0.36.4 can share a zone's name. Renaming it used to take the Home zone's charging rates and default trip type with it, so home charges lost their cost. They now stay with the zone.
- **The "Where you go" map and the mileage chart show the period you picked.** Clicking one period and then another quickly could leave the slower first answer on screen.

## 0.36.4 (28 November 2026)

Fixes for trips and charges that could be logged wrongly, or lost, without any warning. Nothing to change in your setup: update and reload the page.

- **Driving off straight after charging no longer spoils the charge.** A charge is only closed 10 minutes after it stops, in case it starts again. If you drove off in that time, the charge took its end battery level from after the drive, so a 20 to 80% rapid charge could show as 20 to 75%, or vanish altogether if the battery had dropped below where it started. The level when you set off is now kept. Re-importing history follows the same rule.
- **A restart no longer throws away a trip.** After Home Assistant restarts, the car's sensors are often unavailable for a while. A trip that was still open could be ended straight away with no odometer reading, come out as 0 miles and be thrown away, losing its route. It now waits for the odometer, checking every minute for up to half an hour.
- **A trip that ended while Home Assistant was down gets the right end time.** It used to end at the moment Home Assistant came back, so a 20 minute drive followed by 3 hours of downtime was logged as 200 minutes, with the wrong average speed and parked time. It now ends at the last time the car was seen moving.
- **The card always shows the period and car you picked.** Clicking Year and then Week quickly could leave the slower Year figures under the Week heading, and a CSV exported then had the wrong trips. Only the latest choice is shown now.
- **A trip or charge is kept if it can't be saved.** If the database was full or busy at the moment a trip or charge finished, it was lost with only a line in the log. It's now kept and saved again a few minutes later, even across a restart.
- **Several cars start cleanly together.** With two or more cars, Home Assistant starts them at the same time, and both could set up the logbook's shared parts, which could stop a car from starting. They now take turns.
- **Peak charging power is recorded for steady charges.** A rapid charge that stayed at the same power from the start showed no peak, and so no AC/DC badge on cars without plug sensors. The first reading now counts.
- **Re-importing history keeps late charger readings.** Some home chargers report their last reading a minute or two after charging stops. The live log counted it but Import history didn't, so a re-import could lower the energy and cost. Both count it now.
- **A new rate starts today, not yesterday.** The "New rate from" box used the date in UTC, so just after midnight in a UK summer it said yesterday's date. It now uses your local date.
- **A place can't be named after a Home Assistant zone.** A place called "Home" shared its rates and default trip type with the Home zone, and renaming one moved them with it. Such names are now refused. A place that already has one can still be moved or resized.
- **Only administrators can scan for nearby names.** The screen only offered it to administrators, but any user could ask Home Assistant to send a point to OpenStreetMap.
- **Behind the scenes:** the card's CSV export now has its own tests, and some leftover code was tidied up.

## 0.36.3 (24 November 2026)

Small fixes. Nothing to change in your setup: update and reload the page.

- **Two places can't share a name.** Renaming a place to a name another place already has used to overwrite that place's default trip type and merge their charging rates without a word. It's now refused with "Another place is already called …".
- **A free charge shows a cost of 0.** The Last charge cost sensor showed "unknown" after a charge that cost nothing.
- **Configure won't accept a battery size of 0.** Saving the settings with the battery size empty hid every kWh and efficiency figure. It now asks for the size, as setup does.
- **A rate delete that fails says so.** Before, the button did nothing visible.
- **Exported CSVs are safe to open in a spreadsheet.** A place or label starting with = + - or @ could run as a formula in Excel or Google Sheets. Such cells now start with an apostrophe.
- **The Import history description is clearer.** It now says that re-running it undoes splits, merges, deletions and filled-in missed trips in that period.
- **Month names match on every chart.** The Business mileage chart said "Sept" with UK English while the others said "Sep". All charts now use three letters.
- **Safer releases.** The step that builds the download HACS installs now uses a fixed, checked version of the tool it relies on.

## 0.36.2 (24 November 2026)

Fixes for figures that could come out wrong without any warning. Nothing to change in your setup: update and reload the page.

- **Year and All views show every trip again.** The sidebar page, the card and the trips CSV only ever got the newest 2,000 trips and charges. With a couple of years of history, older months showed too little mileage or none at all. They now get everything.
- **A deleted trip stays deleted.** If you deleted your latest trip, the next drive saw the gap in the odometer and logged it again as a "missed" trip. The Fill in missed trips service did the same. Deleted trips are now remembered, so neither brings them back. Trips deleted before this update can still come back once; delete them again and they stay gone.
- **Charges are costed in full when the price sensor drops out.** If your live price sensor was unavailable for part of a charging session, that part cost nothing, so the session came out too cheap. The unpriced part is now costed at the average price seen during the session. A session with no price reading at all still uses the place's rate from the Charging tab, as before.

## 0.36.1 (24 November 2026)

- **Restore works on ignored places.** Pressing Restore in the Ignored places list did nothing (issue #22). It now puts the place back on the "Needs a name" list.

## Earlier releases

See the [releases page](https://github.com/david40i9/ha-mercedes-ev-logbook/releases) and the Done list in [TODO.md](TODO.md).
