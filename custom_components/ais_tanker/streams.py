"""Websocket stream sources: Pelyr, Open Waters AIS and aisstream.io.

All three are long lived websocket connections that push AIS messages in real
time. They share the reconnect logic, the status handling (disabled /
connecting / connected / ended / error) and the way records are handed to the
coordinator. Open Waters speaks the aisstream.io protocol, so both use the same
client with a different endpoint; Pelyr has its own protocol (welcome frame,
subscribe within 5 s, bbox with west/south/east/north, heartbeats).

API keys are only sent to the server: as the Authorization header (Pelyr) or
inside the subscribe message (aisstream.io protocol). They never appear in a
URL or in the log.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import math
import random
import time
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    AISSTREAM_END_DATE,
    AISSTREAM_MESSAGE_TYPES,
    LOGGER,
    PELYR_ATTRIBUTION_FALLBACK,
    PELYR_CLOSE_KEY_REVOKED,
    PELYR_CLOSE_SERVER_RESTART,
    PELYR_CLOSE_SUBSCRIPTION_TOO_LARGE,
    PELYR_CLOSE_TOO_MANY_CONNECTIONS,
    PELYR_DEFAULT_MAX_AREA_KM2,
    PELYR_DEFAULT_MAX_BOXES,
    PELYR_DEFAULT_MAX_MMSI,
    PELYR_POSITION_MSG_TYPES,
    PELYR_POSITION_SUB_ID,
    PELYR_RESTART_DELAY_MAX_SECONDS,
    PELYR_RESTART_DELAY_MIN_SECONDS,
    PELYR_STATIC_HOLD_SECONDS,
    PELYR_STATIC_MSG_TYPES,
    PELYR_STATIC_RETRY_SECONDS,
    PELYR_STATIC_SUB_ID,
    PELYR_STATIC_UPDATE_SECONDS,
    PELYR_TOO_MANY_CONNECTIONS_DELAY_SECONDS,
    PELYR_URL,
    PELYR_WELCOME_TIMEOUT_SECONDS,
    SHIP_MMSI_MAX,
    SHIP_MMSI_MIN,
    SOURCE_PELYR,
    STREAM_BACKOFF_MAX_SECONDS,
    STREAM_BACKOFF_MIN_SECONDS,
    STREAM_HEARTBEAT_SECONDS,
    STREAM_STABLE_SECONDS,
    STREAM_STATE_CONNECTED,
    STREAM_STATE_CONNECTING,
    STREAM_STATE_DISABLED,
    STREAM_STATE_ENDED,
    STREAM_STATE_ERROR,
)

# Pelyr measures box areas on a sphere with this radius
PELYR_EARTH_RADIUS_KM = 6371.0

# Seconds after subscribing before the first static data list is sent
PELYR_STATIC_FIRST_DELAY_SECONDS = 30.0

# Why a source stopped for good (until the next reload), used for repairs
FAILURE_AUTH = "auth"
FAILURE_SUBSCRIPTION = "subscription"
FAILURE_GAVE_UP = "gave_up"

# (source, AIS-catcher style message, receive timestamp, attribution, AIS class)
RecordCallback = Callable[[str, dict[str, Any], float | None, str | None, str | None], None]
StateCallback = Callable[[str], None]

_WS_CLOSED_TYPES = (
    aiohttp.WSMsgType.CLOSE,
    aiohttp.WSMsgType.CLOSING,
    aiohttp.WSMsgType.CLOSED,
    aiohttp.WSMsgType.ERROR,
)


# ---------------------------------------------------------------------------
# Bounding boxes
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Box:
    """Geographic bounding box (degrees)."""

    south: float
    north: float
    west: float
    east: float


def box_area_km2(box: Box) -> float:
    """Area of a lat/lon box on a sphere (the way Pelyr measures it)."""
    lat1 = math.radians(box.south)
    lat2 = math.radians(box.north)
    d_lon = math.radians(box.east - box.west)
    return PELYR_EARTH_RADIUS_KM**2 * abs(d_lon) * abs(math.sin(lat2) - math.sin(lat1))


def box_area_sqdeg(box: Box) -> float:
    """Area of a lat/lon box in square degrees (the way Open Waters measures it)."""
    return abs(box.north - box.south) * abs(box.east - box.west)


def _clamp(value: float, low: float, high: float) -> float:
    """Clamp a value to [low, high]."""
    return max(low, min(high, value))


def distance_to_box_deg(box: Box, lat: float, lon: float) -> float:
    """Approximate distance in degrees from a point to a box (0 inside)."""
    d_lat = lat - _clamp(lat, box.south, box.north)
    d_lon = (lon - _clamp(lon, box.west, box.east)) * math.cos(math.radians(lat))
    return math.hypot(d_lat, d_lon)


def shrink_box(box: Box, factor: float, lat: float, lon: float) -> Box:
    """Scale both spans of a box by factor, centred on its point nearest to lat/lon.

    The result always stays inside the original box.
    """
    factor = _clamp(factor, 0.0, 1.0)
    height = (box.north - box.south) * factor
    width = (box.east - box.west) * factor
    centre_lat = _clamp(lat, box.south, box.north)
    centre_lon = _clamp(lon, box.west, box.east)
    south = _clamp(centre_lat - height / 2, box.south, box.north - height)
    west = _clamp(centre_lon - width / 2, box.west, box.east - width)
    return Box(
        round(south, 4),
        round(south + height, 4),
        round(west, 4),
        round(west + width, 4),
    )


def shrink_box_to_area(
    box: Box,
    max_area: float,
    lat: float,
    lon: float,
    area_fn: Callable[[Box], float],
) -> Box | None:
    """Largest scaled copy of the box (around the point nearest home) within max_area."""
    area = area_fn(box)
    if area <= max_area:
        return box
    if max_area <= 0 or area <= 0:
        return None
    factor = math.sqrt(max_area / area) * 0.999
    for _ in range(60):
        candidate = shrink_box(box, factor, lat, lon)
        if area_fn(candidate) <= max_area:
            if candidate.north > candidate.south and candidate.east > candidate.west:
                return candidate
            return None
        factor *= 0.97
    return None


def fit_boxes(
    boxes: list[Box],
    home_lat: float,
    home_lon: float,
    *,
    max_boxes: int,
    max_area: float,
    area_fn: Callable[[Box], float],
    min_fraction: float = 0.01,
) -> list[Box]:
    """Cut a list of boxes down to the limits of a stream plan.

    Boxes nearest to home come first. They are taken whole while they fit;
    the first box that does not fit any more is shrunk around its point
    nearest to home to the area that is left, and the rest is dropped.
    max_boxes / max_area of 0 or less mean "no limit".
    """
    if not boxes:
        return []
    limit_area = max_area if max_area > 0 else math.inf
    ordered = sorted(boxes, key=lambda b: (distance_to_box_deg(b, home_lat, home_lon), area_fn(b)))
    result: list[Box] = []
    used = 0.0
    for box in ordered:
        if max_boxes > 0 and len(result) >= max_boxes:
            break
        area = area_fn(box)
        remaining = limit_area - used
        if area <= remaining:
            result.append(box)
            used += area
            continue
        if remaining < limit_area * min_fraction:
            break
        shrunk = shrink_box_to_area(box, remaining, home_lat, home_lon, area_fn)
        if shrunk is not None:
            result.append(shrunk)
        break
    return result


# ---------------------------------------------------------------------------
# Message helpers
# ---------------------------------------------------------------------------
def parse_timestamp(value: Any) -> float | None:
    """Parse an ISO 8601 timestamp ('2026-12-22T07:00:00Z') or epoch seconds / ms."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number) or number <= 0:
            return None
        return number / 1000.0 if number > 1e11 else number
    text = str(value).strip()
    if not text:
        return None
    # aisstream.io style: '2026-12-22 07:00:00.123456789 +0000 UTC'
    if text.endswith(" UTC"):
        text = text[:-4].strip()
        parts = text.split(" ")
        if len(parts) == 3:
            day, clock, offset = parts
            if "." in clock:
                whole, frac = clock.split(".", 1)
                clock = f"{whole}.{frac[:6]}"
            text = f"{day}T{clock}{offset[:3]}:{offset[3:]}"
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.timestamp()


