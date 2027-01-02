"""Tests for the websocket stream sources (Pelyr, Open Waters AIS, aisstream.io).

The Pelyr frames follow the protocol reference (dashboard.pelyr.com/en/docs/
stream/protocol/): welcome with limits and sources[], subscribe with bbox
west/south/east/north, position frames with license id and data.rx_ts.
No test opens a real connection.
"""

from __future__ import annotations

from collections import deque
import json
from typing import Any
from unittest.mock import MagicMock, patch

import aiohttp
import pytest

from custom_components.ais_tanker.const import (
    AISSTREAM_END_TIMESTAMP,
    OPENWATERS_URL,
    PELYR_STATIC_HOLD_SECONDS,
    PELYR_STATIC_RETRY_SECONDS,
    PELYR_URL,
    STREAM_STATE_CONNECTED,
    STREAM_STATE_CONNECTING,
    STREAM_STATE_DISABLED,
    STREAM_STATE_ENDED,
    STREAM_STATE_ERROR,
)
from custom_components.ais_tanker.coordinator import (
    convert_aisstream_message,
    normalize_local_message,
)
from custom_components.ais_tanker.streams import (
    FAILURE_AUTH,
    FAILURE_GAVE_UP,
    FAILURE_SUBSCRIPTION,
    AisstreamProtocolSource,
    Box,
    PelyrSource,
    SessionResult,
    box_area_km2,
    box_area_sqdeg,
    convert_pelyr_data,
    fit_boxes,
    is_permanent_stream_error,
    parse_timestamp,
    pelyr_close_result,
    pelyr_position_subscription,
    pelyr_static_subscription,
    select_static_candidates,
    shrink_box,
)
from homeassistant.core import HomeAssistant

# A neutral test location (Singapore Strait), not anybody's home
HOME = (1.25, 103.85)

PELYR_KEY = "pk_test_0000000000000000"
WATERS_TOKEN = "ak1.test-token"

WELCOME: dict[str, Any] = {
    "type": "welcome",
    "protocol": "pelyr.v1",
    "server_time": "2026-12-22T07:00:00.000Z",
    "subscribe_deadline_ms": 5000,
    "key": {"prefix": "pk_test", "scope": ["stream"]},
    "limits": {
        "subscriptions": 4,
        "bbox_per_subscription": 50,
        "bbox_per_connection": 80,
        "mmsi_per_subscription": 500,
        "mmsi_per_account": 50,
        "bbox_per_account": 10,
        "bbox_area_km2_per_account": 3500000,
        "output_bytes_per_second": 0,
        "quota_bytes_per_month": 0,
        "quota_bytes_used": 0,
        "quota_resets_at": "2027-01-01T00:00:00Z",
    },
    "sources": [
        {
            "id": "1",
            "license": "LicenseRef-Pelyr-2.0",
            "source": "Pelyr",
            "attribution": "AIS data from Pelyr (pelyr.com), Pelyr Data Licence 2.0",
        },
        {
            "id": "100",
            "license": "CC-BY-4.0",
            "source": "",
            "attribution": "Traffic data from Fintraffic / digitraffic.fi, licence CC BY 4.0",
        },
    ],
}


def pelyr_position(mmsi: int, license_id: str = "1", **data: Any) -> dict[str, Any]:
    """Pelyr position frame (fields: full)."""
    payload: dict[str, Any] = {
        "schema": 1,
        "ingest_ts": "2026-12-22T07:00:01.500Z",
        "rx_ts": "2026-12-22T07:00:01Z",
        "mmsi": mmsi,
        "msg_type": 1,
        "lat": 1.21,
        "lon": 103.9,
        "h3_r10": "8a65a0000000000",
        "sog": 11.2,
        "cog": 245.0,
        "heading": 246,
        "nav_status": 0,
        "rot": 0,
        "pos_accuracy": 1,
        "shipname": None,
        "shiptype": None,
        "imo": None,
        "callsign": None,
        "destination": None,
        "draught": None,
        "eta": None,
        "dim_a": None,
        "dim_b": None,
        "dim_c": None,
        "dim_d": None,
        "length": None,
        "beam": None,
        "dedupe_key": "x",
    }
    payload.update(data)
    return {"type": "position", "id": "positions", "license": license_id, "data": payload}


