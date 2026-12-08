"""Configure credentials and explicitly choose the shared entities."""

import hashlib
import re
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_API_TOKEN, CONF_DEVICE, CONF_URL
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import ExchangeError, HusbokenClient, valid_url
from .const import CONF_AUTOMATION, CONF_SENSOR, DEFAULT_URL, DOMAIN

NO_AUTOMATION = "none"


def dropdown(choices: dict[str, str]) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[
                {"value": value, "label": label}
                for value, label in sorted(choices.items(), key=lambda item: item[1].casefold())
            ],
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


class SourceSteps:
    """Shared device and entity steps for setup and later changes."""

    _device: str

    def temperature_devices(self) -> dict[str, dict[str, str]]:
        devices: dict[str, dict[str, str]] = {}
        for entry in er.async_get(self.hass).entities.values():
            if entry.disabled_by or not entry.device_id:
                continue
            state = self.hass.states.get(entry.entity_id)
            if (
                entry.domain == "sensor"
                and state is not None
                and state.attributes.get("device_class") == "temperature"
            ):
                devices.setdefault(entry.device_id, {})[entry.entity_id] = (
                    f"{state.name} ({entry.entity_id})"
                )
        return devices

    async def async_step_device(self, user_input: dict[str, Any] | None = None):
        registry = dr.async_get(self.hass)
        choices = {}
        for device_id in self.temperature_devices():
            device = registry.async_get(device_id)
            if device:
                choices[device_id] = device.name_by_user or device.name or device_id
        errors = {}
        if user_input is not None:
            if user_input[CONF_DEVICE] in choices:
                self._device = user_input[CONF_DEVICE]
                return await self.async_step_entities()
            errors["base"] = "invalid_selection"
        if not choices:
            errors["base"] = "no_temperature_devices"
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema({vol.Required(CONF_DEVICE): dropdown(choices)}),
            errors=errors,
        )

    async def async_step_entities(self, user_input: dict[str, Any] | None = None):
        sensors = self.temperature_devices().get(self._device, {})
        automations = {NO_AUTOMATION: "—"}
        automations.update({
            state.entity_id: f"{state.name} ({state.entity_id})"
            for state in self.hass.states.async_all("automation")
        })
        errors = {}
        if user_input is not None:
            sensor = user_input[CONF_SENSOR]
            automation = user_input[CONF_AUTOMATION]
            if sensor in sensors and automation in automations:
                return self.finish_sources({
                    CONF_DEVICE: self._device,
                    CONF_SENSOR: sensor,
                    CONF_AUTOMATION: automation,
                })
            errors["base"] = "invalid_selection"
        return self.async_show_form(
            step_id="entities",
            data_schema=vol.Schema({
                vol.Required(CONF_SENSOR): dropdown(sensors),
                vol.Required(CONF_AUTOMATION, default=NO_AUTOMATION): dropdown(automations),
            }),
            errors=errors,
        )


class HusbokenConfigFlow(SourceSteps, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        errors = {}
        if user_input is not None:
            url = user_input[CONF_URL].strip()
            token = user_input[CONF_API_TOKEN].strip().removeprefix("Bearer ")
            if not valid_url(url):
                errors[CONF_URL] = "invalid_url"
            elif not re.fullmatch(r"[a-f0-9]{64}", token):
                errors[CONF_API_TOKEN] = "invalid_auth"
            else:
                client = HusbokenClient(async_get_clientsession(self.hass), url, token)
                try:
                    # The receiver checks the key before validating the reading.
                    result = await client.exchange(
                        {"operation": "validate"}, expected_http=422
                    )
                except ExchangeError as error:
                    errors["base"] = "invalid_auth" if error.status == 401 else "cannot_connect"
                else:
                    if result.get("status") == "invalid_entity_id":
                        await self.async_set_unique_id(hashlib.sha256(token.encode()).hexdigest())
                        self._abort_if_unique_id_configured()
                        self._connection = {CONF_URL: url, CONF_API_TOKEN: token}
                        return await self.async_step_device()
                    errors["base"] = "cannot_connect"
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_URL, default=DEFAULT_URL): selector.TextSelector(),
                vol.Required(CONF_API_TOKEN): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }),
            errors=errors,
        )

    def finish_sources(self, sources: dict):
        return self.async_create_entry(title="Husboken", data={**self._connection, **sources})

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return HusbokenOptionsFlow()


class HusbokenOptionsFlow(SourceSteps, config_entries.OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        return await self.async_step_device(user_input)

    def finish_sources(self, sources: dict):
        return self.async_create_entry(title="", data=sources)