def convert_pelyr_data(data: Any) -> dict[str, Any] | None:
    """Translate the data object of a Pelyr position frame into AIS-catcher style JSON."""
    if not isinstance(data, dict):
        return None
    mmsi = data.get("mmsi")
    if mmsi is None:
        return None
    out: dict[str, Any] = {
        "mmsi": mmsi,
        "type": data.get("msg_type"),
        "lat": data.get("lat"),
        "lon": data.get("lon"),
        "speed": data.get("sog"),
        "course": data.get("cog"),
        "heading": data.get("heading"),
        "status": data.get("nav_status"),
        "shipname": data.get("shipname"),
        "shiptype": data.get("shiptype"),
        "imo": data.get("imo"),
        "callsign": data.get("callsign"),
        "destination": data.get("destination"),
        "draught": data.get("draught"),
        "eta": data.get("eta"),
        "to_bow": data.get("dim_a"),
        "to_stern": data.get("dim_b"),
        "to_port": data.get("dim_c"),
        "to_starboard": data.get("dim_d"),
    }
    # Some records only carry length / beam instead of the four dimensions
    if out["to_bow"] is None and out["to_stern"] is None and data.get("length") is not None:
        out["to_bow"] = data.get("length")
    if out["to_port"] is None and out["to_starboard"] is None and data.get("beam") is not None:
        out["to_port"] = data.get("beam")
    return {key: value for key, value in out.items() if value is not None}


