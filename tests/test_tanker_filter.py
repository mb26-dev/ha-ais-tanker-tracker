"""Tests for the tanker filter (AIS ship types 80-89) and the merged snapshot."""

from __future__ import annotations

from collections.abc import Callable
import time

import pytest

from custom_components.ais_tanker.const import SOURCE_AISHUB, SOURCE_AISSTREAM, SOURCE_LOCAL
from custom_components.ais_tanker.coordinator import (
    AisTankerCoordinator,
    is_ship_mmsi,
    is_tanker_type,
    normalize_aishub_record,
    other_category,
    tanker_label,
)
from homeassistant.core import HomeAssistant

from .common import position_message, static_message


@pytest.mark.parametrize(("shiptype", "expected"), [(79, False), (80, True), (84, True), (89, True), (90, False)])
def test_is_tanker_type(shiptype: int, expected: bool) -> None:
    """Only AIS ship types 80-89 are tankers."""
    assert is_tanker_type(shiptype) is expected


@pytest.mark.parametrize("value", [None, "80", 80.0, True])
def test_is_tanker_type_needs_int(value: object) -> None:
    """Non integer values are never tankers."""
    assert is_tanker_type(value) is False


def test_tanker_label() -> None:
    """Readable labels for the tanker categories."""
    assert tanker_label(81) == "Tanker (Hazardous Cat A)"
    assert tanker_label(89) == "Tanker (No Additional Info)"
    assert tanker_label(None) == "Unknown"
    assert tanker_label(70) == "Unknown"


@pytest.mark.parametrize(
    ("shiptype", "expected"),
    [
        (60, ("passenger", "Passenger / ferry")),
        (69, ("passenger", "Passenger / ferry")),
        (40, ("high_speed", "High speed craft")),
        (70, ("cargo", "Cargo")),
        (30, ("fishing", "Fishing")),
        (36, ("leisure", "Sailing")),
        (37, ("leisure", "Pleasure craft")),
        (52, ("service", "Tug")),
        (35, ("military", "Military ops")),
        (95, ("other", "Other type")),
        (0, ("unknown", "Unknown type")),
        (None, ("unknown", "Unknown type")),
    ],
)
def test_other_category(shiptype: int | None, expected: tuple[str, str]) -> None:
    """Non tanker ship types map to the card's categories."""
    assert other_category(shiptype) == expected


@pytest.mark.parametrize(
    ("mmsi", "expected"),
    [(503024420, True), (211000001, True), (5671041, False), (2579999, False), (992351000, False), (111232506, False)],
)
def test_is_ship_mmsi(mmsi: int, expected: bool) -> None:
    """Base stations, AtoN and SAR aircraft are no ships."""
    assert is_ship_mmsi(mmsi) is expected


def test_aishub_non_tanker_is_dropped() -> None:
    """AISHub records of other ship types are ignored."""
    record = {"MMSI": 211000001, "TYPE": 70, "LATITUDE": 1.0, "LONGITUDE": 103.0}
    assert normalize_aishub_record(record, time.time()) is None
    record["TYPE"] = 84
    assert normalize_aishub_record(record, time.time()) is not None


