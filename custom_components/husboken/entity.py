"""Shared service device for Husboken's status and controls."""

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HusbokenCoordinator


class HusbokenEntity(CoordinatorEntity[HusbokenCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, entry, key: str) -> None:
        super().__init__(entry.runtime_data)
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = self.coordinator.device

    @property
    def available(self) -> bool:
        """Keep status and retry controls visible when the connection fails."""
        return True