def ais_class_for_type(msg_type: Any) -> str | None:
    """AIS transponder class from a message type (1-3 = class A, 18/19/24 = class B)."""
    if msg_type in (1, 2, 3, 5):
        return "A"
    if msg_type in (18, 19, 24):
        return "B"
    return None


def pelyr_position_subscription(boxes: list[Box]) -> dict[str, Any]:
    """Pelyr subscribe frame for position reports inside the boxes."""
    return {
        "type": "subscribe",
        "id": PELYR_POSITION_SUB_ID,
        "bbox": [
            {"west": box.west, "south": box.south, "east": box.east, "north": box.north}
            for box in boxes
        ],
        "msg_types": list(PELYR_POSITION_MSG_TYPES),
        "fields": "full",
    }


def pelyr_static_subscription(mmsi: list[int]) -> dict[str, Any]:
    """Pelyr subscribe frame for static data (type 5 / 24) of a list of vessels."""
    return {
        "type": "subscribe",
        "id": PELYR_STATIC_SUB_ID,
        "mmsi": list(mmsi),
        "msg_types": list(PELYR_STATIC_MSG_TYPES),
        "include_positionless": True,
        "fields": "full",
    }


def aisstream_subscription(key: str, boxes: list[Box]) -> dict[str, Any]:
    """Subscribe message of the aisstream.io protocol (aisstream.io, Open Waters)."""
    return {
        "APIKey": key,
        "BoundingBoxes": [[[box.south, box.west], [box.north, box.east]] for box in boxes],
        "FilterMessageTypes": list(AISSTREAM_MESSAGE_TYPES),
    }


def is_permanent_stream_error(error: str) -> str | None:
    """Failure kind for an error frame of the aisstream.io protocol, None if temporary."""
    text = error.lower()
    if "key" in text and ("not valid" in text or "invalid" in text or "expired" in text):
        return FAILURE_AUTH
    if "token" in text and ("not valid" in text or "invalid" in text or "expired" in text):
        return FAILURE_AUTH
    if "not allowed" in text or "too many mmsi" in text or "bounding box" in text:
        return FAILURE_SUBSCRIPTION
    return None


def select_static_candidates(
    records: dict[int, dict[str, Any]],
    asked: dict[int, float],
    is_known: Callable[[int], bool],
    now: float,
    limit: int,
) -> list[int]:
    """Choose up to `limit` vessels whose static data (type, name) is asked for.

    Ships of unknown type are rotated through the list: each one stays for
    PELYR_STATIC_HOLD_SECONDS (class A ships send type 5 every 6 minutes),
    then makes room for the next. A ship that did not answer is asked again
    after PELYR_STATIC_RETRY_SECONDS at the earliest. Class A transponders
    (merchant ships, all tankers) come before class B, moving ships before
    ships at rest, recently heard ships first. `asked` is updated in place.
    """
    for mmsi in [m for m, ts in asked.items() if now - ts >= PELYR_STATIC_RETRY_SECONDS]:
        del asked[mmsi]
    if limit <= 0:
        return []

    keep = sorted(
        mmsi
        for mmsi, ts in asked.items()
        if now - ts < PELYR_STATIC_HOLD_SECONDS and mmsi in records and not is_known(mmsi)
    )[:limit]

    candidates: list[tuple[int, int, float, int]] = []
    for mmsi, record in records.items():
        if mmsi in asked or is_known(mmsi):
            continue
        if not (isinstance(mmsi, int) and SHIP_MMSI_MIN <= mmsi <= SHIP_MMSI_MAX):
            continue
        if "lat" not in record or "lon" not in record:
            continue
        ais_class = record.get("ais_class")
        class_rank = 0 if ais_class == "A" else 1 if ais_class is None else 2
        speed = record.get("speed")
        moving_rank = 0 if isinstance(speed, (int, float)) and speed >= 3.0 else 1
        candidates.append((class_rank, moving_rank, -float(record.get("last_seen") or 0.0), mmsi))
    candidates.sort()

    chosen = list(keep)
    for *_, mmsi in candidates:
        if len(chosen) >= limit:
            break
        chosen.append(mmsi)
        asked[mmsi] = now
    return sorted(chosen)


