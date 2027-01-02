"""Sensor platform for the AIS Tanker Tracker integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import time
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfLength
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    MAX_OVERVIEW_VESSELS,
    OVERVIEW_MIN_WRITE_SECONDS,
    RECEIVER_MIN_WRITE_SECONDS,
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
from .receiver import Contact, ReceiverStats

UNIT_VESSELS = "vessels"
UNIT_MESSAGES = "messages"


@dataclass(frozen=True, kw_only=True)
class ReceiverSensorDescription(SensorEntityDescription):
    """Sensor of the local receiver: a counter or the distance of a far ship."""

    count: Callable[[ReceiverStats], int] | None = None
    contact: Callable[[ReceiverStats], Contact | None] | None = None


RECEIVER_SENSORS: tuple[ReceiverSensorDescription, ...] = (
    ReceiverSensorDescription(
        key="receiver_messages_today",
        icon="mdi:message-processing-outline",
        native_unit_of_measurement=UNIT_MESSAGES,
        state_class=SensorStateClass.TOTAL_INCREASING,
        count=lambda stats: stats.messages_today,
    ),
    ReceiverSensorDescription(
        key="receiver_vessels_today",
        icon="mdi:ferry",
        native_unit_of_measurement=UNIT_VESSELS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        count=lambda stats: stats.vessels_today,
    ),
    ReceiverSensorDescription(
        key="receiver_farthest_today",
        icon="mdi:map-marker-distance",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        contact=lambda stats: stats.farthest_today,
    ),
    ReceiverSensorDescription(
        key="receiver_record_range",
        icon="mdi:trophy-outline",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        contact=lambda stats: stats.record,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AisTankerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        AisTankerOverviewSensor(coordinator, entry),
        AisTankerLocalCountSensor(coordinator, entry),
        AisTankerGlobalCountSensor(coordinator, entry),
        AisTankerSourceStatusSensor(coordinator, entry, SOURCE_PELYR),
        AisTankerSourceStatusSensor(coordinator, entry, SOURCE_OPENWATERS),
        AisTankerSourceStatusSensor(coordinator, entry, SOURCE_AISSTREAM),
    ]
    if coordinator.receiver_enabled:
        entities.extend(
            AisTankerReceiverSensor(coordinator, entry, description)
            for description in RECEIVER_SENSORS
        )
    else:
        registry = er.async_get(hass)
        for description in RECEIVER_SENSORS:
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{entry.entry_id}_{description.key}"
            )
            if entity_id is not None:
                registry.async_remove(entity_id)
    async_add_entities(entities)


class ThrottledSensor(CoordinatorEntity[AisTankerCoordinator], SensorEntity):
    """Sensor that writes its state at most once per _min_write_seconds.

    The coordinator updates at least every 15 seconds, so a skipped change is
    written soon after the time is over.
    """

    _min_write_seconds: float = 0
    _last_write: float | None = None
    _last_available: bool = True

    @callback
    def _update_from_data(self) -> None:
        """Update entity attributes from the coordinator data."""
        raise NotImplementedError

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        now = time.monotonic()
        available = self.available
        if (
            self._last_write is not None
            and available == self._last_available
            and now - self._last_write < self._min_write_seconds
        ):
            return
        self._last_write = now
        self._last_available = available
        self._update_from_data()
        super()._handle_coordinator_update()


class AisTankerBaseSensor(ThrottledSensor):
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


class AisTankerOverviewSensor(AisTankerBaseSensor):
    """Central hub sensor, data source for the Lovelace card."""

    _attr_icon = "mdi:radar"
    _min_write_seconds = OVERVIEW_MIN_WRITE_SECONDS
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


class AisTankerReceiverSensor(ThrottledSensor):
    """Statistics of the local receiver."""

    entity_description: ReceiverSensorDescription
    _attr_has_entity_name = True
    _min_write_seconds = RECEIVER_MIN_WRITE_SECONDS

    def __init__(
        self,
        coordinator: AisTankerCoordinator,
        entry: AisTankerConfigEntry,
        description: ReceiverSensorDescription,
    ) -> None:
        """Initialize the receiver sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_translation_key = description.key
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self.entity_id = f"sensor.ais_tanker_{description.key}"
        self._attr_device_info = service_device_info(entry.entry_id)
        self._update_from_data()

    @callback
    def _update_from_data(self) -> None:
        """Update state and attributes."""
        stats = self.coordinator.receiver
        description = self.entity_description
        if description.count is not None:
            self._attr_native_value = description.count(stats)
            return
        contact = description.contact(stats) if description.contact is not None else None
        self._attr_native_value = contact.km if contact is not None else None
        self._attr_extra_state_attributes = {
            "name": contact.name if contact is not None else None,
            "mmsi": contact.mmsi if contact is not None else None,
            "time": (
                dt_util.utc_from_timestamp(contact.ts).isoformat() if contact is not None else None
            ),
        }
