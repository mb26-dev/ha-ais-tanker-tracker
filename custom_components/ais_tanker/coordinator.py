"""Data coordinator for the AIS Tanker Tracker integration.

Merges these sources per MMSI:
  * local AIS-catcher JSON messages received via MQTT (push, preferred)
  * the websocket streams Pelyr, Open Waters AIS and aisstream.io (push,
    real time; the newest receive time wins between them)
  * the global AISHub JSON web service (poll, rate limited)
and publishes a filtered, enriched snapshot of tanker vessels (types 80..89).
aisstream.io is switched off on 31 December 2026; from then on it is not
contacted any more and a repair issue points to the other sources.
Zone transitions (a tanker enters or leaves a configured zone) are fired as
Home Assistant bus events and forwarded to the zone event entities.
Ships on the watchlist are kept from every source, whatever their type, and
fire an event when they show up. The recent track of every published ship is
kept in memory for the trails of the card.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
import math
import re
import time
from typing import Any

import aiohttp

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    AISHUB_MIN_INTERVAL_SECONDS,
    AISHUB_RATE_LIMIT_BACKOFF_FACTOR,
    AISHUB_REQUEST_TIMEOUT_SECONDS,
    AISHUB_STATUS_DISABLED,
    AISHUB_STATUS_OK,
    AISHUB_STATUS_PENDING,
    AISHUB_STATUS_RATE_LIMITED,
    AISHUB_URL,
    AISSTREAM_DEFAULT_BOX_DEG,
    AISSTREAM_END_TIMESTAMP,
    AISSTREAM_MAX_FAILED_CONNECTS,
    AISSTREAM_STATUS_DISABLED,
    AISSTREAM_URL,
    AIS_COURSE_NA,
    AIS_HEADING_NA,
    AIS_LAT_NA,
    AIS_LON_NA,
    AIS_SPEED_NA,
    BALLAST_RATIO_LARGE,
    BALLAST_RATIO_SMALL,
    CONF_AISHUB_API_KEY,
    CONF_AISHUB_SCAN_INTERVAL,
    CONF_AISHUB_ZONES,
    CONF_AISSTREAM_API_KEY,
    CONF_ENABLE_DEMO_VESSELS,
    CONF_ENABLE_MQTT,
    CONF_MAX_TRACKED_VESSELS,
    CONF_MQTT_TOPIC,
    CONF_OPENWATERS_TOKEN,
    CONF_PELYR_API_KEY,
    CONF_STALE_TIMEOUT_MINUTES,
    CONF_TRACKER_MIN_WRITE_SECONDS,
    CONF_WATCHLIST,
    COORDINATOR_INTERVAL_SECONDS,
    DATA_AISHUB_LAST_REQUEST,
    DEFAULT_OPTIONS,
    DEFAULT_TITLE,
    DEMO_LOOP_SECONDS,
    DEMO_VESSELS,
    DOCS_DATA_SOURCES_URL,
    DOMAIN,
    EVENT_WATCHLIST_SEEN,
    EVENT_ZONE_ENTERED,
    EVENT_ZONE_LEFT,
    INTEGRATION_VERSION,
    ISSUE_AISSTREAM_ENDED,
    ISSUE_AISSTREAM_SHUTDOWN,
    ISSUE_STREAM_FAILED,
    LADEN_RATIO_LARGE,
    LADEN_RATIO_SMALL,
    LOAD_STATUS_BALLAST,
    LOAD_STATUS_LADEN,
    LOAD_STATUS_PARTIAL,
    LOAD_STATUS_UNKNOWN,
    LOGGER,
    MAX_OTHER_CACHE,
    MAX_OVERVIEW_OTHER_VESSELS,
    MAX_OVERVIEW_WATCHLIST,
    MAX_RAW_CACHE,
    MAX_REJECTED_CACHE,
    MAX_STATIC_CACHE,
    MAX_TRACKED_LIMIT,
    MAX_TRACKER_WRITE_SECONDS,
    MIN_TRACKER_WRITE_SECONDS,
    NAV_STATUS_LABELS,
    NAV_STATUS_UNKNOWN,
    OPENWATERS_AREA_HEADROOM,
    OPENWATERS_ATTRIBUTION,
    OPENWATERS_MAX_AREA_SQDEG,
    OPENWATERS_NAME,
    OPENWATERS_URL,
    OTHER_CATEGORY_UNKNOWN,
    OTHER_RANGE_CATEGORIES,
    OTHER_TYPE_CATEGORIES,
    PELYR_AREA_HEADROOM,
    PUSH_DEBOUNCE_SECONDS,
    RECEIVER_SAVE_DELAY_SECONDS,
    RECEIVER_STORAGE_KEY,
    RECEIVER_STORAGE_VERSION,
    REJECTED_TTL_SECONDS,
    SHIP_MMSI_MAX,
    SHIP_MMSI_MIN,
    SIGNAL_ZONE_EVENT,
    SMALL_TANKER_LENGTH_M,
    SOURCE_AISHUB,
    SOURCE_AISSTREAM,
    SOURCE_DEMO,
    SOURCE_LOCAL,
    SOURCE_OPENWATERS,
    SOURCE_PELYR,
    STATIC_FIELDS,
    STATIC_TTL_SECONDS,
    STORAGE_KEY,
    STORAGE_SAVE_DELAY_SECONDS,
    STORAGE_VERSION,
    STREAM_SOURCES,
    STREAM_SOURCE_NAMES,
    STREAM_STATE_CONNECTED,
    STREAM_STATE_ENDED,
    STREAM_STATE_ERROR,
    TANKER_TYPE_LABELS,
    TANKER_TYPE_MAX,
    TANKER_TYPE_MIN,
    VESSEL_CLASS_UNKNOWN,
    WATCHLIST_REASON_APPEARED,
    ZONE_EVENT_TYPE_ENTERED,
    ZONE_EVENT_TYPE_LEFT,
    ZONE_EVENT_WARMUP_SECONDS,
    ZONE_REASON_APPEARED,
    ZONE_REASON_LOST,
    ZONE_REASON_MOVED,
)
from .receiver import ReceiverStats
from .streams import (
    FAILURE_AUTH,
    FAILURE_GAVE_UP,
    AisstreamProtocolSource,
    Box,
    PelyrSource,
    StreamSource,
    box_area_km2,
    box_area_sqdeg,
    fit_boxes,
    select_static_candidates,
)
from .trails import TrailStore
from .watchlist import WatchlistTracker, parse_watchlist

EARTH_RADIUS_KM = 6371.0088

_NUMBER = r"(-?\d+(?:\.\d+)?)"
_ZONE_PATTERN = re.compile(
    r"([A-Za-z0-9_\-\. ]+?)\s*:\s*"
    + _NUMBER
    + r"\s*,\s*"
    + _NUMBER
    + r"\s*,\s*"
    + _NUMBER
    + r"\s*,\s*"
    + _NUMBER
)
_ZONE_SEPARATORS = ",;|\n\r\t "
_ETA_PATTERN = re.compile(r"^(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{1,2})")

# Vessel fields copied into the zone event data (besides zone and reason)
ZONE_EVENT_FIELDS: tuple[str, ...] = (
    "mmsi",
    "name",
    "load_status",
    "vessel_class",
    "vessel_type_code",
    "vessel_type_label",
    "draught_m",
    "speed_knots",
    "course",
    "destination",
    "lat",
    "lon",
    "source",
)

# Fields of a tanker copied into its watchlist entry (no distance, no bearing)
WATCHLIST_TANKER_FIELDS: tuple[str, ...] = (
    "mmsi",
    "name",
    "vessel_type_code",
    "lat",
    "lon",
    "speed_knots",
    "course",
    "heading",
    "length_m",
    "imo",
    "callsign",
    "destination",
    "nav_status",
    "source",
    "attribution",
    "last_seen",
)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class AisHubError(Exception):
    """Generic AISHub error."""


class AisHubRateLimitedError(AisHubError):
    """AISHub rejected the request because of the rate limit."""


# ---------------------------------------------------------------------------
# Data containers
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class AisHubZone:
    """Geographic bounding box for AISHub requests."""

    name: str
    lat_min: float
    lat_max: float
    lon_min: float
    lon_max: float


@dataclass(slots=True)
class AisTankerData:
    """Snapshot published to all entities."""

    vessels: list[dict[str, Any]] = field(default_factory=list)
    by_mmsi: dict[int, dict[str, Any]] = field(default_factory=dict)
    tracked_mmsi: list[int] = field(default_factory=list)
    local_count: int = 0
    aisstream_count: int = 0
    aishub_count: int = 0
    demo_count: int = 0
    pending_count: int = 0
    other_vessels: list[dict[str, Any]] = field(default_factory=list)
    other_count: int = 0
    last_aishub_sync: str | None = None
    aishub_status: str = AISHUB_STATUS_DISABLED
    aishub_last_zone: str | None = None
    aishub_zones: list[str] = field(default_factory=list)
    mqtt_enabled: bool = False
    mqtt_topic: str | None = None
    mqtt_messages_total: int = 0
    mqtt_last_message: str | None = None
    aisstream_status: str = AISSTREAM_STATUS_DISABLED
    aisstream_messages_total: int = 0
    aisstream_last_message: str | None = None
    pelyr_count: int = 0
    openwaters_count: int = 0
    # Status of the stream sources: {source: {name, state, detail, ...}}
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Credits the card has to show for the data on the map
    attributions: list[str] = field(default_factory=list)
    # Hint for the card when data is missing (None, aisstream_ending,
    # aisstream_ended, stream_error)
    source_notice: str | None = None
    # Watchlist ships heard within the stale timeout, any type and source
    watchlist_vessels: list[dict[str, Any]] = field(default_factory=list)
    watchlist_size: int = 0

    @property
    def stream_count(self) -> int:
        """Tankers from all global networks (streams and AISHub)."""
        return self.aisstream_count + self.pelyr_count + self.openwaters_count + self.aishub_count


# ---------------------------------------------------------------------------
# Pure helper functions
# ---------------------------------------------------------------------------
def parse_zones(raw: str | None) -> list[AisHubZone]:
    """Parse 'name:latmin,latmax,lonmin,lonmax' entries.

    Several zones may be separated by ',', ';', '|' or new lines.
    Raises ValueError on invalid input. Empty input returns an empty list
    (meaning: global request without bounding box).
    """
    text = (raw or "").strip()
    zones: list[AisHubZone] = []
    pos = 0
    length = len(text)
    while pos < length:
        while pos < length and text[pos] in _ZONE_SEPARATORS:
            pos += 1
        if pos >= length:
            break
        match = _ZONE_PATTERN.match(text, pos)
        if match is None:
            raise ValueError(f"Invalid zone definition near '{text[pos:pos + 40]}'")
        name = match.group(1).strip()
        lat_min, lat_max, lon_min, lon_max = (
            float(match.group(index)) for index in range(2, 6)
        )
        if not name:
            raise ValueError("Zone name must not be empty")
        if not (-90.0 <= lat_min < lat_max <= 90.0):
            raise ValueError(f"Zone '{name}': latmin must be lower than latmax")
        if not (-180.0 <= lon_min < lon_max <= 180.0):
            raise ValueError(f"Zone '{name}': lonmin must be lower than lonmax")
        zones.append(AisHubZone(name, lat_min, lat_max, lon_min, lon_max))
        pos = match.end()
    return zones


def unique_zone_names(zones: Iterable[AisHubZone]) -> list[str]:
    """Zone names in configuration order, without duplicates."""
    names: list[str] = []
    for zone in zones:
        if zone.name not in names:
            names.append(zone.name)
    return names


def zones_containing(zones: Iterable[AisHubZone], lat: float, lon: float) -> list[str]:
    """Names of all zones that contain the position (configuration order, unique)."""
    names: list[str] = []
    for zone in zones:
        if (
            zone.lat_min <= lat <= zone.lat_max
            and zone.lon_min <= lon <= zone.lon_max
            and zone.name not in names
        ):
            names.append(zone.name)
    return names


def zone_event_payload(vessel: dict[str, Any], zone: str, reason: str) -> dict[str, Any]:
    """Event data for a zone transition of one vessel."""
    payload: dict[str, Any] = {key: vessel.get(key) for key in ZONE_EVENT_FIELDS}
    payload["zone"] = zone
    payload["reason"] = reason
    return payload


def clamp_tracker_interval(value: Any) -> int:
    """Return a valid tracker write interval in seconds (default for bad values)."""
    number = _to_int(value)
    if number is None:
        number = int(DEFAULT_OPTIONS[CONF_TRACKER_MIN_WRITE_SECONDS])
    return max(MIN_TRACKER_WRITE_SECONDS, min(MAX_TRACKER_WRITE_SECONDS, number))


def service_device_info(entry_id: str) -> DeviceInfo:
    """Device that groups the sensors and zone event entities of an entry."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name=DEFAULT_TITLE,
        manufacturer="AIS-catcher / AISHub",
        model="AIS Tanker Tracker",
        sw_version=INTEGRATION_VERSION,
        entry_type=DeviceEntryType.SERVICE,
    )