@dataclass(slots=True)
class SessionResult:
    """How one websocket session ended."""

    reason: str
    received: bool = False
    stable: bool = False
    failure: str | None = None
    delay: float | None = None


def pelyr_close_result(code: int | None, received: bool, stable: bool) -> SessionResult:
    """Decide what to do after Pelyr closed the connection with a close code."""
    reason = f"closed by server (code {code})"
    if code == PELYR_CLOSE_KEY_REVOKED:
        return SessionResult("key revoked or account suspended (4011)", received, stable, FAILURE_AUTH)
    if code == 4002:
        return SessionResult("key scope narrowed (4002)", received, stable, FAILURE_AUTH)
    if code == PELYR_CLOSE_SERVER_RESTART:
        delay = random.uniform(PELYR_RESTART_DELAY_MIN_SECONDS, PELYR_RESTART_DELAY_MAX_SECONDS)
        return SessionResult("server restart (4012)", received, True, delay=delay)
    if code == PELYR_CLOSE_TOO_MANY_CONNECTIONS:
        return SessionResult(
            "too many connections for this key (4005)",
            received,
            stable,
            delay=float(PELYR_TOO_MANY_CONNECTIONS_DELAY_SECONDS),
        )
    if code in (4008, 4009):
        return SessionResult(f"too much data (code {code})", received, stable, delay=60.0)
    if code == PELYR_CLOSE_SUBSCRIPTION_TOO_LARGE:
        return SessionResult("subscription too large (4014)", received, stable, delay=5.0)
    return SessionResult(reason, received, stable)


