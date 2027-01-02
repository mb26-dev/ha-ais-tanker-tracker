"""Statistics of the local receiver: messages, ships and range per day.

Only messages of the own receiver (MQTT) count. Distances and bearings are
relative to the home location, so they stay in this Home Assistant: they are
left out of the diagnostics and the card hides them in privacy mode.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
import math
from typing import Any

from .const import (
    RANGE_CONFIRM_SECONDS,
    RANGE_DAYS,
    RANGE_JUMP_MIN_KM,
    RANGE_MAX_KM,
    RANGE_MAX_SPEED_KNOTS,
    RANGE_SECTORS,
    RECEIVER_HOME_MOVED_KM,
    RECEIVER_MAX_VESSELS,
)

KM_PER_NM = 1.852


@dataclass(slots=True)
class Contact:
    """A ship heard at a distance from the receiver."""

    km: float
    mmsi: int
    name: str | None
    ts: float

    def as_dict(self) -> dict[str, Any]:
        """Serializable form."""
        return {"km": self.km, "mmsi": self.mmsi, "name": self.name, "ts": self.ts}

    @classmethod
    def from_dict(cls, raw: Any) -> Contact | None:
        """Read a stored contact, None when it is broken."""
        if not isinstance(raw, dict):
            return None
        km, mmsi, name, ts = raw.get("km"), raw.get("mmsi"), raw.get("name"), raw.get("ts")
        if not _is_distance(km) or not isinstance(mmsi, int) or not isinstance(ts, (int, float)):
            return None
        return cls(float(km), mmsi, name if isinstance(name, str) else None, float(ts))


@dataclass(slots=True)
class DayStats:
    """Counters of one local day."""

    messages: int = 0
    vessels: set[int] = field(default_factory=set)
    farthest: Contact | None = None


def _is_distance(value: Any) -> bool:
    """True for a usable distance in km."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0 <= value <= RANGE_MAX_KM
    )


