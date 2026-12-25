"""Husboken Home Assistant integration."""

import math
import re
from datetime import timedelta
from logging import getLogger

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_TOKEN, CONF_URL, Platform, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt

from .client import ExchangeError, HusbokenClient
from .const import (
    CONF_ACTIVE_CONTROLS, CONF_ACTIVE_READINGS, CONF_AUTOMATION, CONF_EXTRA_SENSORS, CONF_SENSOR,
    CONF_SHARED_CONTROLS, CONF_SHARED_READINGS, CONF_TRANSFER_ORIGINALS, CONF_TRANSFER_PATH,
    DEFAULT_TRANSFER_PATH, DEFAULT_URL, DOMAIN,
)
from .original_transfer import OriginalTransfer
from .point_exchange import PointExchange

PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.BINARY_SENSOR]
LOGGER = getLogger(__name__)


class HusbokenCoordinator(DataUpdateCoordinator[None]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass, LOGGER, config_entry=entry, name=DOMAIN,
            update_interval=timedelta(seconds=30),
        )
        options = {**entry.data, **entry.options}
        self.client = HusbokenClient(
            async_get_clientsession(hass), options[CONF_URL], options[CONF_API_TOKEN]
        )
        self.sources = tuple(dict.fromkeys(
            [options.get(CONF_SENSOR, "none"), *options.get(CONF_EXTRA_SENSORS, [])]
        ))
        control_ids = options.get(CONF_ACTIVE_CONTROLS, options.get(CONF_SHARED_CONTROLS, []))
        read_ids = options.get(
            CONF_ACTIVE_READINGS,
            [*self.sources, *options.get(CONF_SHARED_READINGS, []), *control_ids],
        )
        if CONF_ACTIVE_READINGS in options:
            self.sources = tuple(source for source in self.sources if source in read_ids)
        self.automation = options.get(CONF_AUTOMATION, "none")
        self.points = PointExchange(
            hass, read_ids, control_ids, self._exchange,
            paused_readings=set(options.get(CONF_SHARED_READINGS, ())) - set(read_ids),
            paused_controls=set(options.get(CONF_SHARED_CONTROLS, ())) - set(control_ids),
        )
        self.original_transfer = (
            OriginalTransfer(
                hass, entry, self.client, options[CONF_URL], options[CONF_API_TOKEN],
                options.get(CONF_TRANSFER_PATH, DEFAULT_TRANSFER_PATH), self.async_update_listeners,
            )
            if options.get(CONF_TRANSFER_ORIGINALS) else None
        )
        self.last_contact = None
        self.last_error = None
        self._pending_ack = None
        self._last_readings = {}
        self.device = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Husboken",
            manufacturer="Husboken",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def _exchange(self, payload: dict) -> dict:
        result = await self.client.exchange(payload)
        self.last_contact = dt.utcnow()
        return result

    async def _send_reading(self, source: str) -> None:
        state = self.hass.states.get(source)
        if state is None or state.attributes.get("device_class") != "temperature":
            raise ExchangeError("Temperature sensor missing or unavailable")
        unit = state.attributes.get("unit_of_measurement")
        try:
            value = float(state.state)
        except ValueError:
            raise ExchangeError("Temperature sensor has no numeric value") from None
        if not math.isfinite(value) or not isinstance(unit, str) or not unit.strip():
            raise ExchangeError("Temperature value or unit is invalid")
        reading = (value, unit, state.last_updated)
        if reading == self._last_readings.get(source):
            return
        result = await self._exchange({
            "entity_id": source,
            "value": value,
            "unit": unit,
            "measured_at": state.last_updated.isoformat(),
        })
        if result.get("status") not in {"accepted", "unchanged", "ignored_older"}:
            raise ExchangeError("Husboken did not accept the reading")
        self._last_readings[source] = reading
        self.points.sent_readings[source] = {
            "value": value, "unit": unit, "measured_at": state.last_updated.isoformat(),
        }

    async def _acknowledge(self) -> None:
        if self._pending_ack is None:
            return
        request_id, expires = self._pending_ack
        if expires <= dt.utcnow():
            self._pending_ack = None
            raise ExchangeError("Test notification acknowledgment expired")
        try:
            result = await self._exchange({
                "operation": "ack_notification", "id": request_id, "result": "shown"
            })
        except ExchangeError as error:
            if error.status in {409, 422}:
                self._pending_ack = None
            raise
        if result.get("status") != "acknowledged" or result.get("id") != request_id:
            raise ExchangeError("Husboken did not confirm the acknowledgment")
        self._pending_ack = None

    async def _poll(self) -> None:
        await self._acknowledge()
        result = await self._exchange({"operation": "poll_notification"})
        if result.get("status") != "ok":
            raise ExchangeError("Husboken returned an unexpected poll response")
        request = result.get("request")
        if request is None:
            return
        if not isinstance(request, dict) or request.get("type") != "test_notification":
            raise ExchangeError("Husboken returned an unsupported action")
        request_id = request.get("id")
        expiry = request.get("expires_at")
        expires = dt.parse_datetime(expiry) if isinstance(expiry, str) else None
        if (
            not isinstance(request_id, str)
            or not re.fullmatch(r"[a-f0-9]{32}", request_id)
            or expires is None
            or expires.tzinfo is None
            or expires <= dt.utcnow()
        ):
            raise ExchangeError("Husboken returned an invalid or expired request")
        await self.hass.services.async_call(
            "persistent_notification", "create",
            {
                "title": "Test från Husboken",
                "message": "Home Assistant har tagit emot testnotisen från Husboken.",
                "notification_id": f"husboken_test_{request_id}",
            },
            blocking=True,
        )
        self._pending_ack = (request_id, expires)
        try:
            if self.automation != "none":
                automation = self.hass.states.get(self.automation)
                if automation is None or automation.state != STATE_ON:
                    raise ExchangeError("Selected test automation is disabled or missing")
                await self.hass.services.async_call(
                    "automation", "trigger",
                    {"entity_id": self.automation, "skip_condition": False},
                    blocking=False,
                )
        finally:
            # The server acknowledges the built-in notification, not automation completion.
            await self._acknowledge()

    async def _async_update_data(self) -> None:
        self.last_error = None
        try:
            await self._poll()
            if await self.points.sync():
                return
        except (ExchangeError, HomeAssistantError) as error:
            self.last_error = str(error) if isinstance(error, ExchangeError) else "HA action failed"
            raise UpdateFailed(self.last_error) from None
        reading_errors = []
        for source in self.sources:
            if source == "none":
                continue
            try:
                await self._send_reading(source)
            except ExchangeError as error:
                reading_errors.append(f"{source}: {error}")
        if reading_errors:
            self.last_error = " | ".join(reading_errors)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Preserve the read permission that old numeric controls implied."""
    if entry.version == 2:
        return True
    if entry.version != 1:
        return False

    current = {**entry.data, **entry.options}
    shared_readings = set(current.get(CONF_SHARED_READINGS, ()))
    active_readings = set(current.get(CONF_ACTIVE_READINGS, shared_readings))
    controls = current.get(CONF_ACTIVE_CONTROLS, current.get(CONF_SHARED_CONTROLS, ()))
    implicit = {
        source for source in controls
        if source.split(".", 1)[0] in ("number", "input_number", "climate") and source not in shared_readings
    }
    options = {
        **entry.options,
        CONF_SHARED_READINGS: sorted(shared_readings | implicit),
        CONF_ACTIVE_READINGS: sorted(active_readings | implicit),
    }
    hass.config_entries.async_update_entry(entry, options=options, version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    old_url = "https://hb.kallteknik.se/ha-sensor.php"
    updates = {
        field: {**values, CONF_URL: DEFAULT_URL}
        for field, values in (("data", entry.data), ("options", entry.options))
        if values.get(CONF_URL) == old_url
    }
    if updates:
        hass.config_entries.async_update_entry(entry, **updates)
    entry.runtime_data = HusbokenCoordinator(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    transfer = entry.runtime_data.original_transfer
    if transfer is not None:
        await transfer.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    transfer = entry.runtime_data.original_transfer
    if unloaded and transfer is not None:
        await transfer.stop()
    return unloaded
