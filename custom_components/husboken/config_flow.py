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
from .const import (
    CONF_AUTOMATION, CONF_EXTRA_SENSORS, CONF_SENSOR, DEFAULT_URL, DOMAIN,
    MAX_EXTRA_SENSORS, CONF_SHARED_CONTROLS, CONF_SHARED_READINGS,
)

from .point_exchange import entity_options

NO_AUTOMATION = "none"
NO_TEMPERATURE = "none"


def dropdown(choices: dict[str, str], *, multiple: bool = False) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[
                {"value": value, "label": label}
                for value, label in sorted(choices.items(), key=lambda item: item[1].casefold())
            ],
            mode=selector.SelectSelectorMode.DROPDOWN,
            multiple=multiple,
        )
    )


class SourceSteps:
    """Shared device and entity steps for setup and later changes."""

    _device: str
    _saved_sources: dict[str, Any] | None = None

    def source_field(self, key: str, choices: dict[str, str], fallback=vol.UNDEFINED):
        saved = (self._saved_sources or {}).get(key)
        default = saved if saved in choices else fallback
        return vol.Required(key, default=default)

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
        choices = {NO_TEMPERATURE: "—"}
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
            data_schema=vol.Schema({self.source_field(CONF_DEVICE, choices): dropdown(choices)}),
            errors=errors,
        )

    async def async_step_entities(self, user_input: dict[str, Any] | None = None):
        devices = self.temperature_devices()
        sensors = devices.get(self._device, {NO_TEMPERATURE: "—"})
        readings, controls = entity_options(self.hass)
        registry = dr.async_get(self.hass)
        extra_choices = {}
        for device_id, entities in devices.items():
            device = registry.async_get(device_id)
            if device:
                device_name = device.name_by_user or device.name or device_id
                extra_choices.update({
                    entity_id: f"{device_name} · {label}"
                    for entity_id, label in entities.items()
                })
        automations = {NO_AUTOMATION: "—"}
        automations.update({
            state.entity_id: f"{state.name} ({state.entity_id})"
            for state in self.hass.states.async_all("automation")
        })
        errors = {}
        if user_input is not None:
            sensor = user_input[CONF_SENSOR]
            extras = user_input.get(CONF_EXTRA_SENSORS, [])
            automation = user_input[CONF_AUTOMATION]
            shared_readings = user_input.get(CONF_SHARED_READINGS, [])
            shared_controls = user_input.get(CONF_SHARED_CONTROLS, [])
            if (len(set(shared_readings) | set(shared_controls) | set(extras) | {sensor}) > 200
                or not set(shared_readings) <= readings.keys() or not set(shared_controls) <= controls.keys()):
                errors["base"] = "invalid_selection"
            elif len(extras) > MAX_EXTRA_SENSORS:
                errors[CONF_EXTRA_SENSORS] = "too_many_sensors"
            elif sensor in extras or len(set(extras)) != len(extras):
                errors[CONF_EXTRA_SENSORS] = "duplicate_sensor"
            elif sensor in sensors and all(extra in extra_choices for extra in extras) and automation in automations:
                return self.finish_sources({
                    CONF_DEVICE: self._device,
                    CONF_SENSOR: sensor,
                    CONF_EXTRA_SENSORS: extras,
                    CONF_AUTOMATION: automation,
                    CONF_SHARED_READINGS: shared_readings,
                    CONF_SHARED_CONTROLS: shared_controls,
                })
            else:
                errors["base"] = "invalid_selection"
        saved_extras = (self._saved_sources or {}).get(CONF_EXTRA_SENSORS, [])
        return self.async_show_form(
            step_id="entities",
            data_schema=vol.Schema({
                self.source_field(CONF_SENSOR, sensors): dropdown(sensors),
                vol.Optional(
                    CONF_EXTRA_SENSORS,
                    default=[sensor for sensor in saved_extras if sensor in extra_choices],
                ): dropdown(extra_choices, multiple=True),
                self.source_field(CONF_AUTOMATION, automations, NO_AUTOMATION): dropdown(automations),
                vol.Optional(CONF_SHARED_READINGS, default=[
                    key for key in (self._saved_sources or {}).get(CONF_SHARED_READINGS, []) if key in readings
                ]): dropdown(readings, multiple=True),
                vol.Optional(CONF_SHARED_CONTROLS, default=[
                    key for key in (self._saved_sources or {}).get(CONF_SHARED_CONTROLS, []) if key in controls
                ]): dropdown(controls, multiple=True),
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
        self._saved_sources = {**self.config_entry.data, **self.config_entry.options}
        return await self.async_step_device(user_input)

    def finish_sources(self, sources: dict):
        return self.async_create_entry(title="", data=sources)