async def test_tanker_from_local_sdr(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """A tanker becomes active once type and position are known."""
    coordinator = make_coordinator()
    now = time.time()
    mmsi = 563000001

    assert coordinator._ingest(coordinator._local, static_message(mmsi), now) is False
    assert coordinator._ingest(coordinator._local, position_message(mmsi, 1.2, 103.8), now) is True

    data = coordinator._build_snapshot()
    assert [vessel["mmsi"] for vessel in data.vessels] == [mmsi]
    vessel = data.by_mmsi[mmsi]
    assert vessel["source"] == SOURCE_LOCAL
    assert vessel["name"] == f"TEST {mmsi}"
    assert vessel["length_m"] == 180
    assert vessel["width_m"] == 32
    assert vessel["vessel_class"] == "Handysize / MR Tanker"
    assert vessel["load_status"] == "Laden"
    assert vessel["zones"] == []
    assert data.local_count == 1
    assert data.tracked_mmsi == [mmsi]


async def test_non_tanker_is_rejected(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Cargo ships are no tankers; the local SDR keeps them only as other ships."""
    coordinator = make_coordinator()
    now = time.time()
    mmsi = 211000001

    assert coordinator._ingest(coordinator._local, static_message(mmsi, shiptype=70), now) is False
    assert mmsi in coordinator._rejected
    assert coordinator._ingest(coordinator._local, position_message(mmsi, 1.2, 103.8), now) is True
    assert mmsi not in coordinator._local
    data = coordinator._build_snapshot()
    assert data.vessels == []
    assert [other["mmsi"] for other in data.other_vessels] == [mmsi]
    other = data.other_vessels[0]
    assert other["category"] == "cargo"
    assert other["category_label"] == "Cargo"
    assert other["name"] == f"TEST {mmsi}"
    assert other["source"] == SOURCE_LOCAL
    assert data.other_count == 1


async def test_non_tanker_from_aisstream_is_not_kept(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Other ships are only kept from the local SDR, never from the global feeds."""
    coordinator = make_coordinator()
    now = time.time()
    mmsi = 211000002

    coordinator._ingest(coordinator._stream, static_message(mmsi, shiptype=60), now)
    assert coordinator._ingest(coordinator._stream, position_message(mmsi, 1.2, 103.8), now) is False
    data = coordinator._build_snapshot()
    assert data.vessels == []
    assert data.other_vessels == []


async def test_base_station_is_no_other_ship(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Base stations (MMSI 00MIDxxxx) never show up as ships."""
    coordinator = make_coordinator()
    now = time.time()
    coordinator._ingest(coordinator._local, position_message(5671041, 8.05, 98.9, type=4), now)
    assert coordinator._build_snapshot().other_vessels == []


async def test_unclassified_local_ship_is_other(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """A local ship without static data yet is shown as other ship of unknown type."""
    coordinator = make_coordinator()
    mmsi = 503024420
    coordinator._ingest(coordinator._local, position_message(mmsi, 8.0, 98.9, type=18), time.time())

    data = coordinator._build_snapshot()
    assert data.vessels == []
    assert data.pending_count == 1
    assert [other["mmsi"] for other in data.other_vessels] == [mmsi]
    assert data.other_vessels[0]["category"] == "unknown"


async def test_other_ship_turning_out_to_be_tanker(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """A ship that later reports a tanker type leaves the other list."""
    coordinator = make_coordinator()
    now = time.time()
    mmsi = 563000009
    coordinator._ingest(coordinator._local, position_message(mmsi, 1.2, 103.8), now)
    assert [o["mmsi"] for o in coordinator._build_snapshot().other_vessels] == [mmsi]

    coordinator._ingest(coordinator._local, static_message(mmsi), now)
    data = coordinator._build_snapshot()
    assert mmsi in data.by_mmsi
    assert data.other_vessels == []


async def test_unclassified_vessel_is_pending(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """A position without known ship type is counted as pending, not shown."""
    coordinator = make_coordinator()
    coordinator._ingest(coordinator._local, position_message(563000002, 1.2, 103.8), time.time())

    data = coordinator._build_snapshot()
    assert data.vessels == []
    assert data.pending_count == 1


async def test_tanker_changing_to_other_type_is_removed(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """A tanker that reports another ship type disappears from the snapshot."""
    coordinator = make_coordinator()
    now = time.time()
    mmsi = 563000003
    coordinator._ingest(coordinator._local, static_message(mmsi), now)
    coordinator._ingest(coordinator._local, position_message(mmsi, 1.2, 103.8), now)
    assert mmsi in coordinator._build_snapshot().by_mmsi

    assert coordinator._ingest(coordinator._local, static_message(mmsi, shiptype=60), now) is True
    assert mmsi not in coordinator._build_snapshot().by_mmsi
    assert mmsi in coordinator._rejected


async def test_source_priority_and_merge(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Local SDR wins over aisstream.io, missing fields come from AISHub."""
    coordinator = make_coordinator()
    now = time.time()
    mmsi = 563000004

    coordinator._aishub[mmsi] = {
        "lat": 1.0,
        "lon": 103.0,
        "shiptype": 80,
        "shipname": "FROM AISHUB",
        "destination": "SINGAPORE",
        "last_seen": now,
    }
    coordinator._ingest(coordinator._stream, position_message(mmsi, 1.1, 103.1), now)
    data = coordinator._build_snapshot()
    vessel = data.by_mmsi[mmsi]
    assert vessel["source"] == SOURCE_AISSTREAM
    assert vessel["lat"] == 1.1
    assert vessel["destination"] == "SINGAPORE"

    coordinator._ingest(coordinator._local, position_message(mmsi, 1.2, 103.2), now)
    vessel = coordinator._build_snapshot().by_mmsi[mmsi]
    assert vessel["source"] == SOURCE_LOCAL
    assert vessel["lat"] == 1.2
    assert vessel["name"] == "FROM AISHUB"

    coordinator._local.clear()
    coordinator._stream.clear()
    assert coordinator._build_snapshot().by_mmsi[mmsi]["source"] == SOURCE_AISHUB


async def test_stale_vessels_are_purged(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Vessels without updates within the stale timeout are removed."""
    coordinator = make_coordinator(stale_timeout_minutes=10)
    old = time.time() - 11 * 60
    mmsi = 563000005
    coordinator._ingest(coordinator._local, static_message(mmsi), old)
    coordinator._ingest(coordinator._local, position_message(mmsi, 1.2, 103.8), old)

    assert coordinator._build_snapshot().vessels == []
    assert mmsi not in coordinator._local


async def test_max_tracked_vessels(
    hass: HomeAssistant, make_coordinator: Callable[..., AisTankerCoordinator]
) -> None:
    """Only the nearest N tankers get a device tracker."""
    coordinator = make_coordinator(max_tracked_vessels=2)
    now = time.time()
    home_lat = hass.config.latitude
    home_lon = hass.config.longitude
    for index, mmsi in enumerate((563000011, 563000012, 563000013)):
        coordinator._ingest(coordinator._local, static_message(mmsi), now)
        coordinator._ingest(
            coordinator._local, position_message(mmsi, home_lat + 0.1 * (3 - index), home_lon), now
        )

    data = coordinator._build_snapshot()
    assert [vessel["mmsi"] for vessel in data.vessels] == [563000013, 563000012, 563000011]
    assert data.tracked_mmsi == [563000013, 563000012]
