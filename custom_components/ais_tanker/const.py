"""Constants for the AIS Tanker Tracker integration."""

from __future__ import annotations

import logging
from typing import Any, Final

DOMAIN: Final = "ais_tanker"
LOGGER: Final = logging.getLogger(__package__)

# Bundled Lovelace card, served by the integration itself
CARD_FILENAME: Final = "tanker-radar-card.js"
CARD_URL_BASE: Final = "/ais_tanker_static"

DEFAULT_TITLE: Final = "AIS Tanker Tracker"
INTEGRATION_VERSION: Final = "1.6.0"

# ---------------------------------------------------------------------------
# Config / options keys
# ---------------------------------------------------------------------------
CONF_ENABLE_MQTT: Final = "enable_mqtt"
CONF_MQTT_TOPIC: Final = "mqtt_topic"
CONF_AISHUB_API_KEY: Final = "aishub_api_key"
CONF_AISSTREAM_API_KEY: Final = "aisstream_api_key"
CONF_PELYR_API_KEY: Final = "pelyr_api_key"
CONF_OPENWATERS_TOKEN: Final = "openwaters_token"
CONF_AISHUB_ZONES: Final = "aishub_zones"
CONF_AISHUB_SCAN_INTERVAL: Final = "aishub_scan_interval"
CONF_STALE_TIMEOUT_MINUTES: Final = "stale_timeout_minutes"
CONF_MAX_TRACKED_VESSELS: Final = "max_tracked_vessels"
CONF_ENABLE_DEMO_VESSELS: Final = "enable_demo_vessels"
CONF_TRACKER_MIN_WRITE_SECONDS: Final = "tracker_min_write_seconds"
CONF_WATCHLIST: Final = "watchlist"

DEFAULT_ENABLE_MQTT: Final = True
DEFAULT_MQTT_TOPIC: Final = "ais/#"
DEFAULT_AISHUB_API_KEY: Final = ""
DEFAULT_AISSTREAM_API_KEY: Final = ""
DEFAULT_PELYR_API_KEY: Final = ""
DEFAULT_OPENWATERS_TOKEN: Final = ""
DEFAULT_AISHUB_ZONES: Final = ""
DEFAULT_AISHUB_SCAN_INTERVAL: Final = 90
DEFAULT_STALE_TIMEOUT_MINUTES: Final = 30
DEFAULT_MAX_TRACKED_VESSELS: Final = 50
DEFAULT_ENABLE_DEMO_VESSELS: Final = False
# Entries created before 1.2.5 do not have this option and fall back to it
DEFAULT_TRACKER_MIN_WRITE_SECONDS: Final = 300
DEFAULT_WATCHLIST: Final = ""

DEFAULT_OPTIONS: Final[dict[str, Any]] = {
    CONF_ENABLE_MQTT: DEFAULT_ENABLE_MQTT,
    CONF_MQTT_TOPIC: DEFAULT_MQTT_TOPIC,
    CONF_AISHUB_API_KEY: DEFAULT_AISHUB_API_KEY,
    CONF_AISSTREAM_API_KEY: DEFAULT_AISSTREAM_API_KEY,
    CONF_PELYR_API_KEY: DEFAULT_PELYR_API_KEY,
    CONF_OPENWATERS_TOKEN: DEFAULT_OPENWATERS_TOKEN,
    CONF_AISHUB_ZONES: DEFAULT_AISHUB_ZONES,
    CONF_AISHUB_SCAN_INTERVAL: DEFAULT_AISHUB_SCAN_INTERVAL,
    CONF_STALE_TIMEOUT_MINUTES: DEFAULT_STALE_TIMEOUT_MINUTES,
    CONF_MAX_TRACKED_VESSELS: DEFAULT_MAX_TRACKED_VESSELS,
    CONF_ENABLE_DEMO_VESSELS: DEFAULT_ENABLE_DEMO_VESSELS,
    CONF_TRACKER_MIN_WRITE_SECONDS: DEFAULT_TRACKER_MIN_WRITE_SECONDS,
    CONF_WATCHLIST: DEFAULT_WATCHLIST,
}