def is_tanker_type(shiptype: Any) -> bool:
    """Return True if the AIS ship type code is a tanker (80..89)."""
    return isinstance(shiptype, int) and TANKER_TYPE_MIN <= shiptype <= TANKER_TYPE_MAX


def tanker_label(shiptype: int | None) -> str:
    """Return a readable tanker label."""
    if shiptype is None:
        return "Unknown"
    return TANKER_TYPE_LABELS.get(shiptype, "Unknown")


def is_ship_mmsi(mmsi: Any) -> bool:
    """Return True if the MMSI belongs to a ship (not a base station, AtoN, SAR aircraft or SART)."""
    return isinstance(mmsi, int) and SHIP_MMSI_MIN <= mmsi <= SHIP_MMSI_MAX


def other_category(shiptype: int | None) -> tuple[str, str]:
    """Return (category key, readable label) for a non tanker AIS ship type."""
    if shiptype is None or shiptype <= 0:
        return OTHER_CATEGORY_UNKNOWN, "Unknown type"
    if shiptype in OTHER_TYPE_CATEGORIES:
        return OTHER_TYPE_CATEGORIES[shiptype]
    for low, high, key, label in OTHER_RANGE_CATEGORIES:
        if low <= shiptype <= high:
            return key, label
    return OTHER_CATEGORY_UNKNOWN, "Unknown type"


def vessel_class(length_m: float | None) -> str:
    """Return the tanker size class for a given length."""
    if length_m is None or length_m <= 0:
        return VESSEL_CLASS_UNKNOWN
    if length_m < 120:
        return "Coastal / Bunker Tanker"
    if length_m < 190:
        return "Handysize / MR Tanker"
    if length_m < 250:
        return "Panamax / Aframax"
    if length_m < 300:
        return "Suezmax"
    return "VLCC / ULCC Supertanker"


def load_status(draught_m: float | None, length_m: float | None) -> str:
    """Estimate the loading condition from the draught / length ratio.

    Small coastal and bunker tankers (< 120 m) have a much deeper draught in
    relation to their length, so they use their own thresholds. A fixed
    absolute draught limit is not used, because it is wrong for both very
    small and very large (VLCC) tankers.
    """
    if draught_m is None or length_m is None or draught_m <= 0 or length_m <= 0:
        return LOAD_STATUS_UNKNOWN
    ratio = draught_m / length_m
    if length_m < SMALL_TANKER_LENGTH_M:
        laden_ratio, ballast_ratio = LADEN_RATIO_SMALL, BALLAST_RATIO_SMALL
    else:
        laden_ratio, ballast_ratio = LADEN_RATIO_LARGE, BALLAST_RATIO_LARGE
    if ratio >= laden_ratio:
        return LOAD_STATUS_LADEN
    if ratio <= ballast_ratio:
        return LOAD_STATUS_BALLAST
    return LOAD_STATUS_PARTIAL


def nav_status_label(status: int | None) -> str:
    """Return the readable AIS navigational status."""
    if status is None:
        return NAV_STATUS_UNKNOWN
    return NAV_STATUS_LABELS.get(status, NAV_STATUS_UNKNOWN)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great circle distance in kilometres."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing from point 1 to point 2 in degrees (0..360)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_lambda = math.radians(lon2 - lon1)
    x = math.sin(d_lambda) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(
        d_lambda
    )
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def destination_point(
    lat: float, lon: float, bearing_deg: float, distance_km: float
) -> tuple[float, float]:
    """Point reached from lat/lon after distance_km on a given bearing."""
    delta = distance_km / EARTH_RADIUS_KM
    theta = math.radians(bearing_deg)
    phi1 = math.radians(lat)
    lambda1 = math.radians(lon)
    phi2 = math.asin(
        math.sin(phi1) * math.cos(delta)
        + math.cos(phi1) * math.sin(delta) * math.cos(theta)
    )
    lambda2 = lambda1 + math.atan2(
        math.sin(theta) * math.sin(delta) * math.cos(phi1),
        math.cos(delta) - math.sin(phi1) * math.sin(phi2),
    )
    lon2 = (math.degrees(lambda2) + 540.0) % 360.0 - 180.0
    return math.degrees(phi2), lon2


