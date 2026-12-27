"""Tests for the websocket command ais_tanker/trails."""

from __future__ import annotations

from collections.abc import Callable
import time

from custom_components.ais_tanker.const import WS_TYPE_TRAILS
from custom_components.ais_tanker.coordinator import AisTankerCoordinator
from custom_components.ais_tanker.websocket import async_register_websocket_commands
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

MMSI = 563000500


async def test_trails_command(
    hass: HomeAssistant,
    hass_ws_client,
    make_coordinator: Callable[..., AisTankerCoordinator],
) -> None:
    """The card reads the trails of the asked ships and minutes."""
    assert await async_setup_component(hass, "websocket_api", {})
    async_register_websocket_commands(hass)
    coordinator = make_coordinator()
    coordinator.config_entry.mock_state(hass, ConfigEntryState.LOADED)
    now = time.time()
    coordinator.trails.add(MMSI, now - 3000, 1.0, 100.0)
    coordinator.trails.add(MMSI, now - 600, 1.01, 100.0)
    coordinator.trails.add(MMSI, now - 60, 1.02, 100.0)
    coordinator.trails.add(563000501, now - 60, 2.0, 100.0)

    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": WS_TYPE_TRAILS, "minutes": 30, "mmsi": [MMSI]})
    response = await client.receive_json()
    assert response["success"]
    assert response["result"]["minutes"] == 30
    assert response["result"]["trails"] == {str(MMSI): [[1.01, 100.0], [1.02, 100.0]]}

    # default: 60 minutes, all ships
    await client.send_json_auto_id({"type": WS_TYPE_TRAILS})
    response = await client.receive_json()
    assert set(response["result"]["trails"]) == {str(MMSI), "563000501"}
    assert len(response["result"]["trails"][str(MMSI)]) == 3


async def test_trails_command_validation(
    hass: HomeAssistant,
    hass_ws_client,
    make_coordinator: Callable[..., AisTankerCoordinator],
) -> None:
    """Minutes outside 1-180 and broken MMSIs are rejected."""
    assert await async_setup_component(hass, "websocket_api", {})
    async_register_websocket_commands(hass)
    coordinator = make_coordinator()
    coordinator.config_entry.mock_state(hass, ConfigEntryState.LOADED)
    client = await hass_ws_client(hass)
    for payload in ({"minutes": 0}, {"minutes": 181}, {"mmsi": ["abc"]}, {"mmsi": [0]}):
        await client.send_json_auto_id({"type": WS_TYPE_TRAILS, **payload})
        response = await client.receive_json()
        assert not response["success"]
        assert response["error"]["code"] == "invalid_format"


async def test_trails_command_not_loaded(hass: HomeAssistant, hass_ws_client) -> None:
    """Without a loaded entry the command answers with an error."""
    assert await async_setup_component(hass, "websocket_api", {})
    async_register_websocket_commands(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": WS_TYPE_TRAILS})
    response = await client.receive_json()
    assert not response["success"]
    assert response["error"]["code"] == "not_loaded"
