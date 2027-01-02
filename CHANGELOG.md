# Changelog

## 1.6.0 - 2027-01-02

Your own receiver in numbers, new ship icons, and much less traffic to your browsers.

- **Receiver statistics:** four new sensors from your own AIS-catcher messages: `sensor.ais_tanker_receiver_messages_today`,
  `sensor.ais_tanker_receiver_vessels_today`, `sensor.ais_tanker_receiver_farthest_today` and
  `sensor.ais_tanker_receiver_record_range` (the last two with the ship name, MMSI and time as attributes). They survive
  a restart, start at zero at midnight and are written at most once a minute. Only created when the MQTT source is on.
- **Range diagram:** the new **Range** button shows the farthest ship per 10 degree direction of the last 7 days as a
  polar plot, with today on top. It shows at a glance where your antenna is blind. A distance counts once a second
  report of the same ship confirms it, so a single corrupt message sets no record; repeated messages do not count.
- **New ship icons:** detailed top-view icons for tankers and eleven other kinds of ships. Pilot boats, tugs and work
  boats now have icons of their own. Tankers have a coloured ring for the load state (red laden, green ballast, yellow
  partial or unknown).
- **Legend:** new **Legend** button with all icons and colours. The colours of the other vessels now match their icons.
- **Less load:** the overview sensor (several hundred KB with many ships) is written at most every 30 seconds instead of
  every 5 seconds. Every open dashboard received it each time, also without the radar card. Zone events, watchlist
  events and device trackers are as fast as before.
- Privacy mode hides the range button and diagram. Diagnostics contain the message and ship counters, never a range.
- Phone layout: the zoom buttons no longer cover the vessel details.
- New websocket command `ais_tanker/range`.

## 1.5.0 - 2026-12-27

Movement and search: trails show where the ships came from, a search field finds any ship, and a watchlist reports
the ships you care about.

- **Trails:** the track of every ship over the last minutes is drawn as a thin line in the colour of its category
  (load state for tankers, category colour for other ships); the selected ship is drawn thicker. New card option
  `trail_minutes` (default 60, 0 = off, up to 180). The integration keeps the positions in memory only (one point at
  most every 30 s and only after the ship moved 25 m; jumps too fast for a ship start a new trail) and the card reads
  them for the ships in view with the new websocket command `ais_tanker/trails`. Nothing is written to the recorder;
  after a restart the trails start empty.
- **Search:** new search field in the card HUD. Finds tankers, other vessels and watchlist ships by name, MMSI, IMO
  (also `IMO 9123456`) or call sign; Enter or a click jumps to the ship and opens its details. A tanker hidden by the
  current filter is shown again, other vessels are switched on for the view if needed.
- **Watchlist:** new option **Watchlist (MMSI)** with up to 200 MMSIs of any ship type. Messages of these ships are
  kept from every source, also when they are no tankers. The bus event `ais_tanker_watchlist_seen` fires when a
  watchlist ship shows up (not again while it stays in sight, not during the first 5 minutes after a start). The event
  data has the ship, its position and source, never a distance or bearing from home.
- Overview sensor: new attributes `watchlist_vessels` (not recorded), `watchlist_count` and `watchlist_size`; tankers
  and other vessels have a `watchlist` flag when a watchlist is set.
- Radar card: watchlist ships are marked with a star in the list, the inspector and on the map (ships off the tanker
  map get their own marker), plus a watchlist counter in the HUD. Popups open below the HUD.
- Privacy mode: the vessel list is sorted by name instead of distance and is called "Tankers", so it no longer shows
  which ships are near home.
- Phone layout: long source credits are limited to two lines (scrollable) and no longer cover the chart layer buttons.
- Diagnostics: the watchlist is redacted (it may hold your own boat); watchlist and trail counters added.
- Dragging the map, the vessel list or the vessel details with a finger no longer switches the dashboard view when
  hass-swipe-navigation is installed. Swiping on the card header still changes the view.

## 1.4.0 - 2026-12-22

aisstream.io switches its free stream off on 31 December 2026. This release adds two free replacements and lets
aisstream.io end cleanly.

- **New source: Pelyr** (`wss://stream.pelyr.com/v1/stream`, free API key for non-commercial use). The key is sent in
  the `Authorization` header only. The zones are cut to the plan limits from the welcome frame (free: 10 boxes,
  3.5 million km², nearest to home first). Ship types come from the ship database, your receiver and Open Waters;
  Pelyr is asked for the static data of up to 50 unknown ships at a time, in rotation. Credits from Pelyr's source
  list are shown on the card. Close code 4012 reconnects after a random 5-30 s, a revoked key stops the source.
- **New source: Open Waters AIS** (`wss://ais.openwaters.io/v0/stream`, free personal token, no account). Uses the
  aisstream.io protocol; the zones are cut to about 20 x 20 degrees around home.
- Ships reported by several streams are merged by MMSI; the newest receive time wins, late messages no longer move a
  ship back. Your own receiver keeps priority.
- **aisstream.io ends cleanly:** from 1 January 2027 (UTC) it is not contacted any more and its status is `ended`.
  Repeated failures stop the reconnect attempts instead of looping. Before the end date a repair hint appears when
  aisstream.io is the only online source, afterwards a repair hint asks to remove the key.
- New diagnostic sensors `sensor.ais_tanker_pelyr_status`, `sensor.ais_tanker_open_waters_status` and
  `sensor.ais_tanker_aisstream_status` (`disabled`, `connecting`, `connected`, `ended`, `error`). A rejected key or
  token creates a repair issue.
