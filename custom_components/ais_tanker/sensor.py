"""Sensor platform for the AIS Tanker Tracker integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    MAX_OVERVIEW_VESSELS,
    SOURCE_AISSTREAM,
    SOURCE_OPENWATERS,
    SOURCE_PELYR,
    STREAM_STATES,
    STREAM_STATE_DISABLED,
)
from .coordinator import (
    AisTankerConfigEntry,
    AisTankerCoordinator,
    AisTankerData,
    service_device_info,
)

UNIT_VESSELS = "vessels"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AisTankerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            AisTankerOverviewSensor(coordinator, entry),
            AisTankerLocalCountSensor(coordinator, entry),
            AisTankerGlobalCountSensor(coordinator, entry),
            AisTankerSourceStatusSensor(coordinator, entry, SOURCE_PELYR),
            AisTankerSourceStatusSensor(coordinator, entry, SOURCE_OPENWATERS),
            AisTankerSourceStatusSensor(coordinator, entry, SOURCE_AISSTREAM),
        ]
    )


class AisTankerBaseSensor(CoordinatorEntity[AisTankerCoordinator], SensorEntity):
    """Common base for all AIS tanker sensors."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UNIT_VESSELS

    def __init__(
        self,
        coordinator: AisTankerCoordinator,
        entry: AisTankerConfigEntry,
        key: str,
        object_id: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self.entity_id = f"sensor.{object_id}"
        self._attr_device_info = service_device_info(entry.entry_id)
        self._update_from_data()

    @property
    def _data(self) -> AisTankerData:
        """Return the current snapshot (never None)."""
        return self.coordinator.data if self.coordinator.data is not None else AisTankerData()

    @callback
    def _update_from_data(self) -> None:
        """Update entity attributes from the coordinator data."""
        raise NotImplementedError

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_from_data()
        super()._handle_coordinator_update()


class AisTankerOverviewSensor(AisTankerBaseSensor):
    """Central hub sensor, data source for the Lovelace card."""

    _attr_icon = "mdi:radar"
    _unrecorded_attributes = frozenset(
        {
            "vessels",
            "other_vessels",
            "other_vessels_count",
            "mqtt_messages_total",
            "mqtt_last_message",
            "aisstream_messages_total",
            "aisstream_last_message",
            "sources",
            "attributions",
            "watchlist_vessels",
        }
    )

    def __init__(self, coordinator: AisTankerCoordinator, entry: AisTankerConfigEntry) -> None:
        """Initialize the overview sensor."""
        super().__init__(coordinator, entry, "overview", "ais_tanker_overview")

    @callback
    def _update_from_data(self) -> None:
        """Update state and attributes."""
        data = self._data
        total = len(data.vessels)
        self._attr_native_value = total
        attributes: dict[str, Any] = {
            "local_sdr_count": data.local_count,
            "aisstream_count": data.aisstream_count,
            "pelyr_count": data.pelyr_count,
            "open_waters_count": data.openwaters_count,
            "aishub_count": data.aishub_count,
            "demo_count": data.demo_count,
            "pending_unclassified": data.pending_count,
            "last_aishub_sync": data.last_aishub_sync,
            "aishub_status": data.aishub_status,
            "aishub_last_zone": data.aishub_last_zone,
            "aishub_zones": data.aishub_zones,
            "mqtt_enabled": data.mqtt_enabled,
            "mqtt_topic": data.mqtt_topic,
            "mqtt_messages_total": data.mqtt_messages_total,
            "mqtt_last_message": data.mqtt_last_message,
            "aisstream_status": data.aisstream_status,
            "aisstream_messages_total": data.aisstream_messages_total,
            "aisstream_last_message": data.aisstream_last_message,
            # Stream sources (Pelyr, Open Waters, aisstream.io): state per source
            "sources": data.sources,
            "source_notice": data.source_notice,
            # Credits for the data on the map, shown by the card
            "attributions": data.attributions,
            "vessels_total": total,
            "vessels_truncated": total > MAX_OVERVIEW_VESSELS,
            "vessels": data.vessels[:MAX_OVERVIEW_VESSELS],
            # Non tanker ships heard by the local SDR, for the card's optional layer
            "other_vessels_count": data.other_count,
            "other_vessels": data.other_vessels,
            # Watchlist ships heard within the stale timeout (any type, no distance)
            "watchlist_size": data.watchlist_size,
            "watchlist_count": len(data.watchlist_vessels),
            "watchlist_vessels": data.watchlist_vessels,
        }
        self._attr_extra_state_attributes = attributes


class AisTankerLocalCountSensor(AisTankerBaseSensor):
    """Number of tankers received via the local SDR."""

    _attr_icon = "mdi:antenna"

    def __init__(self, coordinator: AisTankerCoordinator, entry: AisTankerConfigEntry) -> None:
        """Initialize the local count sensor."""
        super().__init__(coordinator, entry, "local_count", "ais_tanker_local_count")

    @callback
    def _update_from_data(self) -> None:
        """Update state."""
        data = self._data
        self._attr_native_value = data.local_count
        self._attr_extra_state_attributes = {"mqtt_topic": data.mqtt_topic}


class AisTankerGlobalCountSensor(AisTankerBaseSensor):
    """Number of tankers received via the global networks (streams + AISHub)."""

    _attr_icon = "mdi:earth"

    def __init__(self, coordinator: AisTankerCoordinator, entry: AisTankerConfigEntry) -> None:
        """Initialize the global count sensor."""
        super().__init__(coordinator, entry, "global_count", "ais_tanker_global_count")

    @callback
    def _update_from_data(self) -> None:
        """Update state."""
        data = self._data
        self._attr_native_value = data.stream_count
        self._attr_extra_state_attributes = {
            "pelyr_count": data.pelyr_count,
            "open_waters_count": data.openwaters_count,
            "aisstream_count": data.aisstream_count,
            "aisstream_status": data.aisstream_status,
            "aishub_count": data.aishub_count,
            "aishub_status": data.aishub_status,
        }


class AisTankerSourceStatusSensor(CoordinatorEntity[AisTankerCoordinator], SensorEntity):
    """Connection state of one stream source (connected / ended / error ...)."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = list(STREAM_STATES)
    _unrecorded_attributes = frozenset({"messages_total", "last_message", "static_mmsi"})

    def __init__(
        self,
        coordinator: AisTankerCoordinator,
        entry: AisTankerConfigEntry,
        source: str,
    ) -> None:
        """Initialize the status sensor."""
        super().__init__(coordinator)
        self._source = source
        key = f"{source}_status"
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self.entity_id = f"sensor.ais_tanker_{key}"
        self._attr_device_info = service_device_info(entry.entry_id)
        self._attr_icon = "mdi:access-point-network"
        self._update_from_data()

    @callback
    def _update_from_data(self) -> None:
        """Update state and attributes."""
        data = self.coordinator.data if self.coordinator.data is not None else AisTankerData()
        status: dict[str, Any] = dict(data.sources.get(self._source) or {})
        if not status:
            source = self.coordinator.sources.get(self._source)
            status = source.as_dict() if source is not None else {}
        state = status.pop("state", STREAM_STATE_DISABLED)
        self._attr_native_value = state if state in STREAM_STATES else STREAM_STATE_DISABLED
        status.pop("name", None)
        self._attr_extra_state_attributes = status

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_from_data()
        super()._handle_coordinator_update()
