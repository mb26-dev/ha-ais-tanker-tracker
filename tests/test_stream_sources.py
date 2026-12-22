"""Coordinator tests for the stream sources: merging, repairs, card hints, options."""

from __future__ import annotations

from collections.abc import Callable
import json
import time
from typing import Any
from unittest.mock import patch

import pytest

from custom_components.ais_tanker.config_flow import _validate_input
from custom_components.ais_tanker.const import (
    AISSTREAM_END_TIMESTAMP,
    CONF_OPENWATERS_TOKEN,
    CONF_PELYR_API_KEY,
    DEFAULT_OPTIONS,
    DOMAIN,
    SOURCE_AISSTREAM,
    SOURCE_OPENWATERS,
    SOURCE_PELYR,
    STREAM_STATE_CONNECTED,
    STREAM_STATE_ERROR,
)
from custom_components.ais_tanker.coordinator import AisTankerCoordinator
from custom_components.ais_tanker.diagnostics import async_get_config_entry_diagnostics
from custom_components.ais_tanker.streams import FAILURE_AUTH, Box, box_area_km2, box_area_sqdeg
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .common import make_entry, position_message, static_message

PELYR_KEY = "pk_test_secret_value"
WATERS_TOKEN = "ak1.secret-token"
STREAM_KEY = "aisstream-secret"
BEFORE_END = AISSTREAM_END_TIMESTAMP - 9 * 86400


@pytest.fixture
def make_streams(
    make_coordinator: Callable[..., AisTankerCoordinator],
) -> Callable[..., AisTankerCoordinator]:
    """Coordinator with a fixed clock before the aisstream.io end date."""

    def _make(**overrides: Any) -> AisTankerCoordinator:
        with patch("custom_components.ais_tanker.streams.time.time", return_value=BEFORE_END):
            coordinator = make_coordinator(**overrides)
        for source in coordinator.sources.values():
            source.clock = lambda: BEFORE_END
        return coordinator

    return _make


def pelyr(coordinator: AisTankerCoordinator, message: dict[str, Any], seen: float) -> None:
    """Feed one Pelyr record into the coordinator."""
    coordinator._on_stream_record(SOURCE_PELYR, message, seen, "AIS data from Pelyr", "A")


def waters(coordinator: AisTankerCoordinator, message: dict[str, Any], seen: float) -> None:
    """Feed one Open Waters record into the coordinator."""
    coordinator._on_stream_record(SOURCE_OPENWATERS, message, seen, "Open Waters AIS", "A")


async def test_newest_receive_time_wins(make_streams: Callable[..., AisTankerCoordinator]) -> None:
    """Between the streams the newest position is shown, with its source and credit."""
    coordinator = make_streams(pelyr_api_key=PELYR_KEY, openwaters_token=WATERS_TOKEN)
    mmsi = 563000101
    now = time.time()
    waters(coordinator, static_message(mmsi, shiptype=81), now - 120)
    pelyr(coordinator, position_message(mmsi, 1.10, 103.10), now - 60)
    waters(coordinator, position_message(mmsi, 1.20, 103.20), now - 30)

    vessel = coordinator._build_snapshot().by_mmsi[mmsi]
    assert vessel["source"] == SOURCE_OPENWATERS
    assert vessel["lat"] == 1.2
    assert vessel["attribution"] == "Open Waters AIS"
    assert vessel["vessel_type_code"] == 81
    assert vessel["name"] == f"TEST {mmsi}"

    pelyr(coordinator, position_message(mmsi, 1.30, 103.30), now - 5)
    data = coordinator._build_snapshot()
    vessel = data.by_mmsi[mmsi]
    assert vessel["source"] == SOURCE_PELYR
    assert vessel["lat"] == 1.3
    assert vessel["attribution"] == "AIS data from Pelyr"
    assert data.pelyr_count == 1
    assert data.openwaters_count == 0
    assert data.stream_count == 1
    assert "AIS data from Pelyr" in data.attributions


async def test_older_message_keeps_the_newer_position(
    make_streams: Callable[..., AisTankerCoordinator],
) -> None:
    """A late message of the same source does not move the vessel back."""
    coordinator = make_streams(pelyr_api_key=PELYR_KEY)
    mmsi = 563000102
    now = time.time()
    pelyr(coordinator, static_message(mmsi), now - 300)
    pelyr(coordinator, position_message(mmsi, 1.50, 103.50), now - 10)
    pelyr(coordinator, position_message(mmsi, 1.00, 103.00, draught=12.5), now - 100)
    record = coordinator._pelyr[mmsi]
    assert record["lat"] == 1.5
    assert record["draught"] == 12.5
    assert record["last_seen"] == pytest.approx(now - 10)


