from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import HusbokenEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([ConnectionStatus(entry, "connection")])


class ConnectionStatus(HusbokenEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_contact is not None and self.coordinator.last_update_success
