# Changelog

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