# Limits for the UI
MIN_STALE_TIMEOUT_MINUTES: Final = 1
MAX_STALE_TIMEOUT_MINUTES: Final = 1440
MAX_TRACKED_LIMIT: Final = 500
MAX_SCAN_INTERVAL: Final = 3600
MIN_TRACKER_WRITE_SECONDS: Final = 30
MAX_TRACKER_WRITE_SECONDS: Final = 3600

# ---------------------------------------------------------------------------
# AISHub
# ---------------------------------------------------------------------------
AISHUB_URL: Final = "https://data.aishub.net/ws.php"
AISHUB_MIN_INTERVAL_SECONDS: Final = 65
AISHUB_REQUEST_TIMEOUT_SECONDS: Final = 30
AISHUB_RATE_LIMIT_BACKOFF_FACTOR: Final = 2

AISHUB_STATUS_OK: Final = "ok"
AISHUB_STATUS_DISABLED: Final = "disabled"
AISHUB_STATUS_RATE_LIMITED: Final = "rate_limited"
AISHUB_STATUS_PENDING: Final = "pending"

# ---------------------------------------------------------------------------
# aisstream.io (websocket, real time)
# ---------------------------------------------------------------------------
AISSTREAM_URL: Final = "wss://stream.aisstream.io/v0/stream"
AISSTREAM_DEFAULT_BOX_DEG: Final = 3.0
AISSTREAM_MESSAGE_TYPES: Final[tuple[str, ...]] = (
    "PositionReport",
    "StandardClassBPositionReport",
    "ExtendedClassBPositionReport",
    "ShipStaticData",
    "StaticDataReport",
)

# aisstream.io switches the free stream off on 31 December 2026; existing keys
# stop working. From this moment (UTC) the integration no longer connects.
AISSTREAM_END_TIMESTAMP: Final = 1798761600.0  # 2027-01-01T00:00:00Z
AISSTREAM_END_DATE: Final = "31 December 2026"
# Consecutive failed connects (no message received) after which aisstream.io
# is given up until the next reload, instead of reconnecting forever
AISSTREAM_MAX_FAILED_CONNECTS: Final = 20

# ---------------------------------------------------------------------------
# Stream sources: common states
# ---------------------------------------------------------------------------
STREAM_STATE_DISABLED: Final = "disabled"
STREAM_STATE_CONNECTING: Final = "connecting"
STREAM_STATE_CONNECTED: Final = "connected"
STREAM_STATE_ENDED: Final = "ended"
STREAM_STATE_ERROR: Final = "error"
STREAM_STATES: Final[tuple[str, ...]] = (
    STREAM_STATE_DISABLED,
    STREAM_STATE_CONNECTING,
    STREAM_STATE_CONNECTED,
    STREAM_STATE_ENDED,
    STREAM_STATE_ERROR,
)
# Kept for compatibility (older names of the aisstream.io states)
AISSTREAM_STATUS_DISABLED: Final = STREAM_STATE_DISABLED
AISSTREAM_STATUS_CONNECTING: Final = STREAM_STATE_CONNECTING
AISSTREAM_STATUS_CONNECTED: Final = STREAM_STATE_CONNECTED

STREAM_BACKOFF_MIN_SECONDS: Final = 5
STREAM_BACKOFF_MAX_SECONDS: Final = 300
STREAM_STABLE_SECONDS: Final = 60
STREAM_HEARTBEAT_SECONDS: Final = 30