def text(frame: dict[str, Any]) -> aiohttp.WSMessage:
    """WebSocket text message with a JSON frame."""
    return aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, json.dumps(frame), None)


CLOSED = aiohttp.WSMessage(aiohttp.WSMsgType.CLOSED, None, None)


class FakeWebSocket:
    """Minimal stand-in for aiohttp's ClientWebSocketResponse."""

    def __init__(self, messages: list[aiohttp.WSMessage], close_code: int | None = 1000) -> None:
        self._messages = deque(messages)
        self.sent: list[dict[str, Any]] = []
        self.close_code = close_code
        self.closed = False

    async def send_str(self, data: str) -> None:
        self.sent.append(json.loads(data))

    async def receive(self, timeout: float | None = None) -> aiohttp.WSMessage:
        if self._messages:
            return self._messages.popleft()
        return CLOSED

    async def close(self) -> None:
        self.closed = True

    def __aiter__(self) -> FakeWebSocket:
        return self

    async def __anext__(self) -> aiohttp.WSMessage:
        if not self._messages:
            raise StopAsyncIteration
        return self._messages.popleft()


class FakeConnect:
    """Async context manager returned by the fake ws_connect."""

    def __init__(self, ws: FakeWebSocket) -> None:
        self.ws = ws

    async def __aenter__(self) -> FakeWebSocket:
        return self.ws

    async def __aexit__(self, *args: Any) -> None:
        return None


def fake_session(ws: FakeWebSocket) -> MagicMock:
    """Client session whose ws_connect returns the fake socket."""
    session = MagicMock()
    session.ws_connect = MagicMock(return_value=FakeConnect(ws))
    return session


class Recorder:
    """Collects the records handed to the coordinator."""

    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, Any], float | None, str | None, str | None]] = []

    def __call__(
        self,
        source: str,
        message: dict[str, Any],
        seen: float | None,
        attribution: str | None,
        ais_class: str | None,
    ) -> None:
        self.records.append((source, message, seen, attribution, ais_class))


def make_pelyr(
    hass: HomeAssistant,
    session: MagicMock | None = None,
    candidates: list[int] | None = None,
) -> tuple[PelyrSource, Recorder]:
    """Pelyr client with fixed boxes and static candidates."""
    recorder = Recorder()
    source = PelyrSource(
        hass,
        session or MagicMock(),
        PELYR_KEY,
        recorder,
        boxes=lambda max_boxes, max_area: [Box(0.5, 2.0, 103.0, 104.5)],
        static_candidates=lambda limit: list(candidates or [])[:limit],
    )
    return source, recorder


# ---------------------------------------------------------------------------
# Boxes
# ---------------------------------------------------------------------------
def test_box_area_km2_on_the_equator() -> None:
    """A 1 x 1 degree box at the equator is about 12,364 km2."""
    assert box_area_km2(Box(0.0, 1.0, 100.0, 101.0)) == pytest.approx(12364, rel=0.002)
    assert box_area_sqdeg(Box(0.0, 2.0, 100.0, 103.0)) == 6.0


def test_fit_boxes_keeps_zones_within_the_limits() -> None:
    """Three zones of about 1 million km2 together fit the Pelyr free plan unchanged."""
    zones = [
        Box(24.5, 27.5, 54.5, 58.5),  # Hormuz
        Box(1.0, 9.5, 97.0, 104.5),  # Andaman / Malacca
        Box(27.5, 31.5, 32.0, 34.0),  # Suez
    ]
    result = fit_boxes(zones, *HOME, max_boxes=10, max_area=3_395_000, area_fn=box_area_km2)
    assert result[0] == zones[1]  # nearest to home first
    assert set(result) == set(zones)
    assert sum(box_area_km2(box) for box in result) < 3_395_000