# ---------------------------------------------------------------------------
# Base client
# ---------------------------------------------------------------------------
class StreamSource:
    """A websocket AIS source with reconnect, backoff and status."""

    source: str = ""
    name: str = ""
    url: str = ""
    compress: int = 0

    def __init__(
        self,
        hass: HomeAssistant,
        session: aiohttp.ClientSession,
        key: str,
        on_record: RecordCallback,
        on_state: StateCallback | None = None,
        *,
        end_timestamp: float | None = None,
        max_failed_connects: int = 0,
    ) -> None:
        """Initialize the source."""
        self.hass = hass
        self._session = session
        self._key = key.strip()
        self._on_record = on_record
        self._on_state = on_state
        self._end_timestamp = end_timestamp
        self._max_failed_connects = max_failed_connects
        self._task: asyncio.Task[None] | None = None
        self._stopped = False
        self.clock: Callable[[], float] = time.time
        self.state: str = STREAM_STATE_CONNECTING if self._key else STREAM_STATE_DISABLED
        self.detail: str | None = None
        self.failure: str | None = None
        self.messages_total: int = 0
        self.last_message: float | None = None
        self.connected_since: float | None = None
        if self._key and self.ended:
            self._set_ended(notify=False)

    # -- properties -------------------------------------------------------
    @property
    def enabled(self) -> bool:
        """True if a key / token is configured."""
        return bool(self._key)

    @property
    def ended(self) -> bool:
        """True once the service was switched off for good."""
        return self._end_timestamp is not None and self.clock() >= self._end_timestamp

    @property
    def running(self) -> bool:
        """True while the connection task is alive."""
        return self._task is not None and not self._task.done()

    def as_dict(self) -> dict[str, Any]:
        """Public status (no key)."""
        return {
            "name": self.name,
            "state": self.state,
            "detail": self.detail,
            "messages_total": self.messages_total,
            "last_message": (
                datetime.fromtimestamp(self.last_message, UTC).isoformat()
                if self.last_message is not None
                else None
            ),
        }

    # -- lifecycle --------------------------------------------------------
    def start(self, entry: ConfigEntry) -> None:
        """Start the connection task (no-op without key or after the end date)."""
        if not self._key or self.state == STREAM_STATE_ENDED or self.running:
            return
        self._stopped = False
        self._task = entry.async_create_background_task(
            self.hass, self._async_loop(), name=f"ais_tanker_{self.source}"
        )

    def stop(self) -> None:
        """Stop the connection task (idempotent)."""
        self._stopped = True
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def check_end(self) -> bool:
        """Stop for good once the end date passed. Returns True if it just ended."""
        if not self._key or self.state == STREAM_STATE_ENDED or not self.ended:
            return False
        self.stop()
        self._set_ended()
        return True

    # -- state helpers ----------------------------------------------------
    def _notify(self) -> None:
        if self._on_state is not None:
            self._on_state(self.source)

    def _set_ended(self, notify: bool = True) -> None:
        self.state = STREAM_STATE_ENDED
        self.detail = f"{self.name} was switched off on {AISSTREAM_END_DATE}"
        self.failure = None
        self.connected_since = None
        LOGGER.info("%s has ended (%s); not connecting any more", self.name, AISSTREAM_END_DATE)
        if notify:
            self._notify()

    def _set_connected(self) -> None:
        if self.state == STREAM_STATE_CONNECTED:
            return
        previous_failure = self.failure
        self.state = STREAM_STATE_CONNECTED
        self.detail = None
        self.failure = None
        self.connected_since = self.clock()
        LOGGER.info("%s connected", self.name)
        if previous_failure is not None:
            self._notify()

    def _set_failed(self, kind: str, reason: str) -> None:
        """Stop for good (until the next reload) after a permanent error."""
        self.state = STREAM_STATE_ERROR
        self.detail = reason
        self.failure = kind
        self.connected_since = None
        LOGGER.warning("%s stopped: %s. Not reconnecting until the integration is reloaded", self.name, reason)
        self._notify()

    def _record(
        self,
        message: dict[str, Any],
        seen: float | None,
        attribution: str | None,
        ais_class: str | None,
    ) -> None:
        self.messages_total += 1
        self.last_message = self.clock()
        self._on_record(self.source, message, seen, attribution, ais_class)

    # -- connection loop --------------------------------------------------
    def _headers(self) -> dict[str, str]:
        """HTTP headers for the websocket handshake."""
        return {}

    async def _async_session(self, ws: aiohttp.ClientWebSocketResponse) -> SessionResult:
        """Run one connected session."""
        raise NotImplementedError

    async def _async_connect_once(self) -> SessionResult:
        """Open one websocket connection and run it until it closes."""
        try:
            async with self._session.ws_connect(
                self.url,
                headers=self._headers(),
                heartbeat=STREAM_HEARTBEAT_SECONDS,
                compress=self.compress,
            ) as ws:
                return await self._async_session(ws)
        except aiohttp.WSServerHandshakeError as err:
            if err.status in (401, 403):
                return SessionResult(f"key rejected (HTTP {err.status})", failure=FAILURE_AUTH)
            if err.status == 400:
                return SessionResult("request rejected (HTTP 400)", failure=FAILURE_SUBSCRIPTION)
            if err.status in (429, 503):
                return SessionResult(f"server busy (HTTP {err.status})", delay=120.0)
            return SessionResult(f"handshake failed (HTTP {err.status})")
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as err:
            return SessionResult(f"{type(err).__name__}")

    async def _async_loop(self) -> None:
        """Keep the connection open with exponential backoff."""
        backoff = float(STREAM_BACKOFF_MIN_SECONDS)
        failed_connects = 0
        while not self._stopped:
            if self.ended:
                self._set_ended()
                return
            if self.state != STREAM_STATE_ERROR:
                # While retrying after an error the error stays visible
                self.state = STREAM_STATE_CONNECTING
            result = await self._async_connect_once()
            self.connected_since = None
            if self._stopped:
                return
            if self.ended:
                self._set_ended()
                return
            if result.failure is not None:
                self._set_failed(result.failure, result.reason)
                return
            failed_connects = 0 if result.received else failed_connects + 1
            if self._max_failed_connects and failed_connects >= self._max_failed_connects:
                self._set_failed(
                    FAILURE_GAVE_UP,
                    f"no data after {failed_connects} connection attempts (last: {result.reason})",
                )
                return
            if result.stable or result.received:
                backoff = float(STREAM_BACKOFF_MIN_SECONDS)
            delay = result.delay if result.delay is not None else backoff + random.uniform(0.0, backoff / 2)
            self.state = STREAM_STATE_CONNECTING if result.received else STREAM_STATE_ERROR
            self.detail = f"{result.reason}, reconnecting in {delay:.0f} s"
            LOGGER.warning("%s disconnected (%s), reconnecting in %.0f s", self.name, result.reason, delay)
            await asyncio.sleep(delay)
            if result.delay is None:
                backoff = min(backoff * 2, float(STREAM_BACKOFF_MAX_SECONDS))