# ---------------------------------------------------------------------------
# Pelyr (wss://stream.pelyr.com/v1/stream)
# ---------------------------------------------------------------------------
PELYR_URL: Final = "wss://stream.pelyr.com/v1/stream"
PELYR_NAME: Final = "Pelyr"
PELYR_WELCOME_TIMEOUT_SECONDS: Final = 10
PELYR_POSITION_SUB_ID: Final = "positions"
PELYR_STATIC_SUB_ID: Final = "static"
PELYR_POSITION_MSG_TYPES: Final[tuple[int, ...]] = (1, 2, 3, 18, 19)
PELYR_STATIC_MSG_TYPES: Final[tuple[int, ...]] = (5, 24)
# Free plan defaults (the welcome frame has the real values, 0 = unlimited)
PELYR_DEFAULT_MAX_BOXES: Final = 10
PELYR_DEFAULT_MAX_AREA_KM2: Final = 3_500_000.0
PELYR_DEFAULT_MAX_MMSI: Final = 50
# Keep a little head room below the area limit (rounding on the server)
PELYR_AREA_HEADROOM: Final = 0.97
# Static data rotation: how often the MMSI list is updated, how long one MMSI
# stays in the list (type 5 is sent every 6 minutes), and when a vessel that
# did not answer may be asked again
PELYR_STATIC_UPDATE_SECONDS: Final = 120
PELYR_STATIC_HOLD_SECONDS: Final = 15 * 60
PELYR_STATIC_RETRY_SECONDS: Final = 6 * 3600
# Close codes (see the Pelyr protocol reference)
PELYR_CLOSE_TOO_MANY_CONNECTIONS: Final = 4005
PELYR_CLOSE_KEY_REVOKED: Final = 4011
PELYR_CLOSE_SERVER_RESTART: Final = 4012
PELYR_CLOSE_SUBSCRIPTION_TOO_LARGE: Final = 4014
PELYR_RESTART_DELAY_MIN_SECONDS: Final = 5
PELYR_RESTART_DELAY_MAX_SECONDS: Final = 30
PELYR_TOO_MANY_CONNECTIONS_DELAY_SECONDS: Final = 120
PELYR_ATTRIBUTION_FALLBACK: Final = "AIS data from Pelyr (pelyr.com), Pelyr Data Licence 2.0"

# ---------------------------------------------------------------------------
# Open Waters AIS (aisstream.io compatible endpoint)
# ---------------------------------------------------------------------------
OPENWATERS_URL: Final = "wss://ais.openwaters.io/v0/stream"
OPENWATERS_NAME: Final = "Open Waters"
# Personal token: about 20 x 20 degrees (400 square degrees) per stream
OPENWATERS_MAX_AREA_SQDEG: Final = 400.0
OPENWATERS_AREA_HEADROOM: Final = 0.98
OPENWATERS_ATTRIBUTION: Final = (
    "AIS data from Open Waters AIS (openwaters.io/ais): open government feeds and "
    "volunteer receivers, licence per source"
)

# Shared key in hass.data to keep the AISHub rate limit across reloads
DATA_AISHUB_LAST_REQUEST: Final = "aishub_last_request_monotonic"

# ---------------------------------------------------------------------------
# Coordinator tuning
# ---------------------------------------------------------------------------
COORDINATOR_INTERVAL_SECONDS: Final = 15
PUSH_DEBOUNCE_SECONDS: Final = 5
# The overview sensor carries all ships as attributes (several hundred KB) and every
# state write goes to every connected browser, so it is written less often
OVERVIEW_MIN_WRITE_SECONDS: Final = 30
# Receiver statistics change with every message, keep the recorder small
RECEIVER_MIN_WRITE_SECONDS: Final = 60
# Device trackers: minimum seconds between two recorded state changes (default,
# configurable with CONF_TRACKER_MIN_WRITE_SECONDS), and a heartbeat write even
# when nothing relevant changed (keeps the recorder small). The heartbeat is
# never shorter than the configured minimum interval.
TRACKER_MIN_WRITE_SECONDS: Final = DEFAULT_TRACKER_MIN_WRITE_SECONDS
TRACKER_HEARTBEAT_SECONDS: Final = 1800
MAX_RAW_CACHE: Final = 5000
MAX_REJECTED_CACHE: Final = 20000
REJECTED_TTL_SECONDS: Final = 6 * 3600
MAX_OVERVIEW_VESSELS: Final = 500
# Other (non tanker) vessels heard by the local SDR: ferries, passenger and
# cargo ships, fishing boats, yachts. Kept only for the card's optional layer.
MAX_OTHER_CACHE: Final = 1000
MAX_OVERVIEW_OTHER_VESSELS: Final = 200