def test_fit_boxes_shrinks_around_home_and_respects_the_count() -> None:
    """The first box that does not fit is shrunk around the point nearest home."""
    big = Box(-10.0, 20.0, 90.0, 120.0)  # 30 x 30 degrees around the test location
    result = fit_boxes([big], *HOME, max_boxes=0, max_area=392.0, area_fn=box_area_sqdeg)
    assert len(result) == 1
    box = result[0]
    assert box_area_sqdeg(box) <= 392.0
    assert box.south <= HOME[0] <= box.north
    assert box.west <= HOME[1] <= box.east

    many = [Box(lat, lat + 1, 100.0, 101.0) for lat in range(12)]
    assert len(fit_boxes(many, *HOME, max_boxes=10, max_area=0, area_fn=box_area_km2)) == 10
    assert fit_boxes([], *HOME, max_boxes=10, max_area=100, area_fn=box_area_km2) == []


def test_shrink_box_stays_inside_the_original() -> None:
    """A shrunk box never leaves the original box, even when home is outside."""
    box = Box(10.0, 20.0, 50.0, 60.0)
    small = shrink_box(box, 0.5, 0.0, 0.0)
    assert (small.south, small.west) == (10.0, 50.0)
    assert small.north == pytest.approx(15.0)
    assert small.east == pytest.approx(55.0)


# ---------------------------------------------------------------------------
# Message helpers
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-22T07:00:01Z", 1797922801.0),
        ("2026-12-22T07:00:01.500Z", 1797922801.5),
        ("2026-12-22 07:00:01.123456789 +0000 UTC", 1797922801.123456),
        (1797922801, 1797922801.0),
        (1797922801000, 1797922801.0),
        ("not a date", None),
        ("2026-12-22T07:00:01", None),
        (None, None),
        (True, None),
    ],
)
def test_parse_timestamp(value: Any, expected: float | None) -> None:
    """ISO strings (Pelyr), aisstream.io time_utc and epoch values are understood."""
    result = parse_timestamp(value)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected, abs=1e-3)


def test_convert_pelyr_position_frame() -> None:
    """A full Pelyr position frame becomes an AIS-catcher style message."""
    frame = pelyr_position(
        563000123,
        shipname="ANDAMAN TEST",
        shiptype=80,
        draught=9.4,
        eta="12-24T06:30",
        dim_a=150,
        dim_b=30,
        dim_c=16,
        dim_d=16,
        imo=9900099,
    )
    converted = convert_pelyr_data(frame["data"])
    assert converted is not None
    assert "rot" not in converted
    mmsi, fields = normalize_local_message(converted)
    assert mmsi == 563000123
    assert fields["lat"] == 1.21
    assert fields["speed"] == 11.2
    assert fields["course"] == 245.0
    assert fields["heading"] == 246
    assert fields["status"] == 0
    assert fields["shiptype"] == 80
    assert fields["shipname"] == "ANDAMAN TEST"
    assert fields["eta"] == "12-24 06:30"
    assert fields["to_bow"] + fields["to_stern"] == 180


def test_convert_pelyr_static_and_missing_values() -> None:
    """Null values are dropped; length / beam fill in for missing dimensions."""
    data = pelyr_position(
        563000124, msg_type=5, lat=None, lon=None, sog=None, cog=None, heading=511,
        shiptype=84, length=228, beam=32,
    )["data"]
    mmsi, fields = normalize_local_message(convert_pelyr_data(data))
    assert mmsi == 563000124
    assert "lat" not in fields
    assert "heading" not in fields
    assert fields["shiptype"] == 84
    assert fields["to_bow"] == 228
    assert fields["to_port"] == 32
    assert convert_pelyr_data(None) is None
    assert convert_pelyr_data({"lat": 1.0}) is None