def sector_of(bearing_deg: float) -> int:
    """Index of the sector a bearing falls into (0 starts at north)."""
    return int((bearing_deg % 360.0) // (360.0 / RANGE_SECTORS)) % RANGE_SECTORS


class ReceiverStats:
    """Daily counters, record range and the range per sector of the last days."""

    def __init__(self) -> None:
        """Start empty."""
        self._day: date | None = None
        self._today = DayStats()
        self._record: Contact | None = None
        self._sectors: dict[date, list[float | None]] = {}
        # Last position per ship, to confirm a range with a second report
        self._last: dict[int, tuple[float, float, float]] = {}
        self._home: tuple[float, float] | None = None

    # ------------------------------------------------------------------
    # Input
    # ------------------------------------------------------------------
    def set_home(self, lat: float, lon: float, distance_km: float | None) -> None:
        """Set the receiver position; all ranges are void after a move.

        distance_km is the distance to the previous position (None = unknown).
        """
        if distance_km is not None and distance_km > RECEIVER_HOME_MOVED_KM:
            self._record = None
            self._sectors.clear()
            self._today.farthest = None
            self._last.clear()
        self._home = (lat, lon)

    @property
    def home(self) -> tuple[float, float] | None:
        """Position the ranges belong to."""
        return self._home

    def roll(self, today: date) -> None:
        """Start a new day when the local date has changed."""
        if self._day == today:
            return
        self._day = today
        self._today = DayStats()
        oldest = today - timedelta(days=RANGE_DAYS - 1)
        for day in [d for d in self._sectors if d < oldest or d > today]:
            del self._sectors[day]

    def add_message(self, today: date, ship_mmsi: int | None) -> None:
        """Count one message; ship_mmsi is None for base stations and aids to navigation."""
        self.roll(today)
        self._today.messages += 1
        if ship_mmsi is not None and len(self._today.vessels) < RECEIVER_MAX_VESSELS:
            self._today.vessels.add(ship_mmsi)

    def add_name(self, mmsi: int, name: str) -> None:
        """Fill in the name of a far ship that was heard without one."""
        for contact in (self._today.farthest, self._record):
            if contact is not None and contact.mmsi == mmsi and not contact.name:
                contact.name = name

    def add_position(
        self,
        today: date,
        now: float,
        mmsi: int,
        name: str | None,
        *,
        km: float,
        bearing_deg: float,
        moved_km: float | None,
        elapsed: float | None,
    ) -> bool:
        """Use the distance of a ship, True when a range changed.

        moved_km and elapsed describe the step since the previous report of the
        same ship. A position only counts when that report confirms it, so a
        single corrupt message cannot set a record.
        """
        if not _is_distance(km) or moved_km is None or elapsed is None:
            return False
        if elapsed > RANGE_CONFIRM_SECONDS:
            return False
        limit = max(RANGE_JUMP_MIN_KM, RANGE_MAX_SPEED_KNOTS * KM_PER_NM * elapsed / 3600.0)
        if moved_km > limit:
            return False
        self.roll(today)
        km = round(km, 2)
        changed = False
        sectors = self._sectors.setdefault(today, [None] * RANGE_SECTORS)
        index = sector_of(bearing_deg)
        if sectors[index] is None or km > sectors[index]:
            sectors[index] = km
            changed = True
        if self._today.farthest is None or km > self._today.farthest.km:
            self._today.farthest = Contact(km, mmsi, name, now)
            changed = True
        if self._record is None or km > self._record.km:
            self._record = Contact(km, mmsi, name, now)
            changed = True
        return changed

    def last_position(self, mmsi: int) -> tuple[float, float, float] | None:
        """Previous (time, lat, lon) of a ship."""
        return self._last.get(mmsi)

    def remember_position(self, mmsi: int, now: float, lat: float, lon: float) -> None:
        """Store the position for the next check, old ships are dropped."""
        if mmsi not in self._last and len(self._last) >= RECEIVER_MAX_VESSELS:
            cutoff = now - RANGE_CONFIRM_SECONDS
            self._last = {m: pos for m, pos in self._last.items() if pos[0] >= cutoff}
            if len(self._last) >= RECEIVER_MAX_VESSELS:
                self._last.pop(min(self._last, key=lambda m: self._last[m][0]))
        self._last[mmsi] = (now, lat, lon)

    # ------------------------------------------------------------------
    # Output
    # ------------------------------------------------------------------
    @property
    def messages_today(self) -> int:
        """Messages received today."""
        return self._today.messages

    @property
    def vessels_today(self) -> int:
        """Different ships heard today."""
        return len(self._today.vessels)

    @property
    def farthest_today(self) -> Contact | None:
        """Farthest ship of today."""
        return self._today.farthest

    @property
    def record(self) -> Contact | None:
        """Farthest ship ever heard."""
        return self._record

    def sectors(self, days: Iterable[date] | None = None) -> list[float | None]:
        """Maximum distance per sector over the given days (default: all stored days)."""
        wanted = self._sectors if days is None else [d for d in days if d in self._sectors]
        result: list[float | None] = [None] * RANGE_SECTORS
        for day in wanted:
            for index, km in enumerate(self._sectors[day]):
                if km is not None and (result[index] is None or km > result[index]):
                    result[index] = km
        return result

    # ------------------------------------------------------------------
    # Storage
    # ------------------------------------------------------------------
    def as_dict(self) -> dict[str, Any]:
        """Serializable snapshot."""
        return {
            "home": list(self._home) if self._home else None,
            "day": self._day.isoformat() if self._day else None,
            "messages": self._today.messages,
            "vessels": sorted(self._today.vessels),
            "farthest": self._today.farthest.as_dict() if self._today.farthest else None,
            "record": self._record.as_dict() if self._record else None,
            "sectors": {day.isoformat(): list(row) for day, row in self._sectors.items()},
        }

    def load(self, raw: Any, today: date) -> None:
        """Restore a snapshot, broken parts are skipped."""
        if not isinstance(raw, dict):
            return
        home = raw.get("home")
        if (
            isinstance(home, list)
            and len(home) == 2
            and all(isinstance(v, (int, float)) and math.isfinite(v) for v in home)
        ):
            self._home = (float(home[0]), float(home[1]))
        self._record = Contact.from_dict(raw.get("record"))
        sectors = raw.get("sectors")
        if isinstance(sectors, dict):
            for key, row in sectors.items():
                try:
                    day = date.fromisoformat(key)
                except (TypeError, ValueError):
                    continue
                if isinstance(row, list) and len(row) == RANGE_SECTORS:
                    self._sectors[day] = [float(v) if _is_distance(v) else None for v in row]
        if raw.get("day") == today.isoformat():
            messages = raw.get("messages")
            vessels = raw.get("vessels")
            self._day = today
            self._today = DayStats(
                messages=messages if isinstance(messages, int) and messages > 0 else 0,
                vessels=(
                    {m for m in vessels if isinstance(m, int)} if isinstance(vessels, list) else set()
                ),
                farthest=Contact.from_dict(raw.get("farthest")),
            )
        # Also drops the days that are too old
        day, self._day = self._day, None
        if day == today:
            kept = self._today
            self.roll(today)
            self._today = kept
        else:
            self.roll(today)