# ---------------------------------------------------------------------------
# Zone events
# ---------------------------------------------------------------------------
# Home Assistant bus events, fired when a tanker enters or leaves one of the
# configured zones
EVENT_ZONE_ENTERED: Final = "ais_tanker_zone_entered"
EVENT_ZONE_LEFT: Final = "ais_tanker_zone_left"
# Event types of the event entities (one entity per zone)
ZONE_EVENT_TYPE_ENTERED: Final = "entered"
ZONE_EVENT_TYPE_LEFT: Final = "left"
# Why a transition happened:
#   moved    - the tanker crossed the zone border
#   appeared - the tanker was not tracked before and showed up inside the zone
#   lost     - the tanker was inside the zone and is no longer tracked
#              (stale timeout, out of coverage, or no longer a tanker)
ZONE_REASON_MOVED: Final = "moved"
ZONE_REASON_APPEARED: Final = "appeared"
ZONE_REASON_LOST: Final = "lost"
# After a start or reload the feeds fill up again. During this window tankers
# that show up inside a zone do not fire "entered" (reason appeared), so a
# restart does not trigger every zone automation.
ZONE_EVENT_WARMUP_SECONDS: Final = 300
# Dispatcher signal for the event entities, formatted with the config entry id
SIGNAL_ZONE_EVENT: Final = "ais_tanker_zone_event_{entry_id}"

# ---------------------------------------------------------------------------
# Watchlist
# ---------------------------------------------------------------------------
# Bus event fired when a ship of the watchlist shows up (any ship type, any
# source). The data holds the ship and its position, never a distance or a
# bearing from home.
EVENT_WATCHLIST_SEEN: Final = "ais_tanker_watchlist_seen"
WATCHLIST_REASON_APPEARED: Final = "appeared"
MAX_WATCHLIST: Final = 200
MAX_OVERVIEW_WATCHLIST: Final = MAX_WATCHLIST

# ---------------------------------------------------------------------------
# Trails (recent track of each ship, memory only, never in the recorder)
# ---------------------------------------------------------------------------
TRAIL_MAX_MINUTES: Final = 180
TRAIL_DEFAULT_MINUTES: Final = 60
# A new point is kept at most every 30 s and only when the ship moved 25 m
TRAIL_MIN_SPACING_SECONDS: Final = 30
TRAIL_MIN_MOVE_M: Final = 25.0
# A jump faster than this (bad position, two ships with one MMSI) starts a
# new trail instead of drawing a line across the map
TRAIL_MAX_SPEED_KNOTS: Final = 60.0
TRAIL_JUMP_MIN_M: Final = 2000.0
TRAIL_MAX_POINTS: Final = TRAIL_MAX_MINUTES * 60 // TRAIL_MIN_SPACING_SECONDS
TRAIL_MAX_VESSELS: Final = 2000
# Websocket command the card uses to read the trails of the visible ships
WS_TYPE_TRAILS: Final = "ais_tanker/trails"
WS_TRAILS_MAX_MMSI: Final = 2000

# ---------------------------------------------------------------------------
# Statistics of the local receiver
# ---------------------------------------------------------------------------
WS_TYPE_RANGE: Final = "ais_tanker/range"
RANGE_SECTORS: Final = 36
RANGE_DAYS: Final = 7
# VHF reaches a few hundred km in rare weather, everything above is a wrong position
RANGE_MAX_KM: Final = 500.0
# A range counts when a second report of the ship within this time confirms it
RANGE_CONFIRM_SECONDS: Final = 1800
RANGE_MAX_SPEED_KNOTS: Final = 60.0
RANGE_JUMP_MIN_KM: Final = 2.0
RECEIVER_MAX_VESSELS: Final = 5000
RECEIVER_HOME_MOVED_KM: Final = 1.0
RECEIVER_STORAGE_VERSION: Final = 1
RECEIVER_STORAGE_KEY: Final = "ais_tanker.receiver_stats"
RECEIVER_SAVE_DELAY_SECONDS: Final = 300

