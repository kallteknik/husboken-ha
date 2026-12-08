from homeassistant.components.sensor import SensorDeviceClass, SensorEntity

from .entity import HusbokenEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([
        LastContact(entry, "last_contact"), LastError(entry, "last_error"),
        PointOverview(entry, "point_overview"),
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