async def test_type_from_another_source(make_streams: Callable[..., AisTankerCoordinator]) -> None:
    """Pelyr positions without type become tankers once any source knows the type."""
    coordinator = make_streams(pelyr_api_key=PELYR_KEY, openwaters_token=WATERS_TOKEN)
    tanker, ferry = 563000103, 563000104
    now = time.time()
    pelyr(coordinator, position_message(tanker, 1.1, 103.1), now)
    pelyr(coordinator, position_message(ferry, 1.2, 103.2), now)
    data = coordinator._build_snapshot()
    assert data.vessels == []
    assert data.pending_count == 2
    assert coordinator._pelyr_static_candidates(50) == [tanker, ferry]

    waters(coordinator, static_message(tanker, shiptype=80), now)
    waters(coordinator, static_message(ferry, shiptype=60), now)
    data = coordinator._build_snapshot()
    assert [vessel["mmsi"] for vessel in data.vessels] == [tanker]
    assert data.vessels[0]["source"] == SOURCE_PELYR
    # The ferry is known as non-tanker and dropped from every stream cache
    assert ferry not in coordinator._pelyr
    assert ferry not in coordinator._openwaters
    assert coordinator._pelyr_static_candidates(50) == []


async def test_stream_boxes_follow_the_plan_limits(
    make_streams: Callable[..., AisTankerCoordinator],
) -> None:
    """Zones are cut to the Pelyr and Open Waters limits, aisstream.io keeps them."""
    coordinator = make_streams(
        pelyr_api_key=PELYR_KEY,
        openwaters_token=WATERS_TOKEN,
        aishub_zones="Wide:-20,20,80,120;Far:40,60,-60,-20",
    )
    pelyr_boxes = coordinator._pelyr_boxes(10, 3_500_000)
    assert sum(box_area_km2(box) for box in pelyr_boxes) <= 3_500_000
    waters_boxes = coordinator._openwaters_boxes()
    assert sum(box_area_sqdeg(box) for box in waters_boxes) <= 400
    assert coordinator._aisstream_boxes() == [Box(-20, 20, 80, 120), Box(40, 60, -60, -20)]

    without_zones = make_streams(pelyr_api_key=PELYR_KEY)
    (box,) = without_zones._pelyr_boxes(10, 3_500_000)
    lat, lon = without_zones._home()
    assert box.south < lat < box.north
    assert box.west < lon < box.east


async def test_repairs_for_aisstream(
    hass: HomeAssistant, make_streams: Callable[..., AisTankerCoordinator]
) -> None:
    """aisstream.io without replacement: warning; after the end date: ended issue."""
    registry = ir.async_get(hass)
    coordinator = make_streams(aisstream_api_key=STREAM_KEY)
    coordinator._update_repairs()
    issue = registry.async_get_issue(DOMAIN, "aisstream_shutdown")
    assert issue is not None
    assert issue.severity == ir.IssueSeverity.WARNING
    assert issue.learn_more_url.endswith("#data-sources")
    assert coordinator._build_snapshot().source_notice == "aisstream_ending"

    aisstream = coordinator.sources[SOURCE_AISSTREAM]
    aisstream.clock = lambda: AISSTREAM_END_TIMESTAMP + 60
    await coordinator._async_update_data()
    assert registry.async_get_issue(DOMAIN, "aisstream_shutdown") is None
    assert registry.async_get_issue(DOMAIN, "aisstream_ended") is not None
    data = coordinator._build_snapshot()
    assert data.aisstream_status == "ended"
    assert data.sources[SOURCE_AISSTREAM]["state"] == "ended"
    assert data.source_notice == "aisstream_ended"


async def test_no_aisstream_warning_with_replacement(
    hass: HomeAssistant, make_streams: Callable[..., AisTankerCoordinator]
) -> None:
    """With a Pelyr key there is no shutdown warning; a connected replacement hides the hint."""
    registry = ir.async_get(hass)
    coordinator = make_streams(aisstream_api_key=STREAM_KEY, pelyr_api_key=PELYR_KEY)
    coordinator._update_repairs()
    assert registry.async_get_issue(DOMAIN, "aisstream_shutdown") is None
    assert coordinator._build_snapshot().source_notice is None

    aisstream = coordinator.sources[SOURCE_AISSTREAM]
    aisstream.clock = lambda: AISSTREAM_END_TIMESTAMP + 60
    aisstream.check_end()
    coordinator.sources[SOURCE_PELYR].state = STREAM_STATE_CONNECTED
    assert coordinator._build_snapshot().source_notice is None


async def test_repair_for_rejected_key(
    hass: HomeAssistant, make_streams: Callable[..., AisTankerCoordinator]
) -> None:
    """A rejected key raises an error issue that disappears after recovery."""
    registry = ir.async_get(hass)
    coordinator = make_streams(openwaters_token=WATERS_TOKEN)
    source = coordinator.sources[SOURCE_OPENWATERS]
    source._set_failed(FAILURE_AUTH, "server error: Api Key Is Not Valid")
    issue = registry.async_get_issue(DOMAIN, "stream_failed_open_waters")
    assert issue is not None
    assert issue.translation_key == "stream_auth_failed"
    assert issue.translation_placeholders == {"source": "Open Waters"}
    assert coordinator._build_snapshot().source_notice == "stream_error"

    source._set_connected()
    assert registry.async_get_issue(DOMAIN, "stream_failed_open_waters") is None