def test_pelyr_subscriptions() -> None:
    """Subscribe frames use west/south/east/north and never contain the key."""
    position = pelyr_position_subscription([Box(1.0, 9.5, 97.0, 104.5)])
    assert position == {
        "type": "subscribe",
        "id": "positions",
        "bbox": [{"west": 97.0, "south": 1.0, "east": 104.5, "north": 9.5}],
        "msg_types": [1, 2, 3, 18, 19],
        "fields": "full",
    }
    static = pelyr_static_subscription([563000123, 563000124])
    assert static["mmsi"] == [563000123, 563000124]
    assert static["msg_types"] == [5, 24]
    assert static["include_positionless"] is True
    assert "bbox" not in static
    assert PELYR_KEY not in json.dumps([position, static])


def test_select_static_candidates_rotates() -> None:
    """Class A ships come first; each MMSI is held, then rotated out, then retried later."""
    now = 1_000_000.0
    records = {
        563000001: {"lat": 1.0, "lon": 103.0, "ais_class": "B", "speed": 6.0, "last_seen": now},
        563000002: {"lat": 1.0, "lon": 103.0, "ais_class": "A", "speed": 0.1, "last_seen": now},
        563000003: {"lat": 1.0, "lon": 103.0, "ais_class": "A", "speed": 12.0, "last_seen": now - 5},
        563000004: {"lat": 1.0, "lon": 103.0, "ais_class": "A", "speed": 12.0, "last_seen": now},
        563000005: {"ais_class": "A", "last_seen": now},  # no position
        2570000: {"lat": 1.0, "lon": 103.0, "ais_class": "A", "last_seen": now},  # not a ship
        563000006: {"lat": 1.0, "lon": 103.0, "ais_class": "A", "last_seen": now},  # known
    }
    asked: dict[int, float] = {}

    def known(mmsi: int) -> bool:
        return mmsi == 563000006

    first = select_static_candidates(records, asked, known, now, 2)
    assert first == [563000003, 563000004]
    # Still within the hold time: the same list
    assert select_static_candidates(records, asked, known, now + 60, 2) == first
    # Hold time over: the next ships get their turn
    later = now + PELYR_STATIC_HOLD_SECONDS + 1
    assert select_static_candidates(records, asked, known, later, 2) == [563000001, 563000002]
    # A ship that never answered is asked again after the retry time
    retry = now + PELYR_STATIC_RETRY_SECONDS + 1
    assert 563000003 in select_static_candidates(records, asked, known, retry, 4)
    assert select_static_candidates(records, asked, known, retry, 0) == []


def test_permanent_stream_errors() -> None:
    """Rejected keys and refused areas stop the source, other errors do not."""
    assert is_permanent_stream_error("Api Key Is Not Valid") == FAILURE_AUTH
    assert is_permanent_stream_error("Bounding Box Not Allowed For This Key") == FAILURE_SUBSCRIPTION
    assert is_permanent_stream_error("Too Many MMSI Filters For This Key") == FAILURE_SUBSCRIPTION
    assert is_permanent_stream_error("concurrent connections per user exceeded") is None


def test_pelyr_close_codes() -> None:
    """Close codes from the protocol reference are mapped to the right reaction."""
    assert pelyr_close_result(4011, True, True).failure == FAILURE_AUTH
    restart = pelyr_close_result(4012, True, False)
    assert restart.failure is None
    assert 5.0 <= restart.delay <= 30.0
    assert pelyr_close_result(4005, False, False).delay == 120.0
    assert pelyr_close_result(4008, True, True).delay == 60.0
    plain = pelyr_close_result(1006, False, False)
    assert plain.failure is None
    assert plain.delay is None


# ---------------------------------------------------------------------------
# Pelyr client
# ---------------------------------------------------------------------------
async def test_pelyr_welcome_limits(hass: HomeAssistant) -> None:
    """Limits and attribution sources are taken from the welcome frame."""
    source, _ = make_pelyr(hass)
    assert source.box_limits() == (10, 3_500_000.0)  # free plan defaults before the welcome
    source.apply_welcome(WELCOME)
    assert source.box_limits() == (10, 3_500_000.0)
    assert source._mmsi_cap == 50
    assert source.attributions == [
        "AIS data from Pelyr (pelyr.com), Pelyr Data Licence 2.0",
        "Traffic data from Fintraffic / digitraffic.fi, licence CC BY 4.0",
    ]
    unlimited = {**WELCOME, "limits": {**WELCOME["limits"], "bbox_per_account": 0, "bbox_area_km2_per_account": 0}}
    source.apply_welcome(unlimited)
    assert source.box_limits() == (50, 0)


