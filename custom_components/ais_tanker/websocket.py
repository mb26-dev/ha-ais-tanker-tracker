"""Websocket API of the AIS Tanker Tracker integration.

ais_tanker/trails returns the recent track of the ships the card shows. The
trails are read on demand, so they never end up in an entity state or in the
recorder database.
"""

from __future__ import annotations

import time
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback

from .const import (
    DOMAIN,
    TRAIL_DEFAULT_MINUTES,
    TRAIL_MAX_MINUTES,
    WS_TRAILS_MAX_MMSI,
    WS_TYPE_TRAILS,
)
from .coordinator import AisTankerCoordinator


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register the websocket commands (once per Home Assistant start)."""
    websocket_api.async_register_command(hass, ws_trails)


def _loaded_coordinator(hass: HomeAssistant) -> AisTankerCoordinator | None:
    """Coordinator of the loaded config entry, if any."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED and isinstance(
            getattr(entry, "runtime_data", None), AisTankerCoordinator
        ):
            return entry.runtime_data
    return None


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_TYPE_TRAILS,
        vol.Optional("minutes", default=TRAIL_DEFAULT_MINUTES): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=TRAIL_MAX_MINUTES)
        ),
        vol.Optional("mmsi"): vol.All(
            [vol.All(vol.Coerce(int), vol.Range(min=1, max=999_999_999))],
            vol.Length(max=WS_TRAILS_MAX_MMSI),
        ),
    }
)
@callback
def ws_trails(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return the trails of the last minutes: {"trails": {"<mmsi>": [[lat, lon], ...]}}."""
    coordinator = _loaded_coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_loaded", "AIS Tanker Tracker is not loaded")
        return
    trails = coordinator.trails.get(time.time(), msg["minutes"], msg.get("mmsi"))
    connection.send_result(
        msg["id"],
        {
            "minutes": msg["minutes"],
            "max_minutes": TRAIL_MAX_MINUTES,
            "trails": {str(mmsi): points for mmsi, points in trails.items()},
        },
    )
