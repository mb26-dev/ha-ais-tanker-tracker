"""Tests for the trails (recent track per ship, memory only)."""

from __future__ import annotations

from collections.abc import Callable
import time

from custom_components.ais_tanker.const import (
    TRAIL_MAX_MINUTES,
    TRAIL_MIN_SPACING_SECONDS,
)
from custom_components.ais_tanker.coordinator import AisTankerCoordinator
from custom_components.ais_tanker.trails import TrailStore, distance_m

from .common import position_message, static_message

T0 = 1_800_000_000.0
MMSI = 563000300
# About 0.005 degrees of latitude = 556 m
STEP = 0.005


def test_distance_m() -> None:
    """One degree of latitude is about 111 km."""
    assert 110_000 < distance_m(0.0, 100.0, 1.0, 100.0) < 112_000
    assert distance_m(1.0, 100.0, 1.0, 100.0) == 0.0


def test_first_point_is_stored() -> None:
    """The first report of a ship starts its trail."""
    store = TrailStore()
    assert store.add(MMSI, T0, 1.0, 100.0)
    assert len(store) == 1
    assert store.get(T0, 60) == {MMSI: [[1.0, 100.0]]}


def test_spacing_and_minimum_move() -> None:
    """Points closer in time than the spacing or without movement are skipped."""
    store = TrailStore()
    store.add(MMSI, T0, 1.0, 100.0)
    # too soon
    assert not store.add(MMSI, T0 + TRAIL_MIN_SPACING_SECONDS - 1, 1.0 + STEP, 100.0)
    # not newer
    assert not store.add(MMSI, T0, 1.0 + STEP, 100.0)
    # at anchor: time passed, but no movement
    assert not store.add(MMSI, T0 + 600, 1.00001, 100.0)
    # moving
    assert store.add(MMSI, T0 + 60, 1.0 + STEP, 100.0)
    assert store.add(MMSI, T0 + 120, 1.0 + 2 * STEP, 100.0)
    assert store.get(T0 + 120, 60)[MMSI] == [[1.0, 100.0], [1.005, 100.0], [1.01, 100.0]]
    assert store.points_total == 3


def test_invalid_positions_are_ignored() -> None:
    """Positions outside the valid range or not finite are not stored."""
    store = TrailStore()
    assert not store.add(MMSI, T0, 91.0, 100.0)
    assert not store.add(MMSI, T0, 1.0, 181.0)
    assert not store.add(MMSI, float("nan"), 1.0, 100.0)
    assert len(store) == 0


def test_jump_starts_a_new_trail() -> None:
    """A position far too fast for a ship does not draw a line across the map."""
    store = TrailStore()
    store.add(MMSI, T0, 1.0, 100.0)
    store.add(MMSI, T0 + 60, 1.0 + STEP, 100.0)
    # 1 degree (111 km) in 60 s
    assert store.add(MMSI, T0 + 120, 2.0, 100.0)
    assert store.get(T0 + 120, 60)[MMSI] == [[2.0, 100.0]]


def test_window_and_prune() -> None:
    """get() returns only the requested minutes, prune() drops old points."""
    store = TrailStore()
    for index in range(10):
        store.add(MMSI, T0 + index * 600, 1.0 + index * STEP, 100.0)
    now = T0 + 9 * 600
    # last 30 minutes: points at 60, 70, 80, 90 min (30 min ago is included)
    assert len(store.get(now, 30)[MMSI]) == 4
    # more than the maximum is cut to the maximum
    assert len(store.get(now, 10_000)[MMSI]) == 10
    store.prune(now + TRAIL_MAX_MINUTES * 60 - 1000)
    assert len(store.get(now, TRAIL_MAX_MINUTES)[MMSI]) < 10
    store.prune(now + TRAIL_MAX_MINUTES * 60 + 1)
    assert len(store) == 0


def test_filter_by_mmsi_and_limits() -> None:
    """Only the asked ships are returned; the store keeps a bounded number of ships."""
    store = TrailStore(max_vessels=2)
    store.add(1, T0, 1.0, 100.0)
    store.add(2, T0 + 1, 2.0, 100.0)
    store.add(3, T0 + 2, 3.0, 100.0)  # drops ship 1 (oldest last point)
    assert len(store) == 2
    assert set(store.get(T0 + 2, 60)) == {2, 3}
    assert set(store.get(T0 + 2, 60, [3, 99])) == {3}
    store.remove(3)
    assert set(store.get(T0 + 2, 60)) == {2}


def test_max_points_per_ship() -> None:
    """A trail never holds more than max_points."""
    store = TrailStore(max_points=5, min_spacing=1, min_move_m=1)
    for index in range(20):
        store.add(MMSI, T0 + index * 10, 1.0 + index * 0.001, 100.0)
    assert len(store.get(T0 + 200, 60)[MMSI]) == 5


async def test_coordinator_records_published_positions(
    make_coordinator: Callable[..., AisTankerCoordinator],
) -> None:
    """Every published ship (tanker or other ship of the local SDR) gets a trail."""
    coordinator = make_coordinator()
    now = time.time()
    coordinator._ingest(coordinator._local, static_message(MMSI), now - 120)
    coordinator._ingest(coordinator._local, position_message(MMSI, 1.0, 100.0), now - 120)
    coordinator._build_snapshot()
    coordinator._ingest(coordinator._local, position_message(MMSI, 1.0 + STEP, 100.0), now)
    coordinator._build_snapshot()
    # an other ship (cargo) heard by the local SDR
    coordinator._ingest(coordinator._local, static_message(563000301, shiptype=70), now - 120)
    coordinator._ingest(coordinator._local, position_message(563000301, 2.0, 100.0), now - 120)
    coordinator._build_snapshot()

    trails = coordinator.trails.get(time.time(), 60)
    assert trails[MMSI] == [[1.0, 100.0], [1.005, 100.0]]
    assert trails[563000301] == [[2.0, 100.0]]


async def test_coordinator_drops_old_trails(
    make_coordinator: Callable[..., AisTankerCoordinator],
) -> None:
    """Trails older than the maximum age are pruned with the stale vessels."""
    coordinator = make_coordinator()
    coordinator.trails.add(MMSI, time.time() - TRAIL_MAX_MINUTES * 60 - 10, 1.0, 100.0)
    coordinator._build_snapshot()
    assert len(coordinator.trails) == 0
