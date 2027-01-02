<p align="center">
  <img alt="AIS Tanker Tracker" src="https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/images/banner.jpg" width="100%">
</p>

<p align="center">
  <b>Live tanker tracking for Home Assistant</b><br>
  Oil, chemical and gas tankers from your own AIS receiver and free online AIS feeds, shown on a nautical radar card.
</p>

<p align="center">
  <a href="https://github.com/mb26-dev/ha-ais-tanker-tracker/releases"><img src="https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/.github/badge-release.svg" alt="Release v1.6.0"></a>
  <img src="https://img.shields.io/badge/Home%20Assistant-2025.1%2B-41BDF5?style=flat-square&logo=home-assistant&logoColor=white" alt="Home Assistant">
  <a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=mb26-dev&repository=ha-ais-tanker-tracker&category=integration"><img src="https://img.shields.io/badge/HACS-Default-41BDF5?style=flat-square" alt="HACS Default"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License MIT"></a>
  <a href="https://ko-fi.com/mb26dev"><img src="https://img.shields.io/badge/Ko--fi-Buy%20me%20a%20coffee-FF5E5B?style=flat-square&logo=ko-fi&logoColor=white" alt="Buy me a coffee on Ko-fi"></a>
</p>

![Tanker radar on satellite imagery](https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/images/radar-satellite.jpg)

## What it does

AIS Tanker Tracker filters the AIS traffic around you (or around any sea area you choose) down to **tankers only**
(AIS ship types 80-89) and turns them into Home Assistant entities plus a full-screen radar card.

