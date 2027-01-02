"""Tests for the statistics of the local receiver."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
import json
from unittest.mock import MagicMock, patch

import pytest

from custom_components.ais_tanker.const import (
    OVERVIEW_MIN_WRITE_SECONDS,
    RANGE_CONFIRM_SECONDS,
    RANGE_DAYS,
    RANGE_MAX_KM,
    RANGE_SECTORS,
    WS_TYPE_RANGE,
)
from custom_components.ais_tanker.coordinator import AisTankerCoordinator
from custom_components.ais_tanker.diagnostics import async_get_config_entry_diagnostics
from custom_components.ais_tanker.receiver import ReceiverStats, sector_of
from custom_components.ais_tanker.sensor import (
    RECEIVER_SENSORS,
    AisTankerOverviewSensor,
    AisTankerReceiverSensor,
    async_setup_entry,
)
from custom_components.ais_tanker.websocket import async_register_websocket_commands
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .common import position_message, static_message

DAY = date(2027, 1, 2)
T0 = 1_800_000_000.0
SHIP = 563000700
BASE_STATION = 5630001


def add(stats: ReceiverStats, km: float, bearing: float = 5, day: date = DAY, **extra) -> bool:
    """Add a confirmed position."""
    values = {"mmsi": SHIP, "name": "FAR STAR", "moved_km": 0.2, "elapsed": 60.0, **extra}
    return stats.add_position(
        day,
        T0,
        values["mmsi"],
        values["name"],
        km=km,
        bearing_deg=bearing,
        moved_km=values["moved_km"],
        elapsed=values["elapsed"],
    )


def mqtt_message(*objects: dict, retain: bool = False) -> MagicMock:
    """MQTT message with one JSON object per line."""
    return MagicMock(payload="\n".join(json.dumps(obj) for obj in objects), retain=retain)


@pytest.fixture
def no_store():
    """No storage timers are left behind."""
    with patch.object(AisTankerCoordinator, "_schedule_receiver_save"), patch.object(
        AisTankerCoordinator, "_schedule_push"
    ):
        yield


def test_sector_of() -> None:
    """Sectors are 10 degrees wide, clockwise from north."""
    assert [sector_of(b) for b in (0, 9.9, 10, 355, 360, -5)] == [0, 0, 1, 35, 0, 35]


def test_counts_per_day() -> None:
    """Messages and different ships are counted and reset at midnight."""
    stats = ReceiverStats()
    stats.add_message(DAY, SHIP)
    stats.add_message(DAY, SHIP)
    stats.add_message(DAY, None)
    assert (stats.messages_today, stats.vessels_today) == (3, 1)
    stats.roll(DAY + timedelta(days=1))
    assert (stats.messages_today, stats.vessels_today) == (0, 0)


def test_range_record_and_sectors() -> None:
    """Farthest ship, record and sector keep the maximum."""
    stats = ReceiverStats()
    assert add(stats, 20, 5)
    assert not add(stats, 15, 5)
    assert add(stats, 12, 185)
    assert stats.farthest_today.km == 20
    assert stats.record.name == "FAR STAR"
    sectors = stats.sectors()
    assert (sectors[0], sectors[18]) == (20, 12)
    assert sum(km is not None for km in sectors) == 2
    # next day: a shorter range is the farthest of the day, the record stays
    tomorrow = DAY + timedelta(days=1)
    add(stats, 8, 5, day=tomorrow)
    assert stats.farthest_today.km == 8
    assert stats.record.km == 20
    assert stats.sectors([tomorrow])[0] == 8
    assert stats.sectors()[0] == 20


def test_old_days_are_dropped() -> None:
    """The diagram covers the last 7 days."""
    stats = ReceiverStats()
    add(stats, 20)
    stats.roll(DAY + timedelta(days=RANGE_DAYS - 1))
    assert stats.sectors()[0] == 20
    stats.roll(DAY + timedelta(days=RANGE_DAYS))
    assert stats.sectors() == [None] * RANGE_SECTORS
    assert stats.record.km == 20


@pytest.mark.parametrize(
    "extra",
    [
        {"moved_km": None, "elapsed": None},  # first report
        {"moved_km": 50.0, "elapsed": 60.0},  # jump
        {"elapsed": RANGE_CONFIRM_SECONDS + 1.0},  # too long ago
        {"km": RANGE_MAX_KM + 1},
        {"km": float("nan")},
    ],
)
def test_unconfirmed_positions_do_not_count(extra: dict) -> None:
    """A single corrupt position does not set a record."""
    stats = ReceiverStats()
    km = extra.pop("km", 90.0)
    assert not add(stats, km, **extra)
    assert stats.record is None
    assert stats.sectors() == [None] * RANGE_SECTORS


def test_home_moved_resets_ranges() -> None:
    """Ranges belong to one place."""
    stats = ReceiverStats()
    stats.set_home(1.0, 100.0, None)
    add(stats, 20)
    stats.set_home(1.0, 100.001, 0.1)
    assert stats.record is not None
    stats.set_home(2.0, 100.0, 111.0)
    assert stats.record is None
    assert stats.farthest_today is None
    assert stats.sectors() == [None] * RANGE_SECTORS


def test_storage_round_trip() -> None:
    """A restart keeps everything, on the next day only record and sectors."""
    stats = ReceiverStats()
    stats.set_home(1.0, 100.0, None)
    stats.add_message(DAY, SHIP)
    add(stats, 20)
    raw = json.loads(json.dumps(stats.as_dict()))

    same_day = ReceiverStats()
    same_day.load(raw, DAY)
    assert same_day.as_dict() == stats.as_dict()

    next_day = ReceiverStats()
    next_day.load(raw, DAY + timedelta(days=1))
    assert next_day.messages_today == 0
    assert next_day.farthest_today is None
    assert next_day.record.km == 20
    assert next_day.sectors()[0] == 20


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {"day": DAY.isoformat(), "messages": "x", "vessels": 5, "farthest": {"km": "far"}},
        {"sectors": {"nonsense": [1], DAY.isoformat(): [1, 2]}, "record": [], "home": ["a", 1]},
    ],
)
def test_broken_storage(raw) -> None:
    """A damaged file never blocks the start."""
    stats = ReceiverStats()
    stats.load(raw, DAY)
    assert stats.messages_today == 0
    assert stats.record is None
    assert stats.sectors() == [None] * RANGE_SECTORS


async def test_mqtt_messages_are_counted(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator], no_store
) -> None:
    """Ships, base stations, repeated and retained messages."""
    hass.config.latitude = 1.0
    hass.config.longitude = 100.0
    coordinator = make_coordinator()
    stats = coordinator.receiver
    coordinator._handle_mqtt_message(
        mqtt_message(
            position_message(SHIP, 1.1, 100.0),
            {"mmsi": BASE_STATION, "type": 4, "lat": 1.5, "lon": 100.0},
            {"no": "ship"},
        )
    )
    assert (stats.messages_today, stats.vessels_today) == (2, 1)
    assert stats.record is None
    # the second report confirms the distance (0.1 degrees = 11 km north)
    coordinator._handle_mqtt_message(mqtt_message(position_message(SHIP, 1.1, 100.0)))
    assert stats.record.km == pytest.approx(11.12, abs=0.05)
    assert stats.record.name is None
    assert stats.sectors()[0] == stats.record.km
    # the name arrives later with the static message
    coordinator._handle_mqtt_message(mqtt_message(static_message(SHIP, shipname="FAR STAR")))
    assert stats.record.name == "FAR STAR"
    # a repeater does not extend the range, a retained message is not new
    coordinator._handle_mqtt_message(mqtt_message(position_message(SHIP, 1.11, 100.0, repeat=1)))
    coordinator._handle_mqtt_message(
        mqtt_message(position_message(SHIP, 1.11, 100.0), retain=True)
    )
    assert stats.messages_today == 5
    assert stats.record.km < 11.5


async def test_statistics_survive_a_reload(
    hass: HomeAssistant,
    hass_storage,
    make_coordinator: Callable[..., AisTankerCoordinator],
    no_store,
) -> None:
    """The statistics are written on unload and read on start."""
    coordinator = make_coordinator()
    coordinator._handle_mqtt_message(mqtt_message(position_message(SHIP, 1.1, 100.0)))
    await coordinator.async_flush_receiver()
    other = make_coordinator()
    await other._async_load_receiver()
    assert other.receiver.messages_today == 1


async def test_diagnostics_have_no_ranges(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Counters only: a range with a ship name would give the home away."""
    coordinator = make_coordinator()
    coordinator.receiver.add_message(DAY, SHIP)
    add(coordinator.receiver, 23.45, name="SECRET STAR")
    diagnostics = await async_get_config_entry_diagnostics(hass, coordinator.config_entry)
    assert diagnostics["receiver"] == {
        "enabled": True,
        "messages_today": 1,
        "vessels_today": 1,
        "range": "**REDACTED**",
    }
    text = json.dumps(diagnostics, default=str)
    assert "SECRET STAR" not in text
    assert "23.45" not in text


