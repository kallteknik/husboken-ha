from datetime import datetime
from urllib.parse import urlencode

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.restore_state import RestoreEntity

from .const import CONF_SHARED_READINGS, DOMAIN

from .entity import HusbokenEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    options = {**entry.data, **entry.options}
    sources = sorted(
        (set(options.get(CONF_SHARED_READINGS, ())) | set(entry.runtime_data.sources))
        - {"none"}
    )
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_sent_"
    for registered in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            registered.platform == DOMAIN
            and registered.unique_id.startswith(prefix)
            and registered.unique_id.removeprefix(prefix) not in sources
        ):
            registry.async_remove(registered.entity_id)
    transfer_sensors = (
        [LastTransfer(entry, "last_original_transfer"), TransferError(entry, "last_original_error")]
        if entry.runtime_data.original_transfer is not None else []
    )
    async_add_entities([
        *transfer_sensors,
        LastContact(entry, "last_contact"), LastError(entry, "last_error"),
        PointOverview(entry, "point_overview"),
        *(SentReading(entry, source) for source in sources),
    ])


class LastContact(HusbokenEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self):
        return self.coordinator.last_contact


class LastError(HusbokenEntity, SensorEntity):
    @property
    def native_value(self):
        return self.coordinator.last_error


class LastTransfer(HusbokenEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self):
        value = self.coordinator.original_transfer.state.get("last_success")
        return datetime.fromisoformat(value) if value else None

    @property
    def extra_state_attributes(self):
        return {"filename": self.coordinator.original_transfer.state.get("last_filename")}


class TransferError(HusbokenEntity, SensorEntity):
    @property
    def native_value(self):
        return self.coordinator.original_transfer.state.get("last_error")

    @property
    def extra_state_attributes(self):
        return {"time": self.coordinator.original_transfer.state.get("last_error_at")}


class PointOverview(HusbokenEntity, SensorEntity):
    @property
    def native_value(self):
        points = self.coordinator.points.point_statuses
        if points is None:
            return None
        return sum(point["status"] == "connected" for point in points)

    @property
    def extra_state_attributes(self):
        points = self.coordinator.points.point_statuses
        return {"points": points} if points is not None else None


class SentReading(HusbokenEntity, SensorEntity, RestoreEntity):
    """Last reading sent successfully through this Husboken connection."""

    def __init__(self, entry, source: str) -> None:
        super().__init__(entry, f"sent_{source}")
        self._attr_translation_key = None
        self._source = source
        original = self.coordinator.hass.states.get(source)
        self._attr_name = original.name if original else source
        self._restored_reading = {}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        previous = await self.async_get_last_state()
        if previous is not None:
            self._restored_reading = previous.attributes.get("last_sent_reading", {})

    @property
    def reading(self):
        return self.coordinator.points.sent_readings.get(self._source, self._restored_reading)

    @property
    def native_value(self):
        value = self.reading.get("value")
        return str(value).lower() if isinstance(value, bool) else value

    @property
    def native_unit_of_measurement(self):
        return self.reading.get("unit") or None

    @property
    def extra_state_attributes(self):
        return {
            "source_entity_id": self._source,
            "source_link": "?" + urlencode({"more-info-entity-id": self._source}),
            "sharing_paused": self._source in self.coordinator.points.paused_readings,
            "last_sent_reading": self.reading,
        }