- **Several data sources, merged by MMSI** (details and licences in [Data sources](#data-sources))
  - **Local SDR**: your own receiver with [AIS-catcher](https://github.com/jvde-github/AIS-catcher) + RTL-SDR via MQTT (real time, no internet needed)
  - **[Pelyr](https://pelyr.com)**: free real time stream for non-commercial use (API key)
  - **[Open Waters AIS](https://openwaters.io/ais/)**: free real time stream, personal token without an account
  - **[AISHub](https://www.aishub.net)**: data exchange for station owners who share their own feed
  - **[aisstream.io](https://aisstream.io)**: switched off on **31 December 2026**, no longer contacted
  - When several sources report the same ship: your own receiver first, between the online streams the newest position wins
- **Status per source**: connected / ended / error as sensors, repair hints in Home Assistant and a hint on the card instead of an empty map
- **Tanker classification**: AIS tanker category (general / hazardous cat A-D), size class by length (Coastal/Bunker, Handysize/MR, Panamax/Aframax, Suezmax, VLCC/ULCC)
- **Laden / Ballast estimate** from reported draught vs. ship length
- **Zone events**: `ais_tanker_zone_entered` / `ais_tanker_zone_left` events plus one event entity per zone, for automations without templates
- **Trails**: the track of every ship over the last minutes as a thin line on the card, kept in memory only
- **Search**: find any ship by name, MMSI, IMO or call sign and jump to it
- **Receiver statistics and range diagram**: messages, ships, farthest ship and record of your own receiver, plus a polar plot that shows where your antenna is blind (see [Receiver statistics](#receiver-statistics))
- **Watchlist**: an event when a ship you care about shows up, whatever its type (see [Watchlist](#watchlist))
- **Entities**: one overview sensor with all vessels as attributes, counters for local and global sources, and a `device_tracker` for the nearest N tankers (so they appear on the standard HA map and in automations)
- **Persistent ship database**: ship type, name and dimensions are cached on disk, so tankers are recognised immediately after a restart instead of waiting for the next static AIS message (sent only every 6 minutes)
- **Bundled Lovelace card** `custom:tanker-radar-card`, loaded automatically, no extra resource needed
- **100% UI configuration**: config flow + options flow, no YAML

## 📸 Screenshots

**New ship icons and legend** (since 1.6.0): a coloured ring shows the load state of every tanker

![Ship icons and legend](https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/images/icons-legend.jpg)

**Receiver range** (since 1.6.0): the farthest ship per direction, example data

<img src="https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/images/receiver-range.jpg" width="380" alt="Receiver range">

**Trails and search** (since 1.5.0): where every ship came from, and any ship found by name, MMSI, IMO or call sign

![Trails and search](https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/images/trails-search.jpg)

| Vessel inspector | Dark tactical layer |
|---|---|
| ![Inspector](https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/images/vessel-inspector.jpg) | ![Dark layer](https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/images/radar-dark.jpg) |

| Bathymetry overview | Mobile |
|---|---|
| ![Bathymetry](https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/images/radar-bathymetry.jpg) | <img src="https://raw.githubusercontent.com/mb26-dev/ha-ais-tanker-tracker/main/images/mobile.jpg" width="260" alt="Mobile"> |

The card shows:

- Detailed ship icons turned to the heading, tankers with a ring in the colour of the load state and a wake when moving
- Legend with all icons and colours
- Range diagram of your own receiver
- HUD with live status of every feed (RF / PELYR / OW / AISSTREAM / AISHUB) and counters (total, local, global, laden, ballast)
- A hint on the map when data is missing (for example after the aisstream.io shutdown) instead of an empty map
- Credits of the online sources in the map corner and the data source of every ship in the inspector
- Quick jumps: Home, Andaman & Malacca, Singapore Strait, Strait of Hormuz, Suez Canal, Fit All
- Filters: All / Laden only / Local RF only
- Search field: name, MMSI, IMO or call sign, Enter jumps to the ship
- Trails of the last 60 minutes in the colour of the ship (adjustable, 0 = off)
- Watchlist ships with a star, also when they are no tankers
- Three chart layers: Esri satellite, Esri ocean bathymetry, dark tactical, each with OpenSeaMap seamarks
- Range rings around home (10 / 25 / 50 km)
- Vessel inspector: hull profile with draught gauge, compass with COG / HDG, speed, dimensions, destination, ETA, size class, distance and bearing from home
- Nearest-tankers strip at the bottom
- Visual editor in the dashboard UI
- **Privacy mode** for screenshots: hides home marker, range rings, receiver range, distance and bearing (the map screenshots above were taken with it)

## Installation

### HACS (recommended)

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=mb26-dev&repository=ha-ais-tanker-tracker&category=integration)

1. Open **HACS** in Home Assistant (**Settings > Marketplace** on Home Assistant 2026.11+), search for **AIS Tanker Tracker** and install it.
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → AIS Tanker Tracker**.

<details>
<summary>Not showing up in HACS yet? Add it as a custom repository</summary>

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/mb26-dev/ha-ais-tanker-tracker`, type **Integration**.
2. Install **AIS Tanker Tracker** and restart Home Assistant.

If you added this repository as a custom repository before, you can remove that entry; the installed integration and its settings stay as they are.

</details>

### Manual

Copy `custom_components/ais_tanker` into your `config/custom_components/` folder and restart Home Assistant.

## Configuration

Everything is set in the UI. All fields can be changed later under **Configure**; the integration reloads by itself.

| Option | Description |
|---|---|
| Use local AIS-catcher via MQTT | Subscribe to AIS-catcher JSON messages. Needs the MQTT integration. If MQTT is not set up, this source is skipped with a warning. |
| MQTT topic | Default `ais/#` |
| Pelyr API key | Free key from [dashboard.pelyr.com](https://dashboard.pelyr.com) (starts with `pk_`). Empty = disabled |
| Open Waters AIS token | Free personal token from [openwaters.io/ais/token](https://openwaters.io/ais/token), no account needed. Empty = disabled |
| aisstream.io API key | No longer used since 1 January 2027, see [Data sources](#data-sources). Empty = disabled |
| AISHub username / API key | Only for AISHub members (you need to share your own receiver). Empty = disabled |
| Zones | Sea areas for Pelyr, Open Waters, aisstream.io and AISHub. Empty = 3 degree box around your home location |
| AISHub request interval | Seconds between AISHub requests, minimum 65 (AISHub allows one request per minute) |
| Stale timeout | Ships without an update for this long are removed (default 30 min) |
| Maximum device trackers | Nearest N tankers that get a `device_tracker` (default 50, 0 = none) |
| Device tracker update interval | Minimum seconds between two recorded tracker states, 30-3600 (default 300). Lower = smoother movement on the map, but a faster growing database |
| Watchlist (MMSI) | Up to 200 ships of any type you want to be told about, see [Watchlist](#watchlist). Empty = disabled |
| Create demo tankers | Three simulated tankers in the Strait of Malacca, useful to try the card without any data source |

### Zones

Format: `name:latmin,latmax,lonmin,lonmax`, several zones separated by `;` or new lines.

```text
Singapore:0.9,1.6,103.3,104.6;Hormuz:24.5,27.5,54.5,58.5;Suez:27.5,31.5,32.0,34.0
```

More examples:

```text
Andaman_Malacca:1.0,9.5,97.0,104.5
Rotterdam:51.7,52.2,3.4,4.6
Gulf_of_Mexico:27.0,30.5,-97.5,-88.0
English_Channel:49.5,51.5,-2.0,2.0
```

Pelyr and Open Waters have limits on the area of a free key. The integration cuts your zones down to these limits
automatically: zones nearest to your home location come first, and the first zone that does not fit any more is made
smaller around its point nearest to home. aisstream.io and AISHub use the zones as they are.

### Important: online coverage

The free online feeds get their data mostly from **land-based receivers** (about 40-70 km range each).
Satellite AIS is not included. Busy ports with many volunteers (Singapore, Rotterdam, many European and US coasts)
show lots of ships; remote areas, open ocean and some straits may show **nothing at all**, even though ships are there.
This is a limit of the free data, not of the integration. Your own receiver is the only way to guarantee coverage of your area.

## Data sources

**Every user needs their own key.** The integration has no shared key: you create your own free Pelyr key or Open Waters
token, and the limits of that plan apply to you.

| Source | What you need | Free plan | Licence / credit |
|---|---|---|---|
| Your own receiver | RTL-SDR + antenna, AIS-catcher via MQTT | unlimited, only your own area | your data |
| [Pelyr](https://pelyr.com) | free API key (`pk_…`) from [dashboard.pelyr.com](https://dashboard.pelyr.com) | non-commercial use, 10 boxes and 3.5 million km² per account, 2 connections, static data for up to 50 ships per account | [Pelyr Data Licence 2.0](https://pelyr.com), the Pelyr credit is shown on the card; third party feeds (for example Fintraffic, CC BY 4.0) are credited as Pelyr announces them |
| [Open Waters AIS](https://openwaters.io/ais/) | free personal token from [openwaters.io/ais/token](https://openwaters.io/ais/token) | 2 streams, 50 messages/s, about 20° × 20° (400 square degrees) | licence per source (open government data such as NLOD 2.0 or CC BY 4.0, volunteer receivers ODbL); credit "Open Waters AIS" on the card |
| [AISHub](https://www.aishub.net) | your own receiver shared with AISHub | 1 request per minute | "Data: AISHub contributors" |
| [aisstream.io](https://aisstream.io) | existing API key | **switched off on 31 December 2026** | – |

How the integration uses them:

- **Pelyr** streams positions (AIS types 1, 2, 3, 18, 19) for your zones. Ship type and name come from separate static
  messages, which the free plan only delivers for a list of up to 50 ships. The integration therefore takes the ship type
  from its own ship database, your receiver and Open Waters first, and asks Pelyr only for ships whose type is still
  unknown, 50 at a time in rotation (class A transponders and moving ships first). The key is sent in the
  `Authorization` header only, never in a URL. Pelyr data is only shown in your Home Assistant and left out of the
  diagnostics file, because the licence does not allow passing it on.
- **Open Waters AIS** speaks the aisstream.io protocol on `wss://ais.openwaters.io/v0/stream`.
- **aisstream.io** stopped on 31 December 2026. The integration does not connect to it any more, the source status shows
  `ended`, a repair hint asks you to remove an old key, and the card shows a hint instead of an empty map.
- Each stream has a status sensor (`disabled`, `connecting`, `connected`, `ended`, `error`). A rejected key or token
  stops that source and creates a repair issue; saving the options reconnects.

All credits for the data currently on the map are shown in the map corner, and the inspector names the source of each
ship. Both stream services offer more if you contribute your own receiver (Pelyr community access, Open Waters
contributor tier).

## Your own receiver (recommended)

Hardware: RTL-SDR stick (for example RTL-SDR Blog V4) + a VHF marine antenna (162 MHz), as high as possible with a clear view to the sea.

1. Install the **AIS-catcher** Home Assistant app (add-on) and pass the USB stick through
2. Enable MQTT output with the **JSON_FULL** message format, topic for example `ais/data`, using the Home Assistant MQTT broker
3. Keep **Use local AIS-catcher via MQTT** enabled in the integration with topic `ais/#`

AIS-catcher equivalent settings:

```text
-Q mqtt://USER:PASSWORD@core-mosquitto:1883 TOPIC ais/data MSGFORMAT JSON_FULL
```

Tip: feed your station to AISHub as well. Station owners get an AISHub API key in return, which adds a second global source.

### Other vessels from your own receiver

Your receiver hears much more than tankers: ferries, speed boats, cargo ships, fishing boats and yachts. Since 1.3.0
the integration keeps these ships too (only from your own SDR, never from the global feeds) and the radar card shows
them on demand with the **Other Vessels** button. Each category has its own top-view ship icons and colour:

| Category | AIS ship types | Colour |
|---|---|---|
| Ferry / Passenger | 60-69 | blue |
| High speed craft | 20-29, 40-49 | violet |
| Cargo | 70-79 | orange |
| Fishing | 30 | green |
| Sailing / Pleasure | 36, 37 | white |
| Pilot / Tug / Service | 31-34, 50-59 | yellow |
| Military | 35 | grey |
| Other / Unknown | 90-99, not sent yet | blue / light grey |

Click a ship for name, flag, speed, course, length, destination and when it was last heard. Base stations and aids to
navigation are not shown. Other vessels never create device trackers, sensors or zone events.

### Receiver statistics

With **Use local AIS-catcher via MQTT** on, the integration counts what your own receiver hears:

- **Messages and ships today**, **farthest ship today** and the **record range** as sensors
- **Range** button on the card: the farthest ship per 10 degree direction of the last 7 days, today as a yellow line.
  Empty directions show where hills, buildings or the antenna position block the signal, or where no ships are.

A distance counts when a second report of the same ship within 30 minutes confirms it. Messages repeated by another
station, base stations and positions more than 500 km away do not count. The statistics start with version 1.6.0 and
are kept over restarts. If you move your home location by more than 1 km, the ranges start again.

## Entities

| Entity | Content |
|---|---|
| `sensor.ais_tanker_overview` | Number of active tankers. Attributes: `vessels` (list with all data, up to 500), `other_vessels` (non tanker ships from your own SDR, up to 200) and `other_vessels_count`, `watchlist_vessels` / `watchlist_count` / `watchlist_size`, counters per source, `sources` (status of every stream), `attributions`, feed status of MQTT / AISHub |
| `sensor.ais_tanker_receiver_messages_today`, `sensor.ais_tanker_receiver_vessels_today` | AIS messages and different ships heard by your own receiver since midnight |
| `sensor.ais_tanker_receiver_farthest_today`, `sensor.ais_tanker_receiver_record_range` | Distance to the farthest ship of today and ever, with `name`, `mmsi` and `time` |
| `sensor.ais_tanker_local_count` | Tankers received by the local SDR |
| `sensor.ais_tanker_global_count` | Tankers from Pelyr, Open Waters, aisstream.io and AISHub |
| `sensor.ais_tanker_pelyr_status`, `sensor.ais_tanker_open_waters_status`, `sensor.ais_tanker_aisstream_status` | State of each stream: `disabled`, `connecting`, `connected`, `ended` or `error`, with details, message counter and last message as attributes (diagnostic entities) |
| `device_tracker.ais_tanker_<mmsi>` | Nearest N tankers with position, name, IMO, call sign, type, size class, speed, course, heading, draught, load state, dimensions, destination, ETA, distance and bearing from home, source, last seen, zones |
| `event.ais_tanker_zone_<zone>` | One per configured zone. Fires `entered` / `left` with the tanker data as attributes (see [Zone events](#zone-events)) |

Example automation trigger: a laden VLCC within 25 km.

```yaml
triggers:
  - trigger: template
    value_template: >
      {{ state_attr('sensor.ais_tanker_overview', 'vessels')
         | selectattr('vessel_class', 'search', 'VLCC')
         | selectattr('load_status', 'eq', 'Laden')
         | selectattr('distance_km', 'le', 25)
         | list | count > 0 }}
```

## Watchlist

Enter up to 200 MMSIs in the option **Watchlist (MMSI)**, one per line or separated by commas. The ships can be of any
type and are kept from every source you use. On the card they get a star, and the event `ais_tanker_watchlist_seen`
fires when one of them shows up. It does not fire again while the ship stays in sight, and not during the first
5 minutes after a start.

```yaml
alias: Watchlist ship in sight
triggers:
  - trigger: event
    event_type: ais_tanker_watchlist_seen
actions:
  - action: persistent_notification.create
    data:
      message: "{{ trigger.event.data.name }} is in sight ({{ trigger.event.data.category_label }})"
mode: queued
```

The event data has `mmsi`, `name`, `category`, `category_label`, `lat`, `lon`, `speed_knots`, `course`, `destination`,
`source`, `last_seen` and more, but never a distance or bearing from your home.

An online source only reports what its stations hear in your zones. A ship far outside of them does not show up.

## Zone events

When a tanker enters or leaves one of the configured [zones](#zones), the integration fires a Home Assistant event.
Zones can overlap; a tanker inside two zones fires one event per zone.

| Event | When |
|---|---|
| `ais_tanker_zone_entered` | A tanker is now inside the zone |
| `ais_tanker_zone_left` | A tanker is no longer inside the zone |

Event data:

| Field | Example |
|---|---|
| `zone` | `Singapore` (zone name as configured) |
| `mmsi`, `name` | `563123456`, `OCEAN STAR` |
| `load_status` | `Laden`, `Ballast`, `Partial / Transit` or `Unknown` |
| `vessel_class` | `Coastal / Bunker Tanker`, `Handysize / MR Tanker`, `Panamax / Aframax`, `Suezmax`, `VLCC / ULCC Supertanker` |
| `vessel_type_code`, `vessel_type_label` | `81`, `Tanker (Hazardous Cat A)` |
| `draught_m`, `speed_knots`, `course`, `destination` | `15.1`, `12.3`, `95.0`, `SINGAPORE` |
| `lat`, `lon`, `source` | position of the tanker, `local_sdr` / `pelyr` / `open_waters` / `aisstream` / `aishub` / `demo` |
| `reason` | `moved` = crossed the zone border, `appeared` = first seen inside the zone, `lost` = no more data (stale timeout, out of coverage) |

Good to know:

- Every tanker in the feeds counts, not only the nearest ones with a `device_tracker`.
- After a Home Assistant start or a reload, tankers that are already inside a zone during the first 5 minutes do **not**
  fire `entered`, so a restart does not trigger all your zone automations. Leaving is always reported.
- Use `reason: moved` in the event data if you only want real border crossings.

Example: notification when a laden tanker enters the Singapore zone.

```yaml
alias: Laden tanker entered Singapore
triggers:
  - trigger: event
    event_type: ais_tanker_zone_entered
    event_data:
      zone: Singapore
      load_status: Laden
actions:
  - action: persistent_notification.create
    data:
      title: "Tanker entered {{ trigger.event.data.zone }}"
      message: >
        {{ trigger.event.data.name }} (MMSI {{ trigger.event.data.mmsi }}),
        {{ trigger.event.data.vessel_class }}, {{ trigger.event.data.load_status }},
        heading to {{ trigger.event.data.destination or 'unknown' }}
mode: queued
```

### Event entities

Each zone also gets an event entity (`event.ais_tanker_zone_singapore` for the zone `Singapore`) on the
AIS Tanker Tracker device. It fires the event types `entered` and `left` with the same data as attributes, so you can
pick it in the automation editor without typing an event name:

```yaml
alias: Tanker left Hormuz
triggers:
  - trigger: state
    entity_id: event.ais_tanker_zone_hormuz
    not_from: unavailable
conditions:
  - condition: state
    entity_id: event.ais_tanker_zone_hormuz
    attribute: event_type
    state: left
actions:
  - action: persistent_notification.create
    data:
      message: "{{ trigger.to_state.attributes.name }} left the Strait of Hormuz"
mode: queued
```

Removing a zone in the options also removes its event entity.

## Database size

The integration is built to keep the recorder small:

- The `vessels` list of the overview sensor and its message counters are excluded from the recorder, and the sensor is
  written at most every 30 seconds.
- Device trackers write a new state at most every 5 minutes (plus a 30 minute heartbeat), and their fast-changing
  attributes (speed, course, heading, distance, bearing, last seen) are not recorded. The interval can be changed in
  the options (**Device tracker update interval**, 30-3600 seconds).

If you do not need tanker history at all, you can exclude the entities completely in `configuration.yaml`:

```yaml
recorder:
  exclude:
    entity_globs:
      - device_tracker.ais_tanker_*
      - sensor.ais_tanker_*
```

## Radar card

The card is shipped with the integration and registered automatically (`/ais_tanker_static/tanker-radar-card.js`).
Add it with the card picker (**AIS Tanker Radar Card**) or in YAML. Works best in a **Panel** view:

```yaml
type: custom:tanker-radar-card
entity: sensor.ais_tanker_overview
title: AIS Tanker Radar
map_height: calc(100vh - 110px)
default_layer: satellite
default_zoom: 9
show_range_rings: true
show_vessel_list: true
auto_fit: true
privacy_mode: false
show_other_vessels: false
trail_minutes: 60
```

| Option | Default | Description |
|---|---|---|
| `entity` | `sensor.ais_tanker_overview` | Overview sensor |
| `title` | `AIS Tanker Radar` | Title in the HUD |
| `map_height` | `620px` | Any CSS height, for example `80vh` |
| `default_layer` | `satellite` | `satellite`, `bathymetry` or `dark` |
| `default_zoom` | `9` | Start zoom |
| `center` | home | Optional start position `[lat, lon]` |
| `focus_mmsi` | - | Optional: open the inspector for this ship on load |
| `show_range_rings` | `true` | Range rings around home |
| `show_vessel_list` | `true` | Nearest-tankers strip (sorted by name in privacy mode) |
| `auto_fit` | `true` | Zoom to all tankers if none is near home |
| `privacy_mode` | `false` | Hide home marker, range rings, receiver range, distance and bearing |
| `show_other_vessels` | `false` | Start with the other vessels (ferries, cargo, boats from your own SDR) shown. The **Other Vessels** button switches them on and off; the choice is remembered per browser |
| `trail_minutes` | `60` | Length of the trails in minutes, `0` switches them off, up to `180`. After a restart of Home Assistant the trails start empty |

If you used an earlier manual copy of the card, remove its dashboard resource to avoid loading it twice.

## Laden / ballast estimate

AIS does not transmit the cargo state. The integration compares the reported draught with the ship length
(draught / length ratio). Small tankers (< 120 m) use different thresholds than large ones. The result is an
estimate: crews do not always update the draught, so treat it as an indication, not a fact.

## Privacy and data

- The integration only contacts the online sources you configured: Pelyr, Open Waters AIS and aisstream.io (subscriptions with your zones, cut to the plan limits) and AISHub (zone requests).
- The trails are kept in memory only and never written to disk. The watchlist is redacted in the diagnostics file.
- The receiver statistics (distances, no positions of ships) are stored in `.storage/ais_tanker.receiver_stats` and never leave your Home Assistant. The diagnostics file only has the message and ship counters.
- API keys and tokens never appear in URLs, logs or the diagnostics file.
- The card and the bundled Leaflet 1.9.4 library are served by the integration itself; no code is loaded from a CDN. Only the map tiles come from Esri and OpenSeaMap.
- Your API keys are stored in the Home Assistant config entry.
- The persistent ship cache lives in `.storage/ais_tanker.static_cache` (ship type, name, dimensions; entries expire after 14 days).

## Support

If the radar card keeps an eye on the tankers off your coast, a coffee keeps the project afloat. ☕🚢

<a href="https://ko-fi.com/mb26dev"><img src="https://ko-fi.com/img/githubbutton_sm.svg" alt="Support me on Ko-fi"></a>

A star on GitHub, a bug report or a screenshot of your radar helps just as much. Thank you!

## Troubleshooting

- **Settings > Devices & services > AIS Tanker Tracker > ⋮ > Download diagnostics** creates a file for bug reports.
  It contains feed status, counters and a few sample vessels, but no API keys, no zone coordinates and no distance or
  bearing from your home.
- Please attach it to an [issue](https://github.com/mb26-dev/ha-ais-tanker-tracker/issues) together with a short description.

The integration is available in English and German.

## Disclaimer

For hobby and information use only. **Not for navigation.** AIS data can be incomplete, delayed or wrong.
Map tiles: Esri (World Imagery, Ocean, Dark Gray Canvas) and OpenSeaMap; please respect their terms of use.
This project is not affiliated with Pelyr, Open Waters AIS, aisstream.io, AISHub, Esri, OpenSeaMap or AIS-catcher.

## License

[MIT](LICENSE)