async def test_pelyr_position_frames(hass: HomeAssistant) -> None:
    """Position frames are passed on with attribution, receive time and AIS class."""
    source, recorder = make_pelyr(hass)
    source.apply_welcome(WELCOME)
    assert source.handle_frame(pelyr_position(563000123)) is None
    assert source.state == STREAM_STATE_CONNECTED
    assert source.messages_total == 1
    name, message, seen, attribution, ais_class = recorder.records[0]
    assert name == "pelyr"
    assert message["mmsi"] == 563000123
    assert seen == pytest.approx(1797922801.0)
    assert attribution == "AIS data from Pelyr (pelyr.com), Pelyr Data Licence 2.0"
    assert ais_class == "A"

    # Licence id of a third party feed
    source.handle_frame(pelyr_position(230000001, license_id="100", msg_type=18))
    assert recorder.records[-1][3].startswith("Traffic data from Fintraffic")
    assert recorder.records[-1][4] == "B"
    # Licence 0 needs no credit
    source.handle_frame(pelyr_position(230000002, license_id="0"))
    assert recorder.records[-1][3] is None
    # An unknown licence id means the source list changed: reconnect once
    assert source.handle_frame(pelyr_position(230000003, license_id="777")) == "reconnect"
    assert len(recorder.records) == 3
    # Still unknown after the reconnect: no reconnect loop, the data is used
    assert source.handle_frame(pelyr_position(230000003, license_id="777")) is None
    assert len(recorder.records) == 4


async def test_pelyr_error_and_heartbeat_frames(hass: HomeAssistant) -> None:
    """MMSI limit shrinks the static list, a stalled feed is shown, too large areas shrink."""
    source, _ = make_pelyr(hass)
    source.apply_welcome(WELCOME)
    source.static_mmsi = list(range(563000000, 563000040))
    assert source.handle_frame(
        {"type": "error", "code": "mmsi_limit_reached", "message": "limit", "fatal": False}
    ) is None
    assert source._mmsi_cap == 20
    assert source.static_mmsi == []
    source.apply_welcome(WELCOME)
    assert source._mmsi_cap == 20  # stays reduced after a reconnect

    source.handle_frame({"type": "subscribed", "id": "positions", "effective": {"bbox": []}})
    source.handle_frame({"type": "heartbeat", "feed": "stalled"})
    assert source.detail == "Pelyr reports a stalled feed"
    source.handle_frame({"type": "heartbeat", "feed": "ok"})
    assert source.detail is None

    assert source.handle_frame({"type": "error", "code": "bbox_limit_reached", "fatal": False}) == "reconnect"
    assert source.box_limits()[1] == pytest.approx(1_750_000.0)


async def test_pelyr_session(hass: HomeAssistant) -> None:
    """Welcome, subscribe with the boxes, positions, static list, then close 4012."""
    ws = FakeWebSocket(
        [
            text(WELCOME),
            text({"type": "subscribed", "id": "positions", "effective": {}}),
            text(pelyr_position(563000123)),
        ],
        close_code=4012,
    )
    session = fake_session(ws)
    source, recorder = make_pelyr(hass, session, candidates=[563000123, 563000124])
    with patch("custom_components.ais_tanker.streams.PELYR_STATIC_FIRST_DELAY_SECONDS", 0.0):
        result = await source._async_connect_once()

    call = session.ws_connect.call_args
    assert call.args[0] == PELYR_URL
    assert PELYR_KEY not in call.args[0]
    assert call.kwargs["headers"] == {"Authorization": f"Bearer {PELYR_KEY}"}
    assert ws.sent[0]["type"] == "subscribe"
    assert ws.sent[0]["bbox"] == [{"west": 103.0, "south": 0.5, "east": 104.5, "north": 2.0}]
    assert any(frame.get("id") == "static" and frame["mmsi"] == [563000123, 563000124] for frame in ws.sent)
    assert len(recorder.records) == 1
    assert result.received is True
    assert 5.0 <= result.delay <= 30.0
    assert result.failure is None