# ---------------------------------------------------------------------------
# aisstream.io protocol (aisstream.io, Open Waters AIS)
# ---------------------------------------------------------------------------
class AisstreamProtocolSource(StreamSource):
    """Client for the aisstream.io websocket protocol."""

    compress = 15

    def __init__(
        self,
        hass: HomeAssistant,
        session: aiohttp.ClientSession,
        key: str,
        on_record: RecordCallback,
        on_state: StateCallback | None = None,
        *,
        source: str,
        name: str,
        url: str,
        boxes: Callable[[], list[Box]],
        convert: Callable[[dict[str, Any]], dict[str, Any] | None],
        attribution: str | None = None,
        end_timestamp: float | None = None,
        max_failed_connects: int = 0,
    ) -> None:
        """Initialize the client."""
        self.source = source
        self.name = name
        self.url = url
        self._boxes = boxes
        self._convert = convert
        self._attribution = attribution
        super().__init__(
            hass,
            session,
            key,
            on_record,
            on_state,
            end_timestamp=end_timestamp,
            max_failed_connects=max_failed_connects,
        )

    def subscription(self) -> dict[str, Any]:
        """Subscribe message for the current boxes."""
        return aisstream_subscription(self._key, self._boxes())

    async def _async_session(self, ws: aiohttp.ClientWebSocketResponse) -> SessionResult:
        """Send the subscription and process frames until the connection closes."""
        boxes = self._boxes()
        if not boxes:
            return SessionResult("no area to subscribe", failure=FAILURE_SUBSCRIPTION)
        await ws.send_str(json.dumps(aisstream_subscription(self._key, boxes)))
        started = time.monotonic()
        received = False
        LOGGER.debug("%s: subscription sent (%d boxes)", self.name, len(boxes))
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                text = msg.data
            elif msg.type == aiohttp.WSMsgType.BINARY:
                text = msg.data.decode("utf-8", errors="ignore")
            elif msg.type in _WS_CLOSED_TYPES:
                break
            else:
                continue
            error = self.handle_text(text)
            if error is not None:
                stable = time.monotonic() - started >= STREAM_STABLE_SECONDS
                kind = is_permanent_stream_error(error)
                delay = 120.0 if "concurrent" in error.lower() else None
                return SessionResult(f"server error: {error[:120]}", received, stable, kind, delay)
            received = received or self.state == STREAM_STATE_CONNECTED
        stable = time.monotonic() - started >= STREAM_STABLE_SECONDS
        return SessionResult(f"closed by server (code {ws.close_code})", received, stable)

    def handle_text(self, text: str) -> str | None:
        """Handle one frame. Returns the error text of an error frame."""
        try:
            obj = json.loads(text)
        except ValueError:
            return None
        if not isinstance(obj, dict):
            return None
        error = obj.get("error") or obj.get("Error")
        if error:
            LOGGER.warning("%s error: %s", self.name, str(error)[:200])
            return str(error)
        self._set_connected()
        converted = self._convert(obj)
        if converted is None:
            return None
        meta = obj.get("MetaData")
        seen = parse_timestamp(meta.get("time_utc")) if isinstance(meta, dict) else None
        self._record(converted, seen, self._attribution, ais_class_for_type(converted.get("type")))
        return None


