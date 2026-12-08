from homeassistant.components.button import ButtonEntity

from .entity import HusbokenEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([SyncButton(entry, "sync_now")])


class SyncButton(HusbokenEntity, ButtonEntity):
    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()