def _to_float(value: Any) -> float | None:
    """Convert to float or return None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(result) or math.isinf(result):
        return None
    return result


def _to_int(value: Any) -> int | None:
    """Convert to int or return None."""
    number = _to_float(value)
    if number is None:
        return None
    return int(number)


def _clean_text(value: Any) -> str | None:
    """Clean AIS 6-bit text fields (padding '@', whitespace)."""
    if value is None:
        return None
    text = str(value).replace("@", " ")
    text = " ".join(text.split())
    return text or None


def _valid_position(lat: float | None, lon: float | None) -> bool:
    """Check AIS position validity."""
    if lat is None or lon is None:
        return False
    if lat == AIS_LAT_NA or lon == AIS_LON_NA:
        return False
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return False
    return not (lat == 0.0 and lon == 0.0)


def _normalize_eta_string(value: Any) -> str | None:
    """Normalize ETA strings to 'MM-DD HH:MM'."""
    text = _clean_text(value)
    if text is None:
        return None
    match = _ETA_PATTERN.match(text)
    if match is None:
        return text
    month, day, hour, minute = (int(match.group(index)) for index in range(1, 5))
    return _format_eta(month, day, hour, minute)


def _format_eta(month: int | None, day: int | None, hour: int | None, minute: int | None) -> str | None:
    """Format ETA components, return None for AIS 'not available' values."""
    if month is None or day is None or hour is None or minute is None:
        return None
    if not (1 <= month <= 12 and 1 <= day <= 31 and 0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{month:02d}-{day:02d} {hour:02d}:{minute:02d}"


def _first(obj: dict[str, Any], *keys: str) -> Any:
    """Return the first present (not None) value of the given keys."""
    for key in keys:
        value = obj.get(key)
        if value is not None:
            return value
    return None


def normalize_local_message(obj: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
    """Normalize one AIS-catcher JSON message (JSON_FULL / gpsdecode style)."""
    mmsi = _to_int(obj.get("mmsi"))
    if mmsi is None or not 0 < mmsi <= 999999999:
        return None

    msg_type = _to_int(obj.get("type"))
    out: dict[str, Any] = {}

    lat = _to_float(obj.get("lat"))
    lon = _to_float(obj.get("lon"))
    if _valid_position(lat, lon):
        out["lat"] = lat
        out["lon"] = lon

    speed = _to_float(obj.get("speed"))
    if speed is not None and 0.0 <= speed < AIS_SPEED_NA:
        out["speed"] = speed

    course = _to_float(obj.get("course"))
    if course is not None and 0.0 <= course < AIS_COURSE_NA:
        out["course"] = course

    heading = _to_int(obj.get("heading"))
    if heading is not None and 0 <= heading < 360 and heading != AIS_HEADING_NA:
        out["heading"] = heading

    if msg_type is None or msg_type in (1, 2, 3, 27):
        status = _to_int(_first(obj, "status", "navstatus", "nav_status"))
        if status is not None and 0 <= status <= 15:
            out["status"] = status

    shiptype = _to_int(_first(obj, "shiptype", "ship_type"))
    if shiptype is not None and 0 <= shiptype <= 99:
        out["shiptype"] = shiptype

    shipname = _clean_text(_first(obj, "shipname", "name"))
    if shipname:
        out["shipname"] = shipname

    callsign = _clean_text(obj.get("callsign"))
    if callsign:
        out["callsign"] = callsign

    destination = _clean_text(obj.get("destination"))
    if destination:
        out["destination"] = destination

    imo = _to_int(obj.get("imo"))
    if imo is not None and imo > 0:
        out["imo"] = imo

    draught = _to_float(obj.get("draught"))
    if draught is not None and draught > 0:
        out["draught"] = draught

    for key in ("to_bow", "to_stern", "to_port", "to_starboard"):
        dim = _to_int(obj.get(key))
        if dim is not None and dim > 0:
            out[key] = dim

    eta: str | None = None
    if isinstance(obj.get("eta"), str):
        eta = _normalize_eta_string(obj.get("eta"))
    elif msg_type == 5:
        eta = _format_eta(
            _to_int(_first(obj, "eta_month", "month")),
            _to_int(_first(obj, "eta_day", "day")),
            _to_int(_first(obj, "eta_hour", "hour")),
            _to_int(_first(obj, "eta_minute", "minute")),
        )
    if eta:
        out["eta"] = eta

    return mmsi, out


def _parse_aishub_time(value: Any, fallback: float) -> float:
    """Parse AISHub TIME ('2026-11-14 03:15:30 GMT' or unix seconds)."""
    if value is None:
        return fallback
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip()
    if text.isdigit():
        return float(text)
    for suffix in (" GMT", " UTC", "Z"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC).timestamp()
        except ValueError:
            continue
    return fallback


def normalize_aishub_record(
    rec: dict[str, Any], now: float, tankers_only: bool = True
) -> tuple[int, dict[str, Any]] | None:
    """Normalize one AISHub vessel (format=1).

    Returns None for records without a valid position and, unless
    tankers_only is False, for non tankers.
    """
    mmsi = _to_int(rec.get("MMSI"))
    if mmsi is None or not 0 < mmsi <= 999999999:
        return None
    shiptype = _to_int(rec.get("TYPE"))
    if tankers_only and not is_tanker_type(shiptype):
        return None
    lat = _to_float(rec.get("LATITUDE"))
    lon = _to_float(rec.get("LONGITUDE"))
    if not _valid_position(lat, lon):
        return None

    out: dict[str, Any] = {"lat": lat, "lon": lon}
    if shiptype is not None and 0 <= shiptype <= 99:
        out["shiptype"] = shiptype

    speed = _to_float(rec.get("SOG"))
    if speed is not None and 0.0 <= speed < AIS_SPEED_NA:
        out["speed"] = speed
    course = _to_float(rec.get("COG"))
    if course is not None and 0.0 <= course < AIS_COURSE_NA:
        out["course"] = course
    heading = _to_int(rec.get("HEADING"))
    if heading is not None and 0 <= heading < 360:
        out["heading"] = heading
    status = _to_int(rec.get("NAVSTAT"))
    if status is not None and 0 <= status <= 15:
        out["status"] = status
    imo = _to_int(rec.get("IMO"))
    if imo is not None and imo > 0:
        out["imo"] = imo
    name = _clean_text(rec.get("NAME"))
    if name:
        out["shipname"] = name
    callsign = _clean_text(rec.get("CALLSIGN"))
    if callsign:
        out["callsign"] = callsign
    destination = _clean_text(rec.get("DEST"))
    if destination:
        out["destination"] = destination
    draught = _to_float(rec.get("DRAUGHT"))
    if draught is not None and draught > 0:
        out["draught"] = draught
    eta = _normalize_eta_string(rec.get("ETA"))
    if eta:
        out["eta"] = eta
    for src_key, dst_key in (
        ("A", "to_bow"),
        ("B", "to_stern"),
        ("C", "to_port"),
        ("D", "to_starboard"),
    ):
        dim = _to_int(rec.get(src_key))
        if dim is not None and dim > 0:
            out[dst_key] = dim

    seen = _parse_aishub_time(rec.get("TIME"), now)
    out["last_seen"] = min(seen, now)
    return mmsi, out


def split_aishub_payload(payload: Any) -> list[dict[str, Any]]:
    """Validate the AISHub response '[header, vessels]' and return the vessels."""
    header: dict[str, Any] = {}
    records: list[Any] = []
    if isinstance(payload, dict):
        header = payload
    elif isinstance(payload, list):
        if payload and isinstance(payload[0], dict):
            header = payload[0]
        if len(payload) > 1 and isinstance(payload[1], list):
            records = payload[1]
    else:
        raise AisHubError("unexpected response format")

    error_flag = header.get("ERROR")
    if error_flag is True or str(error_flag).strip().lower() in ("true", "1"):
        message = str(header.get("ERROR_MESSAGE") or "unknown error").strip()
        if "frequent" in message.lower():
            raise AisHubRateLimitedError(message)
        raise AisHubError(message)
    return [record for record in records if isinstance(record, dict)]


def _dimension_fields(dimension: Any) -> dict[str, Any]:
    """Map an aisstream Dimension object to AIS-catcher field names."""
    if not isinstance(dimension, dict):
        return {}
    return {
        "to_bow": dimension.get("A"),
        "to_stern": dimension.get("B"),
        "to_port": dimension.get("C"),
        "to_starboard": dimension.get("D"),
    }


def convert_aisstream_message(obj: dict[str, Any]) -> dict[str, Any] | None:
    """Translate one aisstream.io message into AIS-catcher style JSON."""
    message_type = obj.get("MessageType")
    message = obj.get("Message")
    meta = obj.get("MetaData")
    if not isinstance(message_type, str) or not isinstance(message, dict):
        return None
    body = message.get(message_type)
    if not isinstance(body, dict) or body.get("Valid") is False:
        return None
    meta = meta if isinstance(meta, dict) else {}
    mmsi = meta.get("MMSI") or body.get("UserID")
    if mmsi is None:
        return None

    out: dict[str, Any] = {"mmsi": mmsi}
    if message_type in (
        "PositionReport",
        "StandardClassBPositionReport",
        "ExtendedClassBPositionReport",
    ):
        out["type"] = {
            "PositionReport": 1,
            "StandardClassBPositionReport": 18,
            "ExtendedClassBPositionReport": 19,
        }[message_type]
        out["lat"] = body.get("Latitude")
        out["lon"] = body.get("Longitude")
        out["speed"] = body.get("Sog")
        out["course"] = body.get("Cog")
        out["heading"] = body.get("TrueHeading")
        if message_type == "PositionReport":
            out["status"] = body.get("NavigationalStatus")
        if message_type == "ExtendedClassBPositionReport":
            out["shiptype"] = body.get("Type")
            out["shipname"] = body.get("Name")
            out.update(_dimension_fields(body.get("Dimension")))
        if not _clean_text(out.get("shipname")) and _clean_text(meta.get("ShipName")):
            out["shipname"] = meta.get("ShipName")
    elif message_type == "ShipStaticData":
        out["type"] = 5
        out["shiptype"] = body.get("Type")
        out["shipname"] = body.get("Name")
        out["callsign"] = body.get("CallSign")
        out["imo"] = body.get("ImoNumber")
        out["destination"] = body.get("Destination")
        out["draught"] = body.get("MaximumStaticDraught")
        out.update(_dimension_fields(body.get("Dimension")))
        eta = body.get("Eta")
        if isinstance(eta, dict):
            out["eta_month"] = eta.get("Month")
            out["eta_day"] = eta.get("Day")
            out["eta_hour"] = eta.get("Hour")
            out["eta_minute"] = eta.get("Minute")
    elif message_type == "StaticDataReport":
        out["type"] = 24
        report_a = body.get("ReportA")
        report_b = body.get("ReportB")
        if isinstance(report_a, dict) and report_a.get("Valid"):
            out["shipname"] = report_a.get("Name")
        if isinstance(report_b, dict) and report_b.get("Valid"):
            out["shiptype"] = report_b.get("ShipType")
            out["callsign"] = report_b.get("CallSign")
            out.update(_dimension_fields(report_b.get("Dimension")))
    else:
        return None
    return out


def iter_json_objects(payload: Any) -> Iterator[dict[str, Any]]:
    """Yield JSON objects from a MQTT payload (object, array or NDJSON)."""
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8", errors="ignore")
    if not isinstance(payload, str):
        return
    text = payload.strip()
    if not text:
        return
    try:
        data = json.loads(text)
    except ValueError:
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                yield item
        return
    if isinstance(data, dict):
        yield data
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                yield item


# ---------------------------------------------------------------------------
# Coordinator
# ---------------------------------------------------------------------------
class AisTankerCoordinator(DataUpdateCoordinator[AisTankerData]):
    """Coordinator merging the local SDR, the stream sources and AISHub."""

    config_entry: AisTankerConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AisTankerConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=COORDINATOR_INTERVAL_SECONDS),
        )
        options: dict[str, Any] = {**DEFAULT_OPTIONS, **entry.data, **entry.options}

        self._mqtt_enabled: bool = bool(options[CONF_ENABLE_MQTT])
        self._mqtt_topic: str = str(options[CONF_MQTT_TOPIC] or "").strip()
        self._aishub_key: str = str(options[CONF_AISHUB_API_KEY] or "").strip()
        self._aisstream_key: str = str(options[CONF_AISSTREAM_API_KEY] or "").strip()
        self._pelyr_key: str = str(options.get(CONF_PELYR_API_KEY) or "").strip()
        self._openwaters_token: str = str(options.get(CONF_OPENWATERS_TOKEN) or "").strip()
        try:
            self._zones: list[AisHubZone] = parse_zones(options[CONF_AISHUB_ZONES])
        except ValueError as err:
            LOGGER.error("Invalid AISHub zones, falling back to global request: %s", err)
            self._zones = []
        self._aishub_interval: int = max(
            AISHUB_MIN_INTERVAL_SECONDS, int(options[CONF_AISHUB_SCAN_INTERVAL])
        )
        self._stale_minutes: int = max(1, int(options[CONF_STALE_TIMEOUT_MINUTES]))
        self._stale_seconds: float = self._stale_minutes * 60.0
        self._max_tracked: int = max(
            0, min(MAX_TRACKED_LIMIT, int(options[CONF_MAX_TRACKED_VESSELS]))
        )
        self._demo_enabled: bool = bool(options[CONF_ENABLE_DEMO_VESSELS])
        # Missing in entries created before 1.2.5: DEFAULT_OPTIONS gives 300 s
        self._tracker_min_write: int = clamp_tracker_interval(
            options[CONF_TRACKER_MIN_WRITE_SECONDS]
        )

        try:
            watchlist = parse_watchlist(options.get(CONF_WATCHLIST))
        except ValueError as err:
            LOGGER.error("Invalid watchlist, it is ignored: %s", err)
            watchlist = []
        self._watchlist = WatchlistTracker(watchlist)
        self._watchlist_events_pending: list[dict[str, Any]] = []
        self._watchlist_events_total: int = 0

        # Recent track of every published ship (memory only)
        self._trails = TrailStore()

        self._session = async_get_clientsession(hass)

        # Raw caches keyed by MMSI
        self._local: dict[int, dict[str, Any]] = {}
        self._stream: dict[int, dict[str, Any]] = {}  # aisstream.io
        self._pelyr: dict[int, dict[str, Any]] = {}
        self._openwaters: dict[int, dict[str, Any]] = {}
        self._aishub: dict[int, dict[str, Any]] = {}
        self._rejected: dict[int, float] = {}
        # Non tanker ships heard by the local SDR (ferries, cargo, boats)
        self._others: dict[int, dict[str, Any]] = {}

        # Persistent static data (ship type, name, dimensions) keyed by MMSI
        self._static: dict[int, dict[str, Any]] = {}
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._save_pending: bool = False

        # Statistics of the local receiver (kept over restarts)
        self._receiver = ReceiverStats()
        self._receiver_store: Store[dict[str, Any]] = Store(
            hass, RECEIVER_STORAGE_VERSION, RECEIVER_STORAGE_KEY
        )
        self._receiver_save_pending: bool = False

        # AISHub state
        self._aishub_status: str = (
            AISHUB_STATUS_PENDING if self._aishub_key else AISHUB_STATUS_DISABLED
        )
        self._aishub_last_sync: str | None = None
        self._aishub_last_zone: str | None = None
        self._aishub_zone_index: int = 0
        self._aishub_blocked_until: float = 0.0

        # MQTT state
        self._unsub_mqtt: CALLBACK_TYPE | None = None
        self._push_unsub: CALLBACK_TYPE | None = None
        self._mqtt_messages_total: int = 0
        self._mqtt_last_message: float | None = None
        self._stopped: bool = False

        # Websocket stream sources (Pelyr, Open Waters AIS, aisstream.io)
        self._pelyr_static_asked: dict[int, float] = {}
        self._issues: set[str] | None = None
        self._sources: dict[str, StreamSource] = {
            SOURCE_PELYR: PelyrSource(
                hass,
                self._session,
                self._pelyr_key,
                self._on_stream_record,
                self._on_stream_state,
                boxes=self._pelyr_boxes,
                static_candidates=self._pelyr_static_candidates,
            ),
            SOURCE_OPENWATERS: AisstreamProtocolSource(
                hass,
                self._session,
                self._openwaters_token,
                self._on_stream_record,
                self._on_stream_state,
                source=SOURCE_OPENWATERS,
                name=OPENWATERS_NAME,
                url=OPENWATERS_URL,
                boxes=self._openwaters_boxes,
                convert=convert_aisstream_message,
                attribution=OPENWATERS_ATTRIBUTION,
            ),
            SOURCE_AISSTREAM: AisstreamProtocolSource(
                hass,
                self._session,
                self._aisstream_key,
                self._on_stream_record,
                self._on_stream_state,
                source=SOURCE_AISSTREAM,
                name=STREAM_SOURCE_NAMES[SOURCE_AISSTREAM],
                url=AISSTREAM_URL,
                boxes=self._aisstream_boxes,
                convert=convert_aisstream_message,
                end_timestamp=AISSTREAM_END_TIMESTAMP,
                max_failed_connects=AISSTREAM_MAX_FAILED_CONNECTS,
            ),
        }
        self._stream_caches: dict[str, dict[int, dict[str, Any]]] = {
            SOURCE_PELYR: self._pelyr,
            SOURCE_OPENWATERS: self._openwaters,
            SOURCE_AISSTREAM: self._stream,
        }

        self._demo_epoch: float = time.time()

        # Zone transitions: zones per MMSI (plus the last vessel data) from the
        # previous snapshot, None until the first snapshot was built
        self._zone_state: dict[int, tuple[tuple[str, ...], dict[str, Any]]] | None = None
        self._zone_seen: set[int] = set()
        self._zone_events_pending: list[tuple[str, dict[str, Any]]] = []
        self._zone_warmup_until: float = time.monotonic() + ZONE_EVENT_WARMUP_SECONDS
        self._zone_events_total: dict[str, int] = {
            ZONE_EVENT_TYPE_ENTERED: 0,
            ZONE_EVENT_TYPE_LEFT: 0,
        }

    # ------------------------------------------------------------------
    # Public read-only properties
    # ------------------------------------------------------------------
    @property
    def tracker_min_write_seconds(self) -> int:
        """Minimum seconds between two recorded device tracker states."""
        return self._tracker_min_write

    @property
    def zones(self) -> list[AisHubZone]:
        """Configured zones."""
        return list(self._zones)

    @property
    def zone_events_total(self) -> dict[str, int]:
        """Number of zone events fired since the last start, per event type."""
        return dict(self._zone_events_total)

    @property
    def sources(self) -> dict[str, StreamSource]:
        """The websocket stream sources by source id."""
        return dict(self._sources)

    @property
    def watchlist(self) -> frozenset[int]:
        """MMSIs on the watchlist."""
        return self._watchlist.mmsis

    @property
    def watchlist_events_total(self) -> int:
        """Number of watchlist events fired since the last start."""
        return self._watchlist_events_total

    @property
    def trails(self) -> TrailStore:
        """Recent positions of the published ships."""
        return self._trails

    @property
    def receiver(self) -> ReceiverStats:
        """Statistics of the local receiver."""
        return self._receiver

    @property
    def receiver_enabled(self) -> bool:
        """True if the local receiver (MQTT) is used."""
        return self._mqtt_enabled

    @property
    def zone_warmup_active(self) -> bool:
        """True while new tankers inside a zone do not fire 'entered' yet."""
        return time.monotonic() < self._zone_warmup_until

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def async_start(self) -> None:
        """Subscribe to MQTT and start the stream sources that have a key."""
        await self._async_load_static()
        if self._mqtt_enabled:
            await self._async_load_receiver()

        if self._mqtt_enabled and "mqtt" not in self.hass.config.components:
            LOGGER.warning(
                "Local SDR source is enabled but the MQTT integration is not set up; "
                "continuing without the local MQTT feed"
            )
        elif self._mqtt_enabled:
            if not await mqtt.async_wait_for_mqtt_client(self.hass):
                raise ConfigEntryNotReady("MQTT integration is not available")
            self._unsub_mqtt = await mqtt.async_subscribe(
                self.hass, self._mqtt_topic, self._handle_mqtt_message, qos=0
            )
            LOGGER.info("Subscribed to AIS MQTT topic '%s'", self._mqtt_topic)
        else:
            LOGGER.debug("MQTT source disabled")

        for source in self._sources.values():
            source.start(self.config_entry)
        self._update_repairs()

    @callback
    def async_stop(self) -> None:
        """Release MQTT subscription and timers (idempotent)."""
        self._stopped = True
        if self._unsub_mqtt is not None:
            self._unsub_mqtt()
            self._unsub_mqtt = None
        if self._push_unsub is not None:
            self._push_unsub()
            self._push_unsub = None
        for source in self._sources.values():
            source.stop()

    async def async_shutdown(self) -> None:
        """Shutdown the coordinator."""
        self.async_stop()
        await super().async_shutdown()

    # ------------------------------------------------------------------
    # MQTT handling (local push)
    # ------------------------------------------------------------------
    @callback
    def _handle_mqtt_message(self, msg: mqtt.ReceiveMessage) -> None:
        """Handle one MQTT message from AIS-catcher."""
        if self._stopped:
            return
        now = time.time()
        relevant = False
        for obj in iter_json_objects(msg.payload):
            self._mqtt_messages_total += 1
            if not msg.retain:
                self._count_received(obj, now)
            if self._ingest(self._local, obj, now):
                relevant = True
        self._mqtt_last_message = now
        if relevant:
            self._schedule_push()

    @callback
    def _count_received(self, obj: dict[str, Any], now: float) -> None:
        """Add one message of the local receiver to its statistics."""
        normalized = normalize_local_message(obj)
        if normalized is None:
            return
        mmsi, fields = normalized
        today = dt_util.now().date()
        ship = is_ship_mmsi(mmsi)
        self._receiver.add_message(today, mmsi if ship else None)
        self._schedule_receiver_save()
        if not ship:
            return
        name = fields.get("shipname")
        if name:
            self._receiver.add_name(mmsi, name)
        # A repeated message comes from the repeater, not from the ship
        if "lat" not in fields or "lon" not in fields or (_to_int(obj.get("repeat")) or 0) > 0:
            return
        lat, lon = fields["lat"], fields["lon"]
        home = self._home()
        previous_home = self._receiver.home
        if previous_home != home:
            self._receiver.set_home(
                *home, haversine_km(*previous_home, *home) if previous_home else None
            )
        last = self._receiver.last_position(mmsi)
        self._receiver.add_position(
            today,
            now,
            mmsi,
            name or self._known_name(mmsi),
            km=haversine_km(*home, lat, lon),
            bearing_deg=initial_bearing_deg(*home, lat, lon),
            moved_km=haversine_km(last[1], last[2], lat, lon) if last else None,
            elapsed=now - last[0] if last else None,
        )
        self._receiver.remember_position(mmsi, now, lat, lon)

    def _known_name(self, mmsi: int) -> str | None:
        """Name of a ship from the caches."""
        for cache in (self._local, self._others, self._static, *self._stream_caches.values()):
            name = cache.get(mmsi, {}).get("shipname")
            if name:
                return str(name)
        return None

    @callback
    def _ingest(
        self,
        cache: dict[int, dict[str, Any]],
        obj: dict[str, Any],
        now: float,
        seen: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> bool:
        """Merge one normalized AIS message into the given MMSI cache.

        seen is the receive time reported by the source (default: now), extra
        holds bookkeeping fields such as the attribution of the data.
        Returns True if the active tanker data or a watchlist ship may have changed.
        """
        normalized = normalize_local_message(obj)
        if normalized is None:
            return False
        mmsi, fields = normalized
        seen = now if seen is None else min(seen, now)
        watched = mmsi in self._watchlist and self._watchlist.observe(
            mmsi, fields, seen, self._cache_source(cache), (extra or {}).get("attribution")
        )
        return self._ingest_fields(cache, mmsi, fields, now, seen, extra) or watched

    def _cache_source(self, cache: dict[int, dict[str, Any]]) -> str:
        """Source id of a raw cache."""
        for source, stream_cache in self._stream_caches.items():
            if stream_cache is cache:
                return source
        return SOURCE_LOCAL

    @callback
    def _ingest_fields(
        self,
        cache: dict[int, dict[str, Any]],
        mmsi: int,
        fields: dict[str, Any],
        now: float,
        seen: float,
        extra: dict[str, Any] | None,
    ) -> bool:
        """Merge the normalized fields of one ship into the caches (see _ingest)."""
        shiptype = fields.get("shiptype")
        local = cache is self._local

        if mmsi in self._rejected:
            self._rejected[mmsi] = now
            if local:
                return self._ingest_other(mmsi, fields, now)
            return False

        if local and mmsi in self._others and (shiptype is None or not is_tanker_type(shiptype)):
            return self._ingest_other(mmsi, fields, now)

        if shiptype is not None and not is_tanker_type(shiptype):
            was_active = any(
                self._is_active(mmsi, source[mmsi])
                for source in (self._local, *self._stream_caches.values())
                if mmsi in source
            )
            previous = self._local.get(mmsi)
            self._local.pop(mmsi, None)
            for stream_cache in self._stream_caches.values():
                stream_cache.pop(mmsi, None)
            self._static.pop(mmsi, None)
            self._rejected[mmsi] = now
            if len(self._rejected) > MAX_REJECTED_CACHE:
                self._prune_rejected(now, force=True)
            self._schedule_save()
            if local:
                return self._ingest_other(mmsi, fields, now, previous=previous) or was_active
            return was_active

        if shiptype is not None and self._others.pop(mmsi, None) is not None:
            LOGGER.debug("MMSI %s now reports tanker type %s", mmsi, shiptype)

        record = cache.get(mmsi)
        if record is None:
            if len(cache) >= MAX_RAW_CACHE:
                self._evict(cache)
            record = {}
            known = self._static.get(mmsi)
            if known is not None:
                record.update({k: v for k, v in known.items() if k != "ts"})
            cache[mmsi] = record
        previous_seen = record.get("last_seen")
        if previous_seen is not None and seen < previous_seen:
            # Older than what we have (other station, late delivery): keep the
            # newer position, only fill in static fields
            for key in ("lat", "lon", "speed", "course", "heading", "status"):
                fields.pop(key, None)
        record.update(fields)
        if extra:
            record.update({key: value for key, value in extra.items() if value is not None})
        if shiptype is not None:
            self._remember_static(mmsi, record, now)
        record["last_seen"] = max(seen, previous_seen or seen)
        return self._is_active(mmsi, record)

    @callback
    def _ingest_other(
        self,
        mmsi: int,
        fields: dict[str, Any],
        now: float,
        previous: dict[str, Any] | None = None,
    ) -> bool:
        """Keep a non tanker ship heard by the local SDR for the optional card layer.

        Returns True if the ship has a position (the snapshot should be pushed).
        """
        if not is_ship_mmsi(mmsi):
            return False
        record = self._others.get(mmsi)
        if record is None:
            if len(self._others) >= MAX_OTHER_CACHE:
                _, oldest = min((rec.get("last_seen", 0.0), m) for m, rec in self._others.items())
                self._others.pop(oldest, None)
            record = dict(previous) if previous else {}
            self._others[mmsi] = record
        record.update(fields)
        record["last_seen"] = now
        return "lat" in record and "lon" in record

    def _effective_shiptype(self, mmsi: int, record: dict[str, Any]) -> int | None:
        """Ship type from the record, falling back to the other sources."""
        shiptype = record.get("shiptype")
        if shiptype is None:
            for source in (self._local, *self._stream_caches.values(), self._aishub, self._static):
                other = source.get(mmsi)
                if other is not None and other.get("shiptype") is not None:
                    return other.get("shiptype")
        return shiptype

    # ------------------------------------------------------------------
    # Persistent static cache
    # ------------------------------------------------------------------
    async def _async_load_static(self) -> None:
        """Load cached static vessel data and known non-tankers from disk."""
        try:
            stored = await self._store.async_load()
        except Exception as err:  # noqa: BLE001 - corrupt store must not block setup
            LOGGER.warning("Could not load static vessel cache: %s", err)
            return
        if not isinstance(stored, dict):
            return
        now = time.time()
        static_raw = stored.get("static")
        if isinstance(static_raw, dict):
            for key, value in static_raw.items():
                mmsi = _to_int(key)
                if mmsi is None or not isinstance(value, dict):
                    continue
                ts = _to_float(value.get("ts"))
                if ts is None or now - ts > STATIC_TTL_SECONDS:
                    continue
                entry = {k: value[k] for k in STATIC_FIELDS if k in value}
                if not is_tanker_type(entry.get("shiptype")):
                    continue
                entry["ts"] = ts
                self._static[mmsi] = entry
        rejected_raw = stored.get("rejected")
        if isinstance(rejected_raw, dict):
            for key, value in rejected_raw.items():
                mmsi = _to_int(key)
                ts = _to_float(value)
                if mmsi is None or ts is None or now - ts > REJECTED_TTL_SECONDS:
                    continue
                self._rejected[mmsi] = ts
        LOGGER.info(
            "Static vessel cache loaded: %d tankers, %d non-tankers",
            len(self._static),
            len(self._rejected),
        )

    def _remember_static(self, mmsi: int, record: dict[str, Any], now: float) -> None:
        """Store the static fields of a classified tanker."""
        entry = {k: record[k] for k in STATIC_FIELDS if k in record}
        if not is_tanker_type(entry.get("shiptype")):
            return
        previous = self._static.get(mmsi)
        entry["ts"] = now
        self._static[mmsi] = entry
        if len(self._static) > MAX_STATIC_CACHE:
            oldest = sorted(self._static.items(), key=lambda item: item[1].get("ts", 0.0))
            for old_mmsi, _ in oldest[: len(self._static) - MAX_STATIC_CACHE]:
                del self._static[old_mmsi]
        if previous is None or {k: v for k, v in previous.items() if k != "ts"} != {
            k: v for k, v in entry.items() if k != "ts"
        } or now - float(previous.get("ts", 0.0)) > 3600:
            self._schedule_save()

    @callback
    def _schedule_save(self) -> None:
        """Write the static cache to disk with a delay (batched).

        Store.async_delay_save restarts its timer on every call, so it is only
        armed once until the write happened. Otherwise a busy feed would push
        the write out forever.
        """
        if self._save_pending:
            return
        self._save_pending = True
        self._store.async_delay_save(self._static_data_to_save, STORAGE_SAVE_DELAY_SECONDS)

    async def async_flush_static(self) -> None:
        """Write the static cache immediately (used on unload / reload)."""
        try:
            await self._store.async_save(self._static_data_to_save())
        except Exception as err:  # noqa: BLE001 - never block unload
            LOGGER.warning("Could not save static vessel cache: %s", err)

    async def _async_load_receiver(self) -> None:
        """Restore the receiver statistics."""
        try:
            stored = await self._receiver_store.async_load()
        except Exception as err:  # noqa: BLE001 - a broken file must not block the start
            LOGGER.warning("Could not load the receiver statistics, starting empty: %s", err)
            return
        self._receiver.load(stored, dt_util.now().date())

    def _schedule_receiver_save(self) -> None:
        """Write the receiver statistics with a delay (see _schedule_save)."""
        if self._receiver_save_pending:
            return
        self._receiver_save_pending = True
        self._receiver_store.async_delay_save(
            self._receiver_data_to_save, RECEIVER_SAVE_DELAY_SECONDS
        )

    async def async_flush_receiver(self) -> None:
        """Write the receiver statistics immediately (used on unload / reload)."""
        if not self._mqtt_enabled:
            return
        try:
            await self._receiver_store.async_save(self._receiver_data_to_save())
        except Exception as err:  # noqa: BLE001 - never block unload
            LOGGER.warning("Could not save the receiver statistics: %s", err)

    @callback
    def _receiver_data_to_save(self) -> dict[str, Any]:
        """Serializable receiver statistics."""
        self._receiver_save_pending = False
        return self._receiver.as_dict()

    @callback
    def _static_data_to_save(self) -> dict[str, Any]:
        """Serializable snapshot of the static cache."""
        self._save_pending = False
        return {
            "static": {str(mmsi): dict(entry) for mmsi, entry in self._static.items()},
            "rejected": {str(mmsi): ts for mmsi, ts in self._rejected.items()},
        }

    def _is_active(self, mmsi: int, record: dict[str, Any]) -> bool:
        """True if a record is a tanker with a known position."""
        return (
            is_tanker_type(self._effective_shiptype(mmsi, record))
            and "lat" in record
            and "lon" in record
        )

    @staticmethod
    def _evict(cache: dict[int, dict[str, Any]]) -> None:
        """Drop the oldest unclassified entry (or oldest overall) from a cache."""
        pending = [
            (rec.get("last_seen", 0.0), mmsi)
            for mmsi, rec in cache.items()
            if rec.get("shiptype") is None
        ]
        candidates = pending or [
            (rec.get("last_seen", 0.0), mmsi) for mmsi, rec in cache.items()
        ]
        if candidates:
            _, oldest = min(candidates)
            cache.pop(oldest, None)

    def _prune_rejected(self, now: float, force: bool = False) -> None:
        """Expire rejected (non tanker) MMSI entries."""
        cutoff = now - REJECTED_TTL_SECONDS
        for mmsi in [m for m, ts in self._rejected.items() if ts < cutoff]:
            del self._rejected[mmsi]
        if force and len(self._rejected) > MAX_REJECTED_CACHE:
            ordered = sorted(self._rejected.items(), key=lambda item: item[1])
            for mmsi, _ in ordered[: len(ordered) // 2]:
                del self._rejected[mmsi]

    @callback
    def _schedule_push(self) -> None:
        """Throttle entity updates triggered by MQTT."""
        if self._push_unsub is not None or self._stopped:
            return
        self._push_unsub = async_call_later(
            self.hass, PUSH_DEBOUNCE_SECONDS, self._async_push_now
        )

    @callback
    def _async_push_now(self, _now: datetime) -> None:
        """Publish a new snapshot without resetting the poll timer."""
        self._push_unsub = None
        if self._stopped:
            return
        self.data = self._build_snapshot()
        self.async_update_listeners()

    # ------------------------------------------------------------------
    # Websocket streams (Pelyr, Open Waters AIS, aisstream.io)
    # ------------------------------------------------------------------
    def _home(self) -> tuple[float, float]:
        """Home location (zone.home)."""
        return float(self.hass.config.latitude), float(self.hass.config.longitude)

    def _stream_boxes(self) -> list[Box]:
        """Configured zones, or a box around home when no zone is configured."""
        boxes = [Box(zone.lat_min, zone.lat_max, zone.lon_min, zone.lon_max) for zone in self._zones]
        if boxes:
            return boxes
        lat, lon = self._home()
        return [
            Box(
                max(-90.0, lat - AISSTREAM_DEFAULT_BOX_DEG),
                min(90.0, lat + AISSTREAM_DEFAULT_BOX_DEG),
                max(-180.0, lon - AISSTREAM_DEFAULT_BOX_DEG),
                min(180.0, lon + AISSTREAM_DEFAULT_BOX_DEG),
            )
        ]

    def _aisstream_boxes(self) -> list[Box]:
        """aisstream.io has no area limit: all zones as configured."""
        return self._stream_boxes()

    def _openwaters_boxes(self) -> list[Box]:
        """Zones cut to the Open Waters personal token limit (about 20 x 20 degrees)."""
        lat, lon = self._home()
        return fit_boxes(
            self._stream_boxes(),
            lat,
            lon,
            max_boxes=0,
            max_area=OPENWATERS_MAX_AREA_SQDEG * OPENWATERS_AREA_HEADROOM,
            area_fn=box_area_sqdeg,
        )

    def _pelyr_boxes(self, max_boxes: int, max_area_km2: float) -> list[Box]:
        """Zones cut to the Pelyr plan limits (Free: 10 boxes, 3.5 million km2)."""
        lat, lon = self._home()
        return fit_boxes(
            self._stream_boxes(),
            lat,
            lon,
            max_boxes=max_boxes,
            max_area=max_area_km2 * PELYR_AREA_HEADROOM if max_area_km2 > 0 else 0,
            area_fn=box_area_km2,
        )

    def _is_classified(self, mmsi: int) -> bool:
        """True if the ship type of a vessel is known (tanker or not)."""
        if mmsi in self._rejected or mmsi in self._others:
            return True
        record = self._pelyr.get(mmsi) or {}
        return self._effective_shiptype(mmsi, record) is not None

    def _pelyr_static_candidates(self, limit: int) -> list[int]:
        """Vessels of unknown type whose static data is asked from Pelyr (rotating)."""
        return select_static_candidates(
            self._pelyr, self._pelyr_static_asked, self._is_classified, time.time(), limit
        )

    @callback
    def _on_stream_record(
        self,
        source: str,
        message: dict[str, Any],
        seen: float | None,
        attribution: str | None,
        ais_class: str | None,
    ) -> None:
        """Merge one message of a stream source."""
        if self._stopped:
            return
        cache = self._stream_caches.get(source)
        if cache is None:
            return
        extra: dict[str, Any] = {"attribution": attribution, "ais_class": ais_class}
        if self._ingest(cache, message, time.time(), seen=seen, extra=extra):
            self._schedule_push()

    @callback
    def _on_stream_state(self, _source: str) -> None:
        """A stream source ended, failed for good or recovered."""
        if not self._stopped:
            self._update_repairs()

    def _wanted_issues(self) -> dict[str, tuple[ir.IssueSeverity, str, dict[str, str]]]:
        """Repair issues that should exist now: {issue_id: (severity, key, placeholders)}."""
        wanted: dict[str, tuple[ir.IssueSeverity, str, dict[str, str]]] = {}
        aisstream = self._sources[SOURCE_AISSTREAM]
        replacement = bool(self._pelyr_key or self._openwaters_token)
        if self._aisstream_key:
            if aisstream.ended or aisstream.state == STREAM_STATE_ENDED:
                wanted[ISSUE_AISSTREAM_ENDED] = (ir.IssueSeverity.WARNING, ISSUE_AISSTREAM_ENDED, {})
            elif not replacement:
                wanted[ISSUE_AISSTREAM_SHUTDOWN] = (ir.IssueSeverity.WARNING, ISSUE_AISSTREAM_SHUTDOWN, {})
        for source_id, source in self._sources.items():
            if source.state != STREAM_STATE_ERROR or source.failure is None:
                continue
            if source.failure == FAILURE_AUTH:
                key = "stream_auth_failed"
            elif source.failure == FAILURE_GAVE_UP:
                key = "stream_gave_up"
            else:
                key = "stream_subscription_failed"
            wanted[ISSUE_STREAM_FAILED.format(source=source_id)] = (
                ir.IssueSeverity.ERROR,
                key,
                {"source": source.name},
            )
        return wanted

    @callback
    def _update_repairs(self) -> None:
        """Create or remove the repair issues of the stream sources."""
        wanted = self._wanted_issues()
        if self._issues is None:
            # First run: remove issues of a previous start that no longer apply
            known = {ISSUE_AISSTREAM_SHUTDOWN, ISSUE_AISSTREAM_ENDED}
            known.update(ISSUE_STREAM_FAILED.format(source=source) for source in STREAM_SOURCES)
            for issue_id in known - set(wanted):
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            self._issues = set()
        for issue_id in self._issues - set(wanted):
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        for issue_id, (severity, key, placeholders) in wanted.items():
            if issue_id in self._issues:
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                is_persistent=False,
                severity=severity,
                translation_key=key,
                translation_placeholders=placeholders or None,
                learn_more_url=DOCS_DATA_SOURCES_URL,
            )
        self._issues = set(wanted)

    def _source_notice(self, vessel_count: int) -> str | None:
        """Hint for the card instead of an empty map without explanation."""
        aisstream = self._sources[SOURCE_AISSTREAM]
        others_connected = any(
            source.state == STREAM_STATE_CONNECTED
            for source_id, source in self._sources.items()
            if source_id != SOURCE_AISSTREAM
        )
        replacement = bool(self._pelyr_key or self._openwaters_token)
        if self._aisstream_key and aisstream.state == STREAM_STATE_ENDED and not others_connected:
            return "aisstream_ended"
        if self._aisstream_key and not replacement:
            return "aisstream_ending"
        if vessel_count == 0 and any(
            source.state == STREAM_STATE_ERROR for source in self._sources.values()
        ):
            return "stream_error"
        return None

    # ------------------------------------------------------------------
    # Polling (housekeeping + AISHub)
    # ------------------------------------------------------------------
    async def _async_update_data(self) -> AisTankerData:
        """Poll AISHub when due and rebuild the snapshot."""
        ended = False
        for source in self._sources.values():
            ended = source.check_end() or ended
        if ended:
            self._update_repairs()
        await self._async_poll_aishub()
        return self._build_snapshot()

    def _next_zone(self) -> AisHubZone | None:
        """Rotate through the configured zones."""
        if not self._zones:
            return None
        zone = self._zones[self._aishub_zone_index % len(self._zones)]
        self._aishub_zone_index = (self._aishub_zone_index + 1) % len(self._zones)
        return zone

    async def _async_poll_aishub(self) -> None:
        """Request AISHub if enabled and the rate limit window allows it."""
        if not self._aishub_key:
            self._aishub_status = AISHUB_STATUS_DISABLED
            return

        now_mono = time.monotonic()
        if now_mono < self._aishub_blocked_until:
            return
        shared: dict[str, Any] = self.hass.data.setdefault(DOMAIN, {})
        last_request = shared.get(DATA_AISHUB_LAST_REQUEST)
        if last_request is not None and now_mono - last_request < self._aishub_interval:
            return

        zone = self._next_zone()
        shared[DATA_AISHUB_LAST_REQUEST] = now_mono
        zone_name = zone.name if zone else "global"

        try:
            records = await self._async_fetch_aishub(zone)
        except AisHubRateLimitedError as err:
            self._aishub_status = AISHUB_STATUS_RATE_LIMITED
            self._aishub_blocked_until = now_mono + (
                self._aishub_interval * AISHUB_RATE_LIMIT_BACKOFF_FACTOR
            )
            LOGGER.warning("AISHub rate limit hit (%s), backing off", err)
            return
        except AisHubError as err:
            self._aishub_status = f"error: {err}"
            LOGGER.warning("AISHub request for zone '%s' failed: %s", zone_name, err)
            return
        except (aiohttp.ClientError, TimeoutError) as err:
            self._aishub_status = f"error: connection failed ({type(err).__name__})"
            LOGGER.warning("AISHub connection error for zone '%s': %s", zone_name, err)
            return

        now = time.time()
        cutoff = now - self._stale_seconds
        added = 0
        for record in records:
            normalized = normalize_aishub_record(record, now, tankers_only=False)
            if normalized is None:
                continue
            mmsi, vessel = normalized
            if vessel["last_seen"] < cutoff:
                continue
            if mmsi in self._watchlist:
                fields = {key: value for key, value in vessel.items() if key != "last_seen"}
                self._watchlist.observe(
                    mmsi,
                    fields,
                    vessel["last_seen"],
                    SOURCE_AISHUB,
                    self._default_attribution(SOURCE_AISHUB),
                )
            if not is_tanker_type(vessel.get("shiptype")):
                continue
            self._aishub[mmsi] = vessel
            added += 1

        self._aishub_status = AISHUB_STATUS_OK
        self._aishub_last_sync = dt_util.utcnow().isoformat()
        self._aishub_last_zone = zone_name
        LOGGER.debug(
            "AISHub zone '%s': %d records, %d tankers accepted",
            zone_name,
            len(records),
            added,
        )

    async def _async_fetch_aishub(self, zone: AisHubZone | None) -> list[dict[str, Any]]:
        """Execute one AISHub request."""
        params: dict[str, str] = {
            "username": self._aishub_key,
            "format": "1",
            "output": "json",
            "compress": "0",
            "interval": str(self._stale_minutes),
        }
        if zone is not None:
            params["latmin"] = f"{zone.lat_min:g}"
            params["latmax"] = f"{zone.lat_max:g}"
            params["lonmin"] = f"{zone.lon_min:g}"
            params["lonmax"] = f"{zone.lon_max:g}"

        async with self._session.get(
            AISHUB_URL,
            params=params,
            timeout=aiohttp.ClientTimeout(total=AISHUB_REQUEST_TIMEOUT_SECONDS),
        ) as response:
            if response.status == 429:
                raise AisHubRateLimitedError("HTTP 429")
            if response.status != 200:
                raise AisHubError(f"HTTP {response.status}")
            raw = await response.text()

        try:
            payload = json.loads(raw)
        except ValueError as err:
            snippet = raw.strip()[:80]
            if "frequent" in snippet.lower():
                raise AisHubRateLimitedError(snippet) from err
            raise AisHubError("invalid JSON response") from err
        return split_aishub_payload(payload)

    # ------------------------------------------------------------------
    # Snapshot building
    # ------------------------------------------------------------------
    def _purge_stale(self, now: float) -> None:
        """Remove vessels without updates within the stale timeout."""
        cutoff = now - self._stale_seconds
        for mmsi in [m for m, r in self._local.items() if r.get("last_seen", 0.0) < cutoff]:
            del self._local[mmsi]
        for cache in self._stream_caches.values():
            for mmsi in [m for m, r in cache.items() if r.get("last_seen", 0.0) < cutoff]:
                del cache[mmsi]
        for mmsi in [m for m, r in self._aishub.items() if r.get("last_seen", 0.0) < cutoff]:
            del self._aishub[mmsi]
        for mmsi in [m for m, r in self._others.items() if r.get("last_seen", 0.0) < cutoff]:
            del self._others[mmsi]
        self._watchlist.purge(now, self._stale_seconds)
        self._trails.prune(now)
        self._prune_rejected(now)

    def _demo_records(self, now: float) -> list[tuple[int, dict[str, Any]]]:
        """Generate moving demo tankers."""
        elapsed = (now - self._demo_epoch) % DEMO_LOOP_SECONDS
        eta_base = dt_util.utcnow()
        result: list[tuple[int, dict[str, Any]]] = []
        for demo in DEMO_VESSELS:
            distance_km = float(demo["speed"]) * 1.852 * elapsed / 3600.0
            lat, lon = destination_point(
                float(demo["start_lat"]),
                float(demo["start_lon"]),
                float(demo["course"]),
                distance_km,
            )
            eta_dt = eta_base + timedelta(hours=int(demo["eta_offset_hours"]))
            record: dict[str, Any] = {
                key: value
                for key, value in demo.items()
                if key not in ("mmsi", "start_lat", "start_lon", "eta_offset_hours")
            }
            record["lat"] = lat
            record["lon"] = lon
            record["eta"] = eta_dt.strftime("%m-%d %H:%M")
            record["last_seen"] = now
            result.append((int(demo["mmsi"]), record))
        return result

    def _build_vessel(
        self,
        mmsi: int,
        rec: dict[str, Any],
        source: str,
        home_lat: float | None,
        home_lon: float | None,
    ) -> dict[str, Any]:
        """Build the public vessel dictionary with derived metrics."""
        shiptype: int | None = rec.get("shiptype")
        length_sum = int(rec.get("to_bow") or 0) + int(rec.get("to_stern") or 0)
        width_sum = int(rec.get("to_port") or 0) + int(rec.get("to_starboard") or 0)
        length_m: int | None = length_sum if length_sum > 0 else None
        width_m: int | None = width_sum if width_sum > 0 else None
        draught: float | None = rec.get("draught")
        lat = float(rec["lat"])
        lon = float(rec["lon"])

        distance_km: float | None = None
        bearing_deg: float | None = None
        if home_lat is not None and home_lon is not None:
            distance_km = round(haversine_km(home_lat, home_lon, lat, lon), 2)
            bearing_deg = round(initial_bearing_deg(home_lat, home_lon, lat, lon), 1)

        status: int | None = rec.get("status")
        speed: float | None = rec.get("speed")
        course: float | None = rec.get("course")
        last_seen = float(rec.get("last_seen") or time.time())

        return {
            "mmsi": mmsi,
            "name": rec.get("shipname") or f"MMSI {mmsi}",
            "vessel_type_code": shiptype,
            "vessel_type_label": tanker_label(shiptype),
            "vessel_class": vessel_class(length_m),
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "speed_knots": round(speed, 1) if speed is not None else None,
            "course": round(course, 1) if course is not None else None,
            "heading": rec.get("heading"),
            "draught_m": round(draught, 1) if draught is not None else None,
            "load_status": load_status(draught, length_m),
            "length_m": length_m,
            "width_m": width_m,
            "imo": rec.get("imo"),
            "callsign": rec.get("callsign"),
            "destination": rec.get("destination"),
            "eta": rec.get("eta"),
            "nav_status": nav_status_label(status),
            "nav_status_code": status,
            "distance_km": distance_km,
            "bearing_deg": bearing_deg,
            "source": source,
            "attribution": rec.get("attribution") or self._default_attribution(source),
            "last_seen": dt_util.utc_from_timestamp(last_seen).isoformat(),
            "zones": zones_containing(self._zones, lat, lon),
        }

    @staticmethod
    def _default_attribution(source: str) -> str | None:
        """Credit line for sources without their own attribution."""
        if source == SOURCE_AISHUB:
            return "Data: AISHub contributors (aishub.net)"
        if source == SOURCE_OPENWATERS:
            return OPENWATERS_ATTRIBUTION
        if source == SOURCE_PELYR:
            return "AIS data from Pelyr (pelyr.com), Pelyr Data Licence 2.0"
        return None

    @staticmethod
    def _build_other_vessel(
        mmsi: int,
        rec: dict[str, Any],
        home_lat: float | None,
        home_lon: float | None,
    ) -> dict[str, Any]:
        """Compact public dictionary for a non tanker ship from the local SDR."""
        shiptype: int | None = rec.get("shiptype")
        category, label = other_category(shiptype)
        length_sum = int(rec.get("to_bow") or 0) + int(rec.get("to_stern") or 0)
        lat = float(rec["lat"])
        lon = float(rec["lon"])
        distance_km: float | None = None
        bearing_deg: float | None = None
        if home_lat is not None and home_lon is not None:
            distance_km = round(haversine_km(home_lat, home_lon, lat, lon), 2)
            bearing_deg = round(initial_bearing_deg(home_lat, home_lon, lat, lon), 1)
        speed: float | None = rec.get("speed")
        course: float | None = rec.get("course")
        status: int | None = rec.get("status")
        last_seen = float(rec.get("last_seen") or time.time())
        return {
            "mmsi": mmsi,
            "name": rec.get("shipname") or f"MMSI {mmsi}",
            "vessel_type_code": shiptype,
            "category": category,
            "category_label": label,
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "speed_knots": round(speed, 1) if speed is not None else None,
            "course": round(course, 1) if course is not None else None,
            "heading": rec.get("heading"),
            "length_m": length_sum if length_sum > 0 else None,
            "imo": rec.get("imo"),
            "callsign": rec.get("callsign"),
            "destination": rec.get("destination"),
            "nav_status": nav_status_label(status) if status is not None else None,
            "distance_km": distance_km,
            "bearing_deg": bearing_deg,
            "source": SOURCE_LOCAL,
            "last_seen": dt_util.utc_from_timestamp(last_seen).isoformat(),
        }

    def _build_watchlist(self, vessels: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
        """Entries of the watchlist ships, sorted by name.

        A tanker on the map uses its map data. Nothing in an entry relates to
        the home location.
        """
        result: list[dict[str, Any]] = []
        ships = self._watchlist.ships()
        # Tankers on the map without a message of their own here (demo tankers)
        for mmsi in self._watchlist.mmsis.intersection(vessels):
            ships.setdefault(mmsi, {})
        for mmsi, record in ships.items():
            vessel = vessels.get(mmsi)
            if vessel is not None:
                entry = {key: vessel.get(key) for key in WATCHLIST_TANKER_FIELDS}
                entry["category"] = "tanker"
                entry["category_label"] = "Tanker"
            else:
                known = {k: v for k, v in self._static.get(mmsi, {}).items() if k != "ts"}
                entry = self._build_other_vessel(mmsi, {**known, **record}, None, None)
                del entry["distance_km"]
                del entry["bearing_deg"]
                source = record.get("source", SOURCE_LOCAL)
                entry["source"] = source
                entry["attribution"] = record.get("attribution") or self._default_attribution(source)
            entry["on_map"] = vessel is not None
            result.append(entry)
        result.sort(key=lambda v: (str(v["name"]).casefold(), v["mmsi"]))
        return result[:MAX_OVERVIEW_WATCHLIST]

    def _queue_watchlist_events(self, entries: list[dict[str, Any]]) -> None:
        """Queue an event for every watchlist ship that just showed up.

        During the warm-up window after a start the ships are only marked as
        present, so a restart does not report everything in sight.
        """
        new = set(self._watchlist.take_new())
        if not new or self.zone_warmup_active:
            return
        for entry in entries:
            if entry["mmsi"] in new:
                payload = {key: value for key, value in entry.items() if key != "on_map"}
                payload["reason"] = WATCHLIST_REASON_APPEARED
                self._watchlist_events_pending.append(payload)

    def _record_trails(self, ships: Iterable[dict[str, Any]]) -> None:
        """Add the published positions to the trails."""
        for ship in ships:
            seen = datetime.fromisoformat(ship["last_seen"]).timestamp()
            self._trails.add(ship["mmsi"], seen, ship["lat"], ship["lon"])

    def _build_snapshot(self) -> AisTankerData:
        """Merge all sources into a sorted snapshot."""
        now = time.time()
        self._purge_stale(now)
        # New day: the counters of today start at zero, also without reception
        self._receiver.roll(dt_util.now().date())

        home_lat: float | None = self.hass.config.latitude
        home_lon: float | None = self.hass.config.longitude

        vessels: dict[int, dict[str, Any]] = {}
        pending: set[int] = set()

        # The local SDR has priority. Between the stream sources (Pelyr, Open
        # Waters, aisstream.io) the newest position wins. Other sources only
        # fill fields that the chosen record does not have.
        stream_caches = tuple(self._stream_caches.items())
        for mmsi, record in self._local.items():
            shiptype = self._effective_shiptype(mmsi, record)
            if shiptype is None:
                pending.add(mmsi)
                continue
            if not is_tanker_type(shiptype) or "lat" not in record or "lon" not in record:
                continue
            merged: dict[str, Any] = {}
            if mmsi in self._aishub:
                merged.update(self._aishub[mmsi])
            for _, cache in sorted(
                ((s, c) for s, c in stream_caches if mmsi in c),
                key=lambda item: item[1][mmsi].get("last_seen", 0.0),
            ):
                merged.update(cache[mmsi])
            merged.pop("attribution", None)
            merged.update(record)
            merged["shiptype"] = shiptype
            vessels[mmsi] = self._build_vessel(mmsi, merged, SOURCE_LOCAL, home_lat, home_lon)

        stream_mmsi: set[int] = set()
        for _, cache in stream_caches:
            stream_mmsi.update(cache)
        for mmsi in stream_mmsi - set(vessels):
            records = sorted(
                ((source, cache[mmsi]) for source, cache in stream_caches if mmsi in cache),
                key=lambda item: item[1].get("last_seen", 0.0),
            )
            with_position = [item for item in records if "lat" in item[1] and "lon" in item[1]]
            primary_source, primary = with_position[-1] if with_position else records[-1]
            shiptype = self._effective_shiptype(mmsi, primary)
            if shiptype is None:
                pending.add(mmsi)
                continue
            if not is_tanker_type(shiptype) or "lat" not in primary or "lon" not in primary:
                continue
            pending.discard(mmsi)
            merged = {}
            if mmsi in self._aishub:
                merged.update(self._aishub[mmsi])
            for _, other in records:
                merged.update(other)
            merged.update(primary)
            merged["shiptype"] = shiptype
            vessels[mmsi] = self._build_vessel(mmsi, merged, primary_source, home_lat, home_lon)

        for mmsi, record in self._aishub.items():
            if mmsi in vessels:
                continue
            vessels[mmsi] = self._build_vessel(mmsi, record, SOURCE_AISHUB, home_lat, home_lon)

        if self._demo_enabled:
            for mmsi, record in self._demo_records(now):
                if mmsi not in vessels:
                    vessels[mmsi] = self._build_vessel(
                        mmsi, record, SOURCE_DEMO, home_lat, home_lon
                    )

        others: list[dict[str, Any]] = []
        for mmsi, record in self._others.items():
            if mmsi in vessels or "lat" not in record or "lon" not in record:
                continue
            others.append(self._build_other_vessel(mmsi, record, home_lat, home_lon))
        # Ships of the local SDR whose type is not known yet (no static message so far)
        for mmsi in pending:
            record = self._local.get(mmsi)
            if (
                record is None
                or mmsi in vessels
                or mmsi in self._others
                or not is_ship_mmsi(mmsi)
                or "lat" not in record
                or "lon" not in record
            ):
                continue
            others.append(self._build_other_vessel(mmsi, record, home_lat, home_lon))
        others.sort(
            key=lambda v: (
                v["distance_km"] is None,
                v["distance_km"] if v["distance_km"] is not None else 0.0,
                v["mmsi"],
            )
        )

        ordered = sorted(
            vessels.values(),
            key=lambda v: (
                v["distance_km"] is None,
                v["distance_km"] if v["distance_km"] is not None else 0.0,
                v["mmsi"],
            ),
        )
        watched = self._build_watchlist(vessels)
        if self._watchlist:
            for ship in (*ordered, *others):
                ship["watchlist"] = ship["mmsi"] in self._watchlist
        self._queue_watchlist_events(watched)
        self._record_trails(ordered)
        self._record_trails(others)
        drawn = {ship["mmsi"] for ship in others}
        self._record_trails(v for v in watched if not v["on_map"] and v["mmsi"] not in drawn)
        tracked = [vessel["mmsi"] for vessel in ordered[: self._max_tracked]]
        self._detect_zone_transitions(vessels)
        aisstream = self._sources[SOURCE_AISSTREAM]
        aisstream_status = aisstream.as_dict()

        return AisTankerData(
            vessels=ordered,
            by_mmsi={vessel["mmsi"]: vessel for vessel in ordered},
            tracked_mmsi=tracked,
            local_count=sum(1 for v in ordered if v["source"] == SOURCE_LOCAL),
            aisstream_count=sum(1 for v in ordered if v["source"] == SOURCE_AISSTREAM),
            pelyr_count=sum(1 for v in ordered if v["source"] == SOURCE_PELYR),
            openwaters_count=sum(1 for v in ordered if v["source"] == SOURCE_OPENWATERS),
            aishub_count=sum(1 for v in ordered if v["source"] == SOURCE_AISHUB),
            demo_count=sum(1 for v in ordered if v["source"] == SOURCE_DEMO),
            pending_count=len(pending - set(vessels)),
            other_vessels=others[:MAX_OVERVIEW_OTHER_VESSELS],
            other_count=len(others),
            last_aishub_sync=self._aishub_last_sync,
            aishub_status=self._aishub_status,
            aishub_last_zone=self._aishub_last_zone,
            aishub_zones=[zone.name for zone in self._zones] if self._aishub_key else [],
            mqtt_enabled=self._mqtt_enabled,
            mqtt_topic=self._mqtt_topic if self._mqtt_enabled else None,
            mqtt_messages_total=self._mqtt_messages_total,
            mqtt_last_message=(
                dt_util.utc_from_timestamp(self._mqtt_last_message).isoformat()
                if self._mqtt_last_message is not None
                else None
            ),
            aisstream_status=aisstream.state,
            aisstream_messages_total=aisstream.messages_total,
            aisstream_last_message=aisstream_status["last_message"],
            sources={source_id: self._sources[source_id].as_dict() for source_id in STREAM_SOURCES},
            attributions=self._attributions([*ordered, *watched]),
            source_notice=self._source_notice(len(ordered)),
            watchlist_vessels=watched,
            watchlist_size=len(self._watchlist.mmsis),
        )

    def _attributions(self, vessels: list[dict[str, Any]]) -> list[str]:
        """Credit lines for the data on the map (Pelyr requires its credit)."""
        lines: list[str] = []
        pelyr = self._sources[SOURCE_PELYR]
        if isinstance(pelyr, PelyrSource) and pelyr.state == STREAM_STATE_CONNECTED:
            lines.extend(pelyr.attributions)
        for vessel in vessels:
            text = vessel.get("attribution")
            if text and text not in lines:
                lines.append(text)
        return lines

    # ------------------------------------------------------------------
    # Zone events
    # ------------------------------------------------------------------
    def _detect_zone_transitions(self, vessels: dict[int, dict[str, Any]]) -> None:
        """Compare zone membership with the previous snapshot and queue events.

        The first snapshot only sets the baseline. During the warm-up window
        after a start, tankers that show up inside a zone (reason 'appeared')
        do not fire 'entered', so a restart does not trigger every automation.
        Events are fired after the listeners were updated, see
        async_update_listeners.
        """
        if not self._zones:
            return
        current: dict[int, tuple[tuple[str, ...], dict[str, Any]]] = {
            mmsi: (tuple(vessel["zones"]), vessel)
            for mmsi, vessel in vessels.items()
            if vessel.get("zones")
        }
        previous = self._zone_state
        seen_before = self._zone_seen
        self._zone_state = current
        self._zone_seen = set(vessels)
        if previous is None:
            return

        warmup = self.zone_warmup_active
        pending = self._zone_events_pending

        for mmsi, (zones_before, last_vessel) in previous.items():
            zones_now = current[mmsi][0] if mmsi in current else ()
            left = [zone for zone in zones_before if zone not in zones_now]
            if not left:
                continue
            vessel = vessels.get(mmsi)
            reason = ZONE_REASON_MOVED if vessel is not None else ZONE_REASON_LOST
            for zone in left:
                pending.append(
                    (ZONE_EVENT_TYPE_LEFT, zone_event_payload(vessel or last_vessel, zone, reason))
                )

        for mmsi, (zones_now, vessel) in current.items():
            zones_before = previous[mmsi][0] if mmsi in previous else ()
            entered = [zone for zone in zones_now if zone not in zones_before]
            if not entered:
                continue
            reason = ZONE_REASON_MOVED if mmsi in seen_before else ZONE_REASON_APPEARED
            if warmup and reason == ZONE_REASON_APPEARED:
                continue
            for zone in entered:
                pending.append((ZONE_EVENT_TYPE_ENTERED, zone_event_payload(vessel, zone, reason)))

    @callback
    def async_update_listeners(self) -> None:
        """Update all listeners, then fire the queued zone and watchlist events."""
        super().async_update_listeners()
        self._async_fire_zone_events()
        self._async_fire_watchlist_events()

    @callback
    def _async_fire_watchlist_events(self) -> None:
        """Fire the queued watchlist events on the bus."""
        if not self._watchlist_events_pending:
            return
        events, self._watchlist_events_pending = self._watchlist_events_pending, []
        if self._stopped:
            return
        for payload in events:
            self._watchlist_events_total += 1
            LOGGER.debug("Watchlist ship %s (%s) seen", payload.get("name"), payload.get("mmsi"))
            self.hass.bus.async_fire(EVENT_WATCHLIST_SEEN, payload)

    @callback
    def _async_fire_zone_events(self) -> None:
        """Fire queued zone events on the bus and to the event entities."""
        if not self._zone_events_pending:
            return
        events, self._zone_events_pending = self._zone_events_pending, []
        if self._stopped:
            return
        signal = SIGNAL_ZONE_EVENT.format(entry_id=self.config_entry.entry_id)
        for event_type, payload in events:
            self._zone_events_total[event_type] = self._zone_events_total.get(event_type, 0) + 1
            bus_event = EVENT_ZONE_ENTERED if event_type == ZONE_EVENT_TYPE_ENTERED else EVENT_ZONE_LEFT
            LOGGER.debug(
                "Tanker %s (%s) %s zone '%s' (%s)",
                payload.get("name"),
                payload.get("mmsi"),
                event_type,
                payload.get("zone"),
                payload.get("reason"),
            )
            self.hass.bus.async_fire(bus_event, payload)
            async_dispatcher_send(self.hass, signal, event_type, payload)


type AisTankerConfigEntry = ConfigEntry[AisTankerCoordinator]