# ---------------------------------------------------------------------------
# Pelyr
# ---------------------------------------------------------------------------
class PelyrSource(StreamSource):
    """Client for the Pelyr AIS stream."""

    source = SOURCE_PELYR
    name = "Pelyr"
    url = PELYR_URL

    def __init__(
        self,
        hass: HomeAssistant,
        session: aiohttp.ClientSession,
        key: str,
        on_record: RecordCallback,
        on_state: StateCallback | None = None,
        *,
        boxes: Callable[[int, float], list[Box]],
        static_candidates: Callable[[int], list[int]],
    ) -> None:
        """Initialize the client."""
        self._boxes = boxes
        self._static_candidates = static_candidates
        self.sources: dict[str, dict[str, str]] = {}
        self.limits: dict[str, Any] = {}
        self.subscribed_boxes: int = 0
        self.static_mmsi: list[int] = []
        self._mmsi_cap: int = PELYR_DEFAULT_MAX_MMSI
        self._mmsi_reduced: int | None = None
        self._area_factor: float = 1.0
        self._too_large_count: int = 0
        self._notes_logged: set[str] = set()
        self._license_reconnected: bool = False
        super().__init__(hass, session, key, on_record, on_state)

    def _headers(self) -> dict[str, str]:
        """The key goes into the Authorization header only, never into the URL."""
        return {"Authorization": f"Bearer {self._key}"}

    @property
    def attributions(self) -> list[str]:
        """Attribution lines of all sources announced in the welcome frame."""
        lines = [entry["attribution"] for entry in self.sources.values() if entry.get("attribution")]
        return lines or [PELYR_ATTRIBUTION_FALLBACK]

    def as_dict(self) -> dict[str, Any]:
        """Public status plus subscription details."""
        data = super().as_dict()
        data["boxes"] = self.subscribed_boxes
        data["static_mmsi"] = len(self.static_mmsi)
        data["credits"] = self.attributions if self.state == STREAM_STATE_CONNECTED else []
        return data

    # -- welcome ----------------------------------------------------------
    @staticmethod
    def _limit(limits: dict[str, Any], key: str, default: float) -> float:
        value = limits.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        return float(value)

    def apply_welcome(self, welcome: dict[str, Any]) -> None:
        """Read limits and attribution sources from the welcome frame."""
        limits = welcome.get("limits")
        self.limits = dict(limits) if isinstance(limits, dict) else {}
        sources: dict[str, dict[str, str]] = {}
        raw_sources = welcome.get("sources")
        if isinstance(raw_sources, list):
            for item in raw_sources:
                if isinstance(item, dict) and item.get("id") is not None:
                    sources[str(item["id"])] = {
                        "license": str(item.get("license") or ""),
                        "source": str(item.get("source") or ""),
                        "attribution": str(item.get("attribution") or ""),
                    }
        self.sources = sources
        mmsi_account = self._limit(self.limits, "mmsi_per_account", PELYR_DEFAULT_MAX_MMSI)
        mmsi_sub = self._limit(self.limits, "mmsi_per_subscription", 0)
        cap = int(mmsi_account) if mmsi_account > 0 else 500
        if mmsi_sub > 0:
            cap = min(cap, int(mmsi_sub))
        if self._mmsi_reduced is not None:
            cap = min(cap, self._mmsi_reduced)
        self._mmsi_cap = max(0, cap)

    def box_limits(self) -> tuple[int, float]:
        """(max boxes, max area km2) from the welcome limits (0 = unlimited)."""
        limits = self.limits
        counts = [
            int(self._limit(limits, key, 0))
            for key in ("bbox_per_account", "bbox_per_subscription", "bbox_per_connection")
        ]
        counts = [count for count in counts if count > 0]
        if not limits:
            counts = [PELYR_DEFAULT_MAX_BOXES]
        max_boxes = min(counts) if counts else 0
        area = self._limit(
            limits, "bbox_area_km2_per_account", 0 if limits else PELYR_DEFAULT_MAX_AREA_KM2
        )
        if area > 0:
            area *= self._area_factor
        return max_boxes, area

    # -- frames -----------------------------------------------------------
    def handle_frame(self, frame: dict[str, Any]) -> str | None:
        """Handle one server frame. Returns 'reconnect' to restart the session."""
        frame_type = frame.get("type")
        if frame_type == "position":
            license_id = frame.get("license")
            license_key = str(license_id) if license_id is not None else "0"
            entry = self.sources.get(license_key)
            if entry is None and license_key != "0":
                if not self._license_reconnected:
                    # The source list changed: a new welcome frame has it
                    self._license_reconnected = True
                    LOGGER.info("Pelyr: data with an unknown licence id, reconnecting for the new source list")
                    return "reconnect"
                LOGGER.debug("Pelyr: licence id %s still unknown after a reconnect", license_key[:20])
            converted = convert_pelyr_data(frame.get("data"))
            if converted is None:
                return None
            self._set_connected()
            data = frame.get("data") or {}
            seen = parse_timestamp(data.get("rx_ts"))
            attribution = (entry or {}).get("attribution") or (
                PELYR_ATTRIBUTION_FALLBACK if entry is None and license_key != "0" else None
            )
            self._record(converted, seen, attribution, ais_class_for_type(converted.get("type")))
            return None
        if frame_type == "subscribed":
            self._set_connected()
            notes = frame.get("notes")
            if isinstance(notes, list):
                for note in notes:
                    text = str(note)[:200]
                    if text not in self._notes_logged:
                        self._notes_logged.add(text)
                        LOGGER.info("Pelyr subscription '%s': %s", frame.get("id"), text)
            if frame.get("id") == PELYR_POSITION_SUB_ID:
                self._too_large_count = 0
            return None
        if frame_type == "heartbeat":
            if frame.get("feed") == "stalled":
                self.detail = "Pelyr reports a stalled feed"
            elif self.state == STREAM_STATE_CONNECTED:
                self.detail = None
            return None
        if frame_type == "error":
            code = str(frame.get("code") or "")
            message = str(frame.get("message") or "")[:200]
            if code == "mmsi_limit_reached":
                # Nothing of the refused subscribe was applied
                self._mmsi_reduced = max(0, len(self.static_mmsi) // 2)
                self._mmsi_cap = self._mmsi_reduced
                self.static_mmsi = []
                LOGGER.info("Pelyr: MMSI limit reached, static data list reduced to %d", self._mmsi_cap)
            elif code in ("bbox_limit_reached", "subscription_too_large"):
                self._area_factor *= 0.5
                self._too_large_count += 1
                LOGGER.warning("Pelyr: %s (%s), reducing the area", code, message)
                return "too_large" if self._too_large_count >= 4 else "reconnect"
            else:
                LOGGER.warning("Pelyr error %s: %s", code, message)
            return None
        if frame_type == "notice":
            LOGGER.debug("Pelyr notice %s: %s", frame.get("code"), str(frame.get("message") or "")[:200])
            return None
        return None

    async def _async_receive_json(
        self, ws: aiohttp.ClientWebSocketResponse, timeout: float
    ) -> dict[str, Any] | None:
        """Receive one JSON frame (None on close, timeout or invalid data)."""
        try:
            msg = await ws.receive(timeout=timeout)
        except TimeoutError:
            return None
        if msg.type != aiohttp.WSMsgType.TEXT:
            return None
        try:
            obj = json.loads(msg.data)
        except ValueError:
            return None
        return obj if isinstance(obj, dict) else None

    async def async_update_static(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Update the list of vessels whose static data (type 5 / 24) is requested."""
        wanted = self._static_candidates(self._mmsi_cap) if self._mmsi_cap > 0 else []
        if wanted == self.static_mmsi:
            return
        if wanted:
            await ws.send_str(json.dumps(pelyr_static_subscription(wanted)))
        elif self.static_mmsi:
            await ws.send_str(json.dumps({"type": "unsubscribe", "id": PELYR_STATIC_SUB_ID}))
        LOGGER.debug("Pelyr: static data requested for %d vessels", len(wanted))
        self.static_mmsi = wanted

    async def _async_session(self, ws: aiohttp.ClientWebSocketResponse) -> SessionResult:
        """Welcome, subscribe within 5 s, then process frames."""
        started = time.monotonic()
        self.static_mmsi = []
        welcome = await self._async_receive_json(ws, PELYR_WELCOME_TIMEOUT_SECONDS)
        if welcome is None or welcome.get("type") != "welcome":
            return SessionResult("no welcome frame from Pelyr")
        self.apply_welcome(welcome)
        max_boxes, max_area = self.box_limits()
        boxes = self._boxes(max_boxes, max_area)
        if not boxes:
            return SessionResult("no area to subscribe", failure=FAILURE_SUBSCRIPTION)
        await ws.send_str(json.dumps(pelyr_position_subscription(boxes)))
        self.subscribed_boxes = len(boxes)
        LOGGER.debug("Pelyr: subscribed to %d boxes", len(boxes))

        received = False
        # Ask for static data once the first positions came in
        next_static = time.monotonic() + PELYR_STATIC_FIRST_DELAY_SECONDS
        while True:
            timeout = max(0.5, next_static - time.monotonic())
            try:
                msg = await ws.receive(timeout=timeout)
            except TimeoutError:
                await self.async_update_static(ws)
                next_static = time.monotonic() + PELYR_STATIC_UPDATE_SECONDS
                continue
            if msg.type in _WS_CLOSED_TYPES:
                break
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            try:
                frame = json.loads(msg.data)
            except ValueError:
                continue
            if not isinstance(frame, dict):
                continue
            action = self.handle_frame(frame)
            received = received or self.state == STREAM_STATE_CONNECTED
            if action in ("reconnect", "too_large"):
                await ws.close()
                stable = time.monotonic() - started >= STREAM_STABLE_SECONDS
                if action == "too_large":
                    return SessionResult(
                        "subscription refused as too large", received, stable, FAILURE_SUBSCRIPTION
                    )
                return SessionResult("reconnecting with new settings", received, stable, delay=2.0)
            if time.monotonic() >= next_static:
                await self.async_update_static(ws)
                next_static = time.monotonic() + PELYR_STATIC_UPDATE_SECONDS

        stable = time.monotonic() - started >= STREAM_STABLE_SECONDS
        result = pelyr_close_result(ws.close_code, received, stable)
        if ws.close_code == PELYR_CLOSE_SUBSCRIPTION_TOO_LARGE:
            self._too_large_count += 1
            self._area_factor *= 0.5
            if self._too_large_count >= 4:
                result.failure = FAILURE_SUBSCRIPTION
        return result