# Persistent cache of static vessel data (survives restarts and reloads)
STORAGE_VERSION: Final = 1
STORAGE_KEY: Final = "ais_tanker.static_cache"
STORAGE_SAVE_DELAY_SECONDS: Final = 120
STATIC_TTL_SECONDS: Final = 14 * 86400
MAX_STATIC_CACHE: Final = 10000
STATIC_FIELDS: Final = (
    "shiptype",
    "shipname",
    "callsign",
    "imo",
    "destination",
    "draught",
    "eta",
    "to_bow",
    "to_stern",
    "to_port",
    "to_starboard",
)

# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------
SOURCE_LOCAL: Final = "local_sdr"
SOURCE_AISSTREAM: Final = "aisstream"
SOURCE_AISHUB: Final = "aishub"
SOURCE_DEMO: Final = "demo"
SOURCE_PELYR: Final = "pelyr"
SOURCE_OPENWATERS: Final = "open_waters"
# Stream sources in display order
STREAM_SOURCES: Final[tuple[str, ...]] = (SOURCE_PELYR, SOURCE_OPENWATERS, SOURCE_AISSTREAM)
STREAM_SOURCE_NAMES: Final[dict[str, str]] = {
    SOURCE_PELYR: PELYR_NAME,
    SOURCE_OPENWATERS: OPENWATERS_NAME,
    SOURCE_AISSTREAM: "aisstream.io",
}

# Repair issues
ISSUE_AISSTREAM_SHUTDOWN: Final = "aisstream_shutdown"
ISSUE_AISSTREAM_ENDED: Final = "aisstream_ended"
ISSUE_STREAM_FAILED: Final = "stream_failed_{source}"
DOCS_DATA_SOURCES_URL: Final = "https://github.com/mb26-dev/ha-ais-tanker-tracker#data-sources"

# ---------------------------------------------------------------------------
# AIS semantics
# ---------------------------------------------------------------------------
TANKER_TYPE_MIN: Final = 80
TANKER_TYPE_MAX: Final = 89

TANKER_TYPE_LABELS: Final[dict[int, str]] = {
    80: "Tanker (General)",
    81: "Tanker (Hazardous Cat A)",
    82: "Tanker (Hazardous Cat B)",
    83: "Tanker (Hazardous Cat C)",
    84: "Tanker (Hazardous Cat D)",
    85: "Tanker (Reserved)",
    86: "Tanker (Reserved)",
    87: "Tanker (Reserved)",
    88: "Tanker (Reserved)",
    89: "Tanker (No Additional Info)",
}

# Ship MMSIs start with a Maritime Identification Digit 2..7; base stations
# (00MID..), group calls (0MID..), SAR aircraft (111MID..), AtoN (99MID..) and
# SART / MOB devices (97x..) are not ships
SHIP_MMSI_MIN: Final = 200_000_000
SHIP_MMSI_MAX: Final = 799_999_999

# Categories of other vessels (key, label) for AIS ship type codes
OTHER_CATEGORY_UNKNOWN: Final = "unknown"
OTHER_TYPE_CATEGORIES: Final[dict[int, tuple[str, str]]] = {
    30: ("fishing", "Fishing"),
    31: ("service", "Towing"),
    32: ("service", "Towing (large)"),
    33: ("service", "Dredging / underwater ops"),
    34: ("service", "Diving ops"),
    35: ("military", "Military ops"),
    36: ("leisure", "Sailing"),
    37: ("leisure", "Pleasure craft"),
    50: ("service", "Pilot vessel"),
    51: ("service", "Search and rescue"),
    52: ("service", "Tug"),
    53: ("service", "Port tender"),
    54: ("service", "Anti-pollution"),
    55: ("service", "Law enforcement"),
    58: ("service", "Medical transport"),
    59: ("service", "Noncombatant ship"),
}
OTHER_RANGE_CATEGORIES: Final[tuple[tuple[int, int, str, str], ...]] = (
    (20, 29, "high_speed", "Wing in ground"),
    (40, 49, "high_speed", "High speed craft"),
    (60, 69, "passenger", "Passenger / ferry"),
    (70, 79, "cargo", "Cargo"),
    (90, 99, "other", "Other type"),
)