async def test_sensors(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Values and attributes of the four sensors."""
    coordinator = make_coordinator()
    coordinator.receiver.add_message(DAY, SHIP)
    add(coordinator.receiver, 23.45)
    sensors = {
        d.key: AisTankerReceiverSensor(coordinator, coordinator.config_entry, d)
        for d in RECEIVER_SENSORS
    }
    assert sensors["receiver_messages_today"].native_value == 1
    assert sensors["receiver_vessels_today"].native_value == 1
    assert sensors["receiver_farthest_today"].native_value == 23.45
    record = sensors["receiver_record_range"]
    assert record.native_value == 23.45
    assert record.extra_state_attributes["name"] == "FAR STAR"
    assert record.entity_id == "sensor.ais_tanker_receiver_record_range"


async def test_sensors_follow_the_mqtt_option(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Without the local receiver there are no receiver sensors, old ones are removed."""
    coordinator = make_coordinator(enable_mqtt=False)
    entry = coordinator.config_entry
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", "ais_tanker", f"{entry.entry_id}_receiver_record_range", config_entry=entry
    )
    added: list = []
    await async_setup_entry(hass, entry, added.extend)
    assert not any(isinstance(entity, AisTankerReceiverSensor) for entity in added)
    assert registry.async_get(old.entity_id) is None

    added.clear()
    coordinator = make_coordinator()
    await async_setup_entry(hass, coordinator.config_entry, added.extend)
    assert sum(isinstance(entity, AisTankerReceiverSensor) for entity in added) == 4


