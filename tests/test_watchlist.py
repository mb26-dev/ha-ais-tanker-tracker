"""Tests for the watchlist (option, tracker, event and overview attribute)."""

from __future__ import annotations

from collections.abc import Callable
import time
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.ais_tanker.const import (
    EVENT_WATCHLIST_SEEN,
    MAX_WATCHLIST,
    SOURCE_AISHUB,
    SOURCE_LOCAL,
    SOURCE_PELYR,
)
from custom_components.ais_tanker.coordinator import AisTankerCoordinator
from custom_components.ais_tanker.watchlist import WatchlistTracker, parse_watchlist
from homeassistant.core import HomeAssistant

from .common import position_message, static_message

TANKER = 563000400
FERRY = 567000401
OTHER = 567000402


def _publish(coordinator: AisTankerCoordinator) -> None:
    """Build a snapshot and notify the listeners like the coordinator does."""
    coordinator.data = coordinator._build_snapshot()
    coordinator.async_update_listeners()


# ---------------------------------------------------------------------------
# Option parsing
# ---------------------------------------------------------------------------
def test_parse_watchlist() -> None:
    """Commas, semicolons, spaces and lines separate; duplicates are dropped."""
    assert parse_watchlist("") == []
    assert parse_watchlist(None) == []
    assert parse_watchlist(" 563000400, 567000401\n567000402;563000400 ") == [
        563000400,
        567000401,
        567000402,
    ]


@pytest.mark.parametrize(
    "raw",
    ["12345", "5630004001", "56300040A", "000000000", "563000400 MY BOAT", "<script>"],
)
def test_parse_watchlist_invalid(raw: str) -> None:
    """Anything but a 9 digit MMSI is rejected."""
    with pytest.raises(ValueError):
        parse_watchlist(raw)


def test_parse_watchlist_limit() -> None:
    """More than MAX_WATCHLIST ships are rejected."""
    raw = "\n".join(str(200_000_000 + index) for index in range(MAX_WATCHLIST + 1))
    with pytest.raises(ValueError):
        parse_watchlist(raw)
    assert len(parse_watchlist("\n".join(raw.splitlines()[:MAX_WATCHLIST]))) == MAX_WATCHLIST


# ---------------------------------------------------------------------------
# Tracker
# ---------------------------------------------------------------------------
def test_tracker_observe_and_take_new() -> None:
    """A listed ship is new once it has a position; unlisted ships are ignored."""
    tracker = WatchlistTracker([FERRY])
    assert FERRY in tracker
    assert OTHER not in tracker
    assert not tracker.observe(OTHER, {"lat": 1.0, "lon": 100.0}, 100.0, SOURCE_LOCAL)
    # static data only: known, but not new yet
    assert not tracker.observe(FERRY, {"shipname": "SEA STAR", "shiptype": 60}, 100.0, SOURCE_LOCAL)
    assert tracker.take_new() == []
    assert tracker.observe(FERRY, {"lat": 1.0, "lon": 100.0, "speed": 12.0}, 110.0, SOURCE_PELYR, "credit")
    assert tracker.take_new() == [FERRY]
    assert tracker.take_new() == []
    ship = tracker.ships()[FERRY]
    assert ship["shipname"] == "SEA STAR"
    assert ship["source"] == SOURCE_PELYR
    assert ship["attribution"] == "credit"


def test_tracker_ignores_older_positions() -> None:
    """A late report does not move the ship back."""
    tracker = WatchlistTracker([FERRY])
    tracker.observe(FERRY, {"lat": 2.0, "lon": 100.0}, 200.0, SOURCE_PELYR)
    tracker.observe(FERRY, {"lat": 1.0, "lon": 100.0, "shipname": "LATE"}, 150.0, SOURCE_AISHUB)
    ship = tracker.ships()[FERRY]
    assert ship["lat"] == 2.0
    assert ship["source"] == SOURCE_PELYR
    assert ship["shipname"] == "LATE"
    assert ship["last_seen"] == 200.0


def test_tracker_purge_allows_new_appearance() -> None:
    """After the stale timeout a ship is forgotten and is new again when heard."""
    tracker = WatchlistTracker([FERRY])
    tracker.observe(FERRY, {"lat": 1.0, "lon": 100.0}, 100.0, SOURCE_LOCAL)
    assert tracker.take_new() == [FERRY]
    tracker.purge(1000.0, 600.0)
    assert tracker.ships() == {}
    assert tracker.present == frozenset()
    tracker.observe(FERRY, {"lat": 1.0, "lon": 100.0}, 1000.0, SOURCE_LOCAL)
    assert tracker.take_new() == [FERRY]