- Overview sensor: new attributes `sources`, `source_notice`, `attributions`, `pelyr_count`, `open_waters_count`;
  `aisstream_status` now holds only the state (details are in `sources`). Every vessel has an `attribution`.
- Radar card: feed lights for Pelyr and Open Waters, a hint on the map instead of an empty map when the online data
  is missing, credits in the map corner and the data source of each ship in the inspector.
- Diagnostics: new keys redacted, stream status added, Pelyr vessels left out of the samples (Pelyr data may not be
  passed on).
- README: new section "Data sources" with limits and licences; installation section and image links updated.
- Validate workflow: strict hassfest brand image check as in the HACS default check.

## 1.3.1 - 2026-12-03

- Other vessels are easier to spot: larger icons at every zoom level and a glow in the category colour, so light
  icons no longer disappear on the satellite map.

## 1.3.0 - 2026-12-03

- **Other vessels from your own receiver:** ferries, speed boats, cargo ships, fishing boats and yachts heard by the
  local SDR are now kept as well and can be shown on the radar card with the new **Other Vessels** button. Each
  category has its own colour, a click opens name, flag, speed, course, length, destination and last heard time.
  Only the local SDR is used, never aisstream.io or AISHub, so the amount of data stays small.
- New top-view vessel artwork for the other ships: ferry, high speed craft, cargo, fishing boat, sailing yacht,
  motor yacht, tug / pilot, military and unknown, tinted in the category colour.
- Ships whose type is not known yet (no static message received) are shown as "Unknown type" until the type arrives.
  If such a ship turns out to be a tanker, it moves to the tanker view automatically.
- Base stations and aids to navigation are filtered out.
- New overview sensor attributes `other_vessels` (up to 200) and `other_vessels_count`, both excluded from the recorder.
- New card option `show_other_vessels` (default off); the button choice is remembered per browser.
- Diagnostics show the number of other ships.

## 1.2.6 - 2026-11-27

- **Safe rendering:** Vessel data from radio broadcasts and public AIS feeds is cleaned before the card renders it: the MMSI is reduced to digits, all numeric fields are forced to numbers, unknown source labels are escaped.

## 1.2.5 - 2026-11-26

- **Zone events**: when a tanker enters or leaves one of the configured zones, the integration fires
  `ais_tanker_zone_entered` / `ais_tanker_zone_left` with `zone`, `mmsi`, `name`, `load_status`, `vessel_class` and more.
  The field `reason` tells whether the tanker crossed the border (`moved`), showed up inside the zone (`appeared`) or
  was lost (`lost`). Tankers found during the first 5 minutes after a start do not fire `entered`.
- **Event entities**: one `event.ais_tanker_zone_<zone>` per zone with the event types `entered` and `left`, usable in the
  automation editor without templates. Entities of removed zones are cleaned up.
- New tracker and vessel attribute `zones` (names of the zones the tanker is in).
- **Device tracker update interval** is now an option (30-3600 s, default 300 s). Existing installations keep 300 s.
  The 30 minute heartbeat is never shorter than the configured interval.
- Diagnostics show the tracker interval and the number of zone events.
- Tests (pytest with pytest-homeassistant-custom-component) and ruff now run in CI on every push and pull request.

## 1.2.4 - 2026-11-21

- **Diagnostics download** (Settings > Devices & services > AIS Tanker Tracker > ⋮ > Download diagnostics) for bug reports.
  API keys, zone coordinates and distance / bearing from home are removed, so the file does not reveal your location.
- German translation reworked: proper umlauts and clearer wording.

## 1.2.3 - 2026-11-21

- New project artwork: new icon and logo for Home Assistant and the Marketplace (`brand/`, including `@2x` versions),
  new README banner and GitHub social preview. The images are built from `images/artwork.jpg` by
  `.github/workflows/build-brand.yml`.

## 1.2.2 - 2026-11-20

- **Much smaller recorder database.** Device trackers no longer write a new state for every AIS message. A tracker now
  writes when it appears or disappears, when position, name, load state, nav status, destination, draught or source
  changed (at most every 5 minutes), and otherwise as a heartbeat every 30 minutes.
- Fast-changing tracker attributes (`speed_knots`, `course`, `heading`, `distance_km`, `bearing_deg`, `last_seen`) stay
  live in Home Assistant but are excluded from the recorder.
- The `vessels` list of the overview sensor was already excluded from the recorder; the live card is not affected.

## 1.2.1 - 2026-11-17

- Leaflet 1.9.4 (JS, CSS, images, BSD-2-Clause license) is now bundled under `custom_components/ais_tanker/www/leaflet/`
  and served from the integration's own static path. The card no longer loads anything from a CDN and works without internet access
  (map tiles excepted). The files are copied unmodified from the npm package by `.github/workflows/vendor-leaflet.yml`.
- HACS validation runs without ignored checks.

## 1.2.0 - 2026-11-14

First public release.

- Local SDR (AIS-catcher via MQTT), aisstream.io and AISHub sources, merged by MMSI
- Tanker filter (AIS ship types 80-89), size class and laden / ballast estimate
- Overview sensor, local / global counters, device trackers for the nearest tankers
- Persistent ship database: tankers are recognised immediately after a restart or reload
- MQTT is optional: without the MQTT integration the local source is skipped instead of blocking setup
- Bundled `tanker-radar-card` (v1.1.0), registered automatically by the integration
- Card: privacy mode (no home marker, rings, distance or bearing) for sharing screenshots
- Local brand images (icon and logo, light and dark)