NAV_STATUS_LABELS: Final[dict[int, str]] = {
    0: "Under way using engine",
    1: "At anchor",
    2: "Not under command",
    3: "Restricted manoeuvrability",
    4: "Constrained by her draught",
    5: "Moored",
    6: "Aground",
    7: "Engaged in fishing",
    8: "Under way sailing",
    9: "Reserved (HSC)",
    10: "Reserved (WIG)",
    11: "Power-driven vessel towing astern",
    12: "Power-driven vessel pushing ahead or towing alongside",
    13: "Reserved",
    14: "AIS-SART / MOB / EPIRB active",
    15: "Undefined",
}
NAV_STATUS_UNKNOWN: Final = "Unknown"

VESSEL_CLASS_UNKNOWN: Final = "Unknown"
LOAD_STATUS_LADEN: Final = "Laden"
LOAD_STATUS_BALLAST: Final = "Ballast"
LOAD_STATUS_PARTIAL: Final = "Partial / Transit"
LOAD_STATUS_UNKNOWN: Final = "Unknown"

# Load estimation: draught / length ratio, separate thresholds for small
# coastal / bunker tankers (fuller hull form, deeper relative draught).
SMALL_TANKER_LENGTH_M: Final = 120
LADEN_RATIO_SMALL: Final = 0.065
BALLAST_RATIO_SMALL: Final = 0.050
LADEN_RATIO_LARGE: Final = 0.055
BALLAST_RATIO_LARGE: Final = 0.042

# AIS "not available" markers
AIS_LAT_NA: Final = 91.0
AIS_LON_NA: Final = 181.0
AIS_SPEED_NA: Final = 102.3
AIS_COURSE_NA: Final = 360.0
AIS_HEADING_NA: Final = 511

# ---------------------------------------------------------------------------
# Demo vessels (Andaman Sea / Strait of Malacca)
# ---------------------------------------------------------------------------
DEMO_LOOP_SECONDS: Final = 3 * 3600
DEMO_VESSELS: Final[tuple[dict[str, Any], ...]] = (
    {
        "mmsi": 563999001,
        "shipname": "DEMO ANDAMAN STAR",
        "shiptype": 80,
        "imo": 9900011,
        "callsign": "9VDM1",
        "destination": "PHUKET",
        "draught": 8.5,
        "eta_offset_hours": 6,
        "to_bow": 140,
        "to_stern": 40,
        "to_port": 16,
        "to_starboard": 16,
        "status": 0,
        "speed": 11.4,
        "course": 200.0,
        "heading": 199,
        "start_lat": 7.80,
        "start_lon": 98.10,
    },
    {
        "mmsi": 533999002,
        "shipname": "DEMO MALACCA PIONEER",
        "shiptype": 81,
        "imo": 9900023,
        "callsign": "9MDM2",
        "destination": "SINGAPORE",
        "draught": 16.1,
        "eta_offset_hours": 30,
        "to_bow": 230,
        "to_stern": 44,
        "to_port": 24,
        "to_starboard": 24,
        "status": 0,
        "speed": 13.2,
        "course": 135.0,
        "heading": 134,
        "start_lat": 4.10,
        "start_lon": 99.95,
    },
    {
        "mmsi": 567999003,
        "shipname": "DEMO PENANG SPIRIT",
        "shiptype": 89,
        "imo": 9900035,
        "callsign": "HSDM3",
        "destination": "PENANG",
        "draught": 5.8,
        "eta_offset_hours": 2,
        "to_bow": 70,
        "to_stern": 25,
        "to_port": 8,
        "to_starboard": 8,
        "status": 1,
        "speed": 0.1,
        "course": 45.0,
        "heading": 40,
        "start_lat": 5.36,
        "start_lon": 100.38,
    },
)