async def test_overview_is_written_at_most_every_30_seconds(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """The big ship list is not sent to the browsers with every push."""
    coordinator = make_coordinator()
    sensor = AisTankerOverviewSensor(coordinator, coordinator.config_entry)
    sensor.async_write_ha_state = MagicMock()
    with patch("custom_components.ais_tanker.sensor.time.monotonic") as clock:
        for clock.return_value in range(1000, 1000 + 2 * OVERVIEW_MIN_WRITE_SECONDS, 5):
            sensor._handle_coordinator_update()
        assert sensor.async_write_ha_state.call_count == 2
        # a change of the availability is written at once
        coordinator.last_update_success = False
        sensor._handle_coordinator_update()
        assert sensor.async_write_ha_state.call_count == 3


async def test_range_command(
    hass: HomeAssistant,
    hass_ws_client,
    make_coordinator: Callable[..., AisTankerCoordinator],
) -> None:
    """The card reads counters, sectors and the record."""
    assert await async_setup_component(hass, "websocket_api", {})
    async_register_websocket_commands(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": WS_TYPE_RANGE})
    assert (await client.receive_json())["error"]["code"] == "not_loaded"

    coordinator = make_coordinator()
    coordinator.config_entry.mock_state(hass, ConfigEntryState.LOADED)
    today = date.today()
    with patch(
        "custom_components.ais_tanker.websocket.dt_util.now", return_value=MagicMock(date=lambda: today)
    ):
        coordinator.receiver.add_message(today, SHIP)
        add(coordinator.receiver, 20, 95, day=today, name=None)
        await client.send_json_auto_id({"type": WS_TYPE_RANGE})
        result = (await client.receive_json())["result"]
    assert result["enabled"] is True
    assert (result["days"], result["sector_deg"], len(result["sectors"])) == (7, 10, 36)
    assert result["sectors"][9] == result["sectors_today"][9] == 20
    assert result["record"]["name"] == f"MMSI {SHIP}"
    assert result["messages_today"] == 1