async def test_pelyr_session_without_welcome(hass: HomeAssistant) -> None:
    """No welcome frame: no subscription is sent and the session ends."""
    ws = FakeWebSocket([text({"type": "heartbeat"})])
    source, _ = make_pelyr(hass, fake_session(ws))
    result = await source._async_connect_once()
    assert ws.sent == []
    assert result.reason == "no welcome frame from Pelyr"


async def test_pelyr_rejected_key(hass: HomeAssistant) -> None:
    """HTTP 401 on the handshake and close code 4011 stop the source for good."""
    session = MagicMock()
    session.ws_connect = MagicMock(
        side_effect=aiohttp.WSServerHandshakeError(MagicMock(), (), status=401, message="unauthorized")
    )
    source, _ = make_pelyr(hass, session)
    result = await source._async_connect_once()
    assert result.failure == FAILURE_AUTH

    ws = FakeWebSocket([text(WELCOME)], close_code=4011)
    source, _ = make_pelyr(hass, fake_session(ws))
    result = await source._async_connect_once()
    assert result.failure == FAILURE_AUTH


# ---------------------------------------------------------------------------
# aisstream.io protocol (Open Waters, aisstream.io)
# ---------------------------------------------------------------------------
def make_waters(
    hass: HomeAssistant, session: MagicMock | None = None, **kwargs: Any
) -> tuple[AisstreamProtocolSource, Recorder]:
    """Open Waters client with one box."""
    recorder = Recorder()
    source = AisstreamProtocolSource(
        hass,
        session or MagicMock(),
        WATERS_TOKEN,
        recorder,
        source="open_waters",
        name="Open Waters",
        url=OPENWATERS_URL,
        boxes=lambda: [Box(0.5, 2.0, 103.0, 104.5)],
        convert=convert_aisstream_message,
        attribution="Open Waters AIS",
        **kwargs,
    )
    return source, recorder


AISSTREAM_POSITION: dict[str, Any] = {
    "MessageType": "PositionReport",
    "MetaData": {
        "MMSI": 563000777,
        "ShipName": "WATERS TEST",
        "latitude": 1.22,
        "longitude": 103.95,
        "time_utc": "2026-12-22 07:00:05.000000000 +0000 UTC",
    },
    "Message": {
        "PositionReport": {
            "UserID": 563000777,
            "Latitude": 1.22,
            "Longitude": 103.95,
            "Sog": 9.8,
            "Cog": 120.0,
            "TrueHeading": 119,
            "NavigationalStatus": 0,
            "Valid": True,
        }
    },
}


async def test_open_waters_session(hass: HomeAssistant) -> None:
    """The aisstream.io compatible client subscribes with the token and passes records on."""
    ws = FakeWebSocket(
        [
            text({"MessageType": "SubscriptionConfirmation", "CompressionEnabled": True}),
            text(AISSTREAM_POSITION),
        ]
    )
    session = fake_session(ws)
    source, recorder = make_waters(hass, session)
    result = await source._async_connect_once()

    assert session.ws_connect.call_args.args[0] == OPENWATERS_URL
    assert WATERS_TOKEN not in session.ws_connect.call_args.args[0]
    subscribe = ws.sent[0]
    assert subscribe["APIKey"] == WATERS_TOKEN
    assert subscribe["BoundingBoxes"] == [[[0.5, 103.0], [2.0, 104.5]]]
    assert source.state == STREAM_STATE_CONNECTED
    assert recorder.records[0][0] == "open_waters"
    assert recorder.records[0][2] == pytest.approx(1797922805.0)
    assert recorder.records[0][3] == "Open Waters AIS"
    assert result.received is True
    assert result.failure is None


