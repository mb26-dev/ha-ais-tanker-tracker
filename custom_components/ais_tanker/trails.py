"""Trails: the recent track of every ship, kept in memory only.

The coordinator adds the position of each ship it publishes. A point is kept
at most every TRAIL_MIN_SPACING_SECONDS and only when the ship moved at least
TRAIL_MIN_MOVE_M, so ships at anchor cost one point. Points older than
TRAIL_MAX_MINUTES are dropped. Nothing is written to disk or to the recorder:
after a restart the trails start empty.

The card reads the trails of the ships it shows with the websocket command
ais_tanker/trails (see websocket.py).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
import math

from .const import (
    TRAIL_JUMP_MIN_M,
    TRAIL_MAX_MINUTES,
    TRAIL_MAX_POINTS,
    TRAIL_MAX_SPEED_KNOTS,
    TRAIL_MAX_VESSELS,
    TRAIL_MIN_MOVE_M,
    TRAIL_MIN_SPACING_SECONDS,
)

_EARTH_RADIUS_M = 6_371_008.8
_KNOT_MS = 1852.0 / 3600.0

# One trail point: (time stamp, latitude, longitude)
TrailPoint = tuple[float, float, float]


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great circle distance in metres."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * _EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


class TrailStore:
    """Recent positions per MMSI (ring buffers, memory only)."""

    def __init__(
        self,
        max_minutes: int = TRAIL_MAX_MINUTES,
        min_spacing: float = TRAIL_MIN_SPACING_SECONDS,
        min_move_m: float = TRAIL_MIN_MOVE_M,
        max_points: int = TRAIL_MAX_POINTS,
        max_vessels: int = TRAIL_MAX_VESSELS,
    ) -> None:
        """Initialize an empty store."""
        self._max_age = max_minutes * 60.0
        self._min_spacing = min_spacing
        self._min_move = min_move_m
        self._max_points = max(2, max_points)
        self._max_vessels = max(1, max_vessels)
        self._trails: dict[int, deque[TrailPoint]] = {}

    def __len__(self) -> int:
        """Number of ships with a trail."""
        return len(self._trails)

    @property
    def points_total(self) -> int:
        """Number of stored points over all ships."""
        return sum(len(points) for points in self._trails.values())

    def add(self, mmsi: int, ts: float, lat: float, lon: float) -> bool:
        """Add a position. Returns True if a point was stored.

        Reports that are not newer than the last point, closer in time than the
        minimum spacing or closer than the minimum move are skipped. A jump that
        is far too fast for a ship starts a new trail.
        """
        if not (math.isfinite(ts) and math.isfinite(lat) and math.isfinite(lon)):
            return False
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return False
        point: TrailPoint = (float(ts), round(float(lat), 5), round(float(lon), 5))
        trail = self._trails.get(mmsi)
        if trail is None:
            if len(self._trails) >= self._max_vessels:
                self._drop_oldest()
            self._trails[mmsi] = deque([point], maxlen=self._max_points)
            return True
        last_ts, last_lat, last_lon = trail[-1]
        if ts <= last_ts:
            return False
        moved = distance_m(last_lat, last_lon, point[1], point[2])
        if moved > TRAIL_JUMP_MIN_M and moved / (ts - last_ts) > TRAIL_MAX_SPEED_KNOTS * _KNOT_MS:
            trail.clear()
            trail.append(point)
            return True
        if ts - last_ts < self._min_spacing or moved < self._min_move:
            return False
        trail.append(point)
        return True

    def prune(self, now: float) -> None:
        """Drop points older than the maximum age and empty trails."""
        cutoff = now - self._max_age
        for mmsi in list(self._trails):
            trail = self._trails[mmsi]
            while trail and trail[0][0] < cutoff:
                trail.popleft()
            if not trail:
                del self._trails[mmsi]

    def remove(self, mmsi: int) -> None:
        """Forget the trail of one ship."""
        self._trails.pop(mmsi, None)

    def get(
        self,
        now: float,
        minutes: float,
        mmsis: Iterable[int] | None = None,
    ) -> dict[int, list[list[float]]]:
        """Trails of the last minutes as [[lat, lon], ...] (oldest first).

        The card adds the current position of the ship, so a single point is
        enough for a line. Ships without a point in the window are left out.
        """
        cutoff = now - max(0.0, min(float(minutes), self._max_age / 60.0)) * 60.0
        wanted = self._trails.keys() if mmsis is None else [m for m in mmsis if m in self._trails]
        result: dict[int, list[list[float]]] = {}
        for mmsi in wanted:
            points = [[lat, lon] for ts, lat, lon in self._trails[mmsi] if ts >= cutoff]
            if points:
                result[mmsi] = points
        return result

    def _drop_oldest(self) -> None:
        """Make room: forget the trail whose last point is the oldest."""
        if not self._trails:
            return
        oldest = min(self._trails, key=lambda mmsi: self._trails[mmsi][-1][0])
        del self._trails[oldest]