# ---------------------------------------------------------------------------
# Coordinator
# ---------------------------------------------------------------------------
async def test_watchlist_event_for_any_ship_type(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """A ferry from Pelyr (not a tanker) on the watchlist fires the event once."""
    coordinator = make_coordinator(watchlist=f"{FERRY}\n{TANKER}")
    coordinator._zone_warmup_until = 0.0
    events = async_capture_events(hass, EVENT_WATCHLIST_SEEN)
    now = time.time()

    coordinator._on_stream_record(
        SOURCE_PELYR, static_message(FERRY, shiptype=60, shipname="SEA STAR"), now, "Pelyr credit", "A"
    )
    pushed = coordinator._ingest(
        coordinator._pelyr, position_message(FERRY, 7.5, 98.5), now, seen=now, extra={"attribution": "Pelyr credit"}
    )
    assert pushed  # not a tanker, but on the watchlist
    _publish(coordinator)
    await hass.async_block_till_done()

    assert len(events) == 1
    data: dict[str, Any] = events[0].data
    assert data["mmsi"] == FERRY
    assert data["name"] == "SEA STAR"
    assert data["category"] == "passenger"
    assert data["source"] == SOURCE_PELYR
    assert data["reason"] == "appeared"
    assert (data["lat"], data["lon"]) == (7.5, 98.5)
    # never a relation to home
    assert "distance_km" not in data
    assert "bearing_deg" not in data

    # still present: no second event
    coordinator._ingest(coordinator._pelyr, position_message(FERRY, 7.51, 98.5), time.time())
    _publish(coordinator)
    await hass.async_block_till_done()
    assert len(events) == 1
    assert coordinator.watchlist_events_total == 1

    attrs = coordinator.data
    assert [vessel["mmsi"] for vessel in attrs.watchlist_vessels] == [FERRY]
    watch = attrs.watchlist_vessels[0]
    assert watch["on_map"] is False
    assert "distance_km" not in watch
    assert attrs.watchlist_size == 2
    # the ferry is not a tanker and not on the tanker map
    assert FERRY not in attrs.by_mmsi


async def test_watchlist_tanker_is_flagged(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """A tanker on the watchlist is flagged on the map and listed with its map position."""
    coordinator = make_coordinator(watchlist=str(TANKER))
    coordinator._zone_warmup_until = 0.0
    events = async_capture_events(hass, EVENT_WATCHLIST_SEEN)
    now = time.time()
    coordinator._ingest(coordinator._local, static_message(TANKER, shipname="WATCHED"), now)
    coordinator._ingest(coordinator._local, position_message(TANKER, 7.0, 98.0), now)
    coordinator._ingest(coordinator._local, static_message(OTHER, shiptype=70), now)
    coordinator._ingest(coordinator._local, position_message(OTHER, 7.1, 98.0), now)
    _publish(coordinator)
    await hass.async_block_till_done()

    data = coordinator.data
    assert data.by_mmsi[TANKER]["watchlist"] is True
    assert data.other_vessels[0]["watchlist"] is False
    assert data.watchlist_vessels[0]["on_map"] is True
    assert data.watchlist_vessels[0]["category"] == "tanker"
    assert data.watchlist_vessels[0]["source"] == SOURCE_LOCAL
    assert len(events) == 1
    assert events[0].data["name"] == "WATCHED"


async def test_watchlist_no_event_during_warmup(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Ships already in sight after a restart do not fire the event."""
    coordinator = make_coordinator(watchlist=str(FERRY))
    events = async_capture_events(hass, EVENT_WATCHLIST_SEEN)
    assert coordinator.zone_warmup_active
    coordinator._ingest(coordinator._local, position_message(FERRY, 7.0, 98.0), time.time())
    _publish(coordinator)
    await hass.async_block_till_done()
    assert events == []
    # listed, and not fired later either while it stays in sight
    assert [vessel["mmsi"] for vessel in coordinator.data.watchlist_vessels] == [FERRY]
    coordinator._zone_warmup_until = 0.0
    _publish(coordinator)
    await hass.async_block_till_done()
    assert events == []


async def test_watchlist_from_aishub_non_tanker(
    make_coordinator: Callable[..., AisTankerCoordinator],
) -> None:
    """AISHub records of non tankers are kept for the watchlist only."""
    coordinator = make_coordinator(watchlist=str(FERRY))
    now = time.time()
    record = {
        "MMSI": FERRY,
        "TYPE": 60,
        "LATITUDE": 7.2,
        "LONGITUDE": 98.3,
        "SOG": 15.0,
        "COG": 120.0,
        "NAME": "AISHUB FERRY",
        "TIME": now - 30,
    }
    tanker = {"MMSI": TANKER, "TYPE": 80, "LATITUDE": 7.0, "LONGITUDE": 98.0, "TIME": now - 30}
    coordinator._aishub_key = "user"

    async def _fetch(_zone: Any) -> list[dict[str, Any]]:
        return [record, tanker]

    coordinator._async_fetch_aishub = _fetch  # type: ignore[method-assign]
    await coordinator._async_poll_aishub()
    data = coordinator._build_snapshot()
    assert FERRY not in coordinator._aishub
    assert TANKER in coordinator._aishub
    assert [vessel["name"] for vessel in data.watchlist_vessels] == ["AISHUB FERRY"]
    assert data.watchlist_vessels[0]["source"] == SOURCE_AISHUB


async def test_watchlist_stale_ship_is_dropped(
    make_coordinator: Callable[..., AisTankerCoordinator],
) -> None:
    """A watchlist ship not heard within the stale timeout leaves the list."""
    coordinator = make_coordinator(watchlist=str(FERRY), stale_timeout_minutes=5)
    coordinator._ingest(coordinator._local, position_message(FERRY, 7.0, 98.0), time.time() - 600)
    assert coordinator._build_snapshot().watchlist_vessels == []


async def test_invalid_watchlist_option_is_ignored(
    make_coordinator: Callable[..., AisTankerCoordinator],
) -> None:
    """A broken option (edited by hand) does not stop the integration."""
    coordinator = make_coordinator(watchlist="not a list")
    assert coordinator.watchlist == frozenset()
    assert coordinator._build_snapshot().watchlist_vessels == []