async def test_open_waters_invalid_token(hass: HomeAssistant) -> None:
    """An error frame for an invalid token is a permanent failure."""
    ws = FakeWebSocket([text({"error": "Api Key Is Not Valid"})])
    source, recorder = make_waters(hass, fake_session(ws))
    result = await source._async_connect_once()
    assert result.failure == FAILURE_AUTH
    assert recorder.records == []


async def test_aisstream_ended_never_connects(hass: HomeAssistant) -> None:
    """From 1 January 2027 aisstream.io is not contacted any more."""
    entry = MagicMock()
    with patch("custom_components.ais_tanker.streams.time.time", return_value=AISSTREAM_END_TIMESTAMP + 1):
        source, _ = make_waters(hass, end_timestamp=AISSTREAM_END_TIMESTAMP)
    assert source.state == STREAM_STATE_ENDED
    source.start(entry)
    entry.async_create_background_task.assert_not_called()
    assert source.check_end() is False  # already ended


async def test_aisstream_ends_while_running(hass: HomeAssistant) -> None:
    """check_end() stops a running source when the end date passes."""
    with patch("custom_components.ais_tanker.streams.time.time", return_value=AISSTREAM_END_TIMESTAMP - 60):
        source, _ = make_waters(hass, end_timestamp=AISSTREAM_END_TIMESTAMP)
    assert source.state == STREAM_STATE_CONNECTING
    states: list[str] = []
    source._on_state = states.append
    source.clock = lambda: AISSTREAM_END_TIMESTAMP - 10
    assert source.check_end() is False
    source.clock = lambda: AISSTREAM_END_TIMESTAMP + 10
    assert source.check_end() is True
    assert source.state == STREAM_STATE_ENDED
    assert "31 December 2026" in source.detail
    assert states == ["open_waters"]


async def test_stream_gives_up_after_failed_connects(hass: HomeAssistant) -> None:
    """No reconnect loop forever: after N failed connects the source stops."""
    source, _ = make_waters(hass, max_failed_connects=3)
    attempts = 0

    async def failing() -> SessionResult:
        nonlocal attempts
        attempts += 1
        return SessionResult("ClientConnectorError")

    with (
        patch.object(source, "_async_connect_once", side_effect=failing),
        patch("custom_components.ais_tanker.streams.asyncio.sleep") as sleep,
    ):
        await source._async_loop()
    assert attempts == 3
    assert sleep.call_count == 2
    assert source.state == STREAM_STATE_ERROR
    assert source.failure == FAILURE_GAVE_UP


async def test_stream_stops_on_permanent_failure(hass: HomeAssistant) -> None:
    """A rejected key ends the loop immediately, without sleeping."""
    source, _ = make_waters(hass)
    states: list[str] = []
    source._on_state = states.append

    async def rejected() -> SessionResult:
        return SessionResult("key rejected (HTTP 401)", failure=FAILURE_AUTH)

    with (
        patch.object(source, "_async_connect_once", side_effect=rejected),
        patch("custom_components.ais_tanker.streams.asyncio.sleep") as sleep,
    ):
        await source._async_loop()
    sleep.assert_not_called()
    assert source.state == STREAM_STATE_ERROR
    assert source.failure == FAILURE_AUTH
    assert states == ["open_waters"]
    assert "key rejected" in source.as_dict()["detail"]


async def test_source_without_key_is_disabled(hass: HomeAssistant) -> None:
    """Without a key nothing is started."""
    recorder = Recorder()
    source = PelyrSource(
        hass, MagicMock(), "", recorder, boxes=lambda a, b: [], static_candidates=lambda n: []
    )
    entry = MagicMock()
    source.start(entry)
    entry.async_create_background_task.assert_not_called()
    assert source.state == STREAM_STATE_DISABLED
    assert source.as_dict()["state"] == STREAM_STATE_DISABLED
