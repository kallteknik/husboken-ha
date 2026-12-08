from homeassistant.components.sensor import SensorDeviceClass, SensorEntity

from .entity import HusbokenEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([LastContact(entry, "last_contact"), LastError(entry, "last_error")])


class LastContact(HusbokenEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self):
        return self.coordinator.last_contact


class LastError(HusbokenEntity, SensorEntity):
    @property
    def native_value(self):
        return self.coordinator.last_error
