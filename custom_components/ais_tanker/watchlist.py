"""Watchlist: ships the user wants to know about, of any type and any source.

The option holds a list of MMSIs. Every message of a listed ship is kept here,
also when the ship is not a tanker, so the card can show it and the event
ais_tanker_watchlist_seen fires when it shows up. A ship counts as present
while it was heard within the stale timeout; when it is heard again after
that, the event fires again.
"""

from __future__ import annotations

from collections.abc import Iterable
import re
from typing import Any

from .const import MAX_WATCHLIST

_SEPARATORS = re.compile(r"[\s,;|]+")
_MMSI = re.compile(r"^\d{9}$")

# Fields of a message that belong to the position (taken only from newer reports)
_POSITION_FIELDS: tuple[str, ...] = ("lat", "lon", "speed", "course", "heading", "status")


def parse_watchlist(raw: str | None) -> list[int]:
    """Parse the watchlist option: 9 digit MMSIs separated by commas, spaces or lines.

    Duplicates are removed, the order is kept. Raises ValueError for anything
    that is not a 9 digit MMSI or for more than MAX_WATCHLIST entries.
    """
    if not raw or not str(raw).strip():
        return []
    result: list[int] = []
    seen: set[int] = set()
    for token in _SEPARATORS.split(str(raw).strip()):
        if not token:
            continue
        if not _MMSI.match(token) or int(token) == 0:
            raise ValueError(f"not a 9 digit MMSI: {token[:20]}")
        mmsi = int(token)
        if mmsi in seen:
            continue
        seen.add(mmsi)
        result.append(mmsi)
    if len(result) > MAX_WATCHLIST:
        raise ValueError(f"more than {MAX_WATCHLIST} ships")
    return result


class WatchlistTracker:
    """Latest data of the watchlist ships and which of them are present."""

    def __init__(self, mmsis: Iterable[int]) -> None:
        """Initialize the tracker for the given MMSIs."""
        self._mmsis: frozenset[int] = frozenset(mmsis)
        self._ships: dict[int, dict[str, Any]] = {}
        self._present: set[int] = set()

    def __contains__(self, mmsi: object) -> bool:
        """True if the MMSI is on the watchlist."""
        return mmsi in self._mmsis

    def __bool__(self) -> bool:
        """True if the watchlist is not empty."""
        return bool(self._mmsis)

    @property
    def mmsis(self) -> frozenset[int]:
        """The MMSIs on the watchlist."""
        return self._mmsis

    @property
    def present(self) -> frozenset[int]:
        """MMSIs that are present (heard with a position within the stale timeout)."""
        return frozenset(self._present)

    def ships(self) -> dict[int, dict[str, Any]]:
        """Raw records of the watchlist ships that have a position."""
        return {mmsi: rec for mmsi, rec in self._ships.items() if "lat" in rec and "lon" in rec}

    def observe(
        self,
        mmsi: int,
        fields: dict[str, Any],
        seen: float,
        source: str,
        attribution: str | None = None,
    ) -> bool:
        """Merge one normalized message of a watchlist ship.

        Position fields of a report older than the stored one are ignored.
        Returns True if the ship has a position now.
        """
        if mmsi not in self._mmsis:
            return False
        record = self._ships.setdefault(mmsi, {})
        previous_seen = record.get("last_seen")
        update = dict(fields)
        has_position = "lat" in update and "lon" in update
        if previous_seen is not None and seen < previous_seen:
            for key in _POSITION_FIELDS:
                update.pop(key, None)
            has_position = False
        record.update(update)
        if has_position:
            record["source"] = source
            if attribution:
                record["attribution"] = attribution
            else:
                record.pop("attribution", None)
        record["last_seen"] = max(seen, previous_seen or seen)
        return "lat" in record and "lon" in record

    def purge(self, now: float, stale_seconds: float) -> None:
        """Forget ships not heard within the stale timeout (they may appear again)."""
        cutoff = now - stale_seconds
        for mmsi in [m for m, rec in self._ships.items() if rec.get("last_seen", 0.0) < cutoff]:
            del self._ships[mmsi]
            self._present.discard(mmsi)

    def take_new(self) -> list[int]:
        """MMSIs that have a position and were not present before (marked present now)."""
        new = [
            mmsi
            for mmsi, rec in self._ships.items()
            if mmsi not in self._present and "lat" in rec and "lon" in rec
        ]
        self._present.update(new)
        return new