async def test_status_in_snapshot_and_diagnostics(
    hass: HomeAssistant, make_streams: Callable[..., AisTankerCoordinator]
) -> None:
    """Status per source is published; diagnostics hide keys and leave Pelyr data out."""
    coordinator = make_streams(
        pelyr_api_key=PELYR_KEY, openwaters_token=WATERS_TOKEN, aisstream_api_key=STREAM_KEY
    )
    now = time.time()
    pelyr(coordinator, static_message(563000105), now)
    pelyr(coordinator, position_message(563000105, 1.1, 103.1), now)
    waters(coordinator, static_message(563000106), now)
    waters(coordinator, position_message(563000106, 1.2, 103.2), now)
    coordinator.data = coordinator._build_snapshot()
    assert set(coordinator.data.sources) == {SOURCE_PELYR, SOURCE_OPENWATERS, SOURCE_AISSTREAM}
    assert coordinator.data.sources[SOURCE_PELYR]["state"] == "connecting"

    diagnostics = await async_get_config_entry_diagnostics(hass, coordinator.config_entry)
    text = json.dumps(diagnostics, default=str)
    for secret in (PELYR_KEY, WATERS_TOKEN, STREAM_KEY):
        assert secret not in text
    assert diagnostics["options"][CONF_PELYR_API_KEY] == "**REDACTED**"
    assert diagnostics["options"][CONF_OPENWATERS_TOKEN] == "**REDACTED**"
    samples = diagnostics["data"]["vessel_sample"]
    assert [vessel["mmsi"] for vessel in samples] == [563000106]
    assert diagnostics["data"]["counts"]["pelyr"] == 1


async def test_failed_source_state_is_error(make_streams: Callable[..., AisTankerCoordinator]) -> None:
    """The status sensor values come from the source state."""
    coordinator = make_streams(pelyr_api_key=PELYR_KEY)
    coordinator.sources[SOURCE_PELYR]._set_failed(FAILURE_AUTH, "key rejected (HTTP 401)")
    data = coordinator._build_snapshot()
    assert data.sources[SOURCE_PELYR]["state"] == STREAM_STATE_ERROR
    assert data.sources[SOURCE_PELYR]["detail"] == "key rejected (HTTP 401)"
    assert data.sources[SOURCE_OPENWATERS]["state"] == "disabled"


@pytest.mark.parametrize(
    ("overrides", "errors"),
    [
        ({CONF_PELYR_API_KEY: "pk_abc", "enable_mqtt": False}, {}),
        ({CONF_OPENWATERS_TOKEN: "ak1.abc", "enable_mqtt": False}, {}),
        ({CONF_PELYR_API_KEY: "abc"}, {CONF_PELYR_API_KEY: "invalid_pelyr_key"}),
        ({CONF_PELYR_API_KEY: "pk_a b"}, {CONF_PELYR_API_KEY: "invalid_key"}),
        ({CONF_OPENWATERS_TOKEN: "ak1 x"}, {CONF_OPENWATERS_TOKEN: "invalid_key"}),
        ({"enable_mqtt": False}, {"base": "no_source"}),
    ],
)
def test_options_validation(overrides: dict[str, Any], errors: dict[str, str]) -> None:
    """New key fields are validated and count as a source."""
    user_input = {**DEFAULT_OPTIONS, **overrides}
    cleaned, result = _validate_input(user_input)
    assert result == errors
    assert cleaned[CONF_PELYR_API_KEY] == str(user_input[CONF_PELYR_API_KEY]).strip()


async def test_setup_creates_status_sensors(hass: HomeAssistant, mock_clientsession: Any) -> None:
    """Setting up the entry adds one status sensor per stream source."""
    hass.config.components.add("http")
    hass.config.components.add("frontend")
    entry = make_entry(enable_mqtt=False, pelyr_api_key=PELYR_KEY, openwaters_token=WATERS_TOKEN)
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ais_tanker.async_setup", return_value=True),
        patch("custom_components.ais_tanker.streams.StreamSource.start") as start,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert start.call_count == 3
    assert hass.states.get("sensor.ais_tanker_pelyr_status").state == "connecting"
    assert hass.states.get("sensor.ais_tanker_open_waters_status").state == "connecting"
    assert hass.states.get("sensor.ais_tanker_aisstream_status").state == "disabled"
    overview = hass.states.get("sensor.ais_tanker_overview")
    assert overview.attributes["sources"][SOURCE_PELYR]["state"] == "connecting"
    assert PELYR_KEY not in json.dumps(dict(overview.attributes), default=str)
    assert await hass.config_entries.async_unload(entry.entry_id)
