"""Configure credentials and explicitly choose the shared entities."""

import hashlib
import re
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_API_TOKEN, CONF_URL
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import ExchangeError, HusbokenClient, valid_url
from .const import (
    CONF_ACTIVE_CONTROLS, CONF_ACTIVE_READINGS, CONF_EXTRA_SENSORS, CONF_SENSOR,
    CONF_SHARED_CONTROLS, CONF_SHARED_READINGS, CONF_TRANSFER_ORIGINALS, CONF_TRANSFER_PATH,
    DEFAULT_TRANSFER_PATH, DEFAULT_URL, DOMAIN,
)
from .original_files import valid_destination
from .point_exchange import entity_options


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

    _saved_sources: dict[str, Any] | None = None

    async def async_step_entities(self, user_input: dict[str, Any] | None = None):
        readings, controls = entity_options(self.hass)
        saved = self._saved_sources or {}
        saved_readings = saved.get(CONF_SHARED_READINGS, [])
        if CONF_ACTIVE_READINGS not in saved:
            saved_readings = list(dict.fromkeys([
                *saved_readings, saved.get(CONF_SENSOR), *saved.get(CONF_EXTRA_SENSORS, []),
            ]))
        saved_controls = saved.get(CONF_SHARED_CONTROLS, [])
        for entity_id in saved_readings:
            if entity_id and entity_id != "none":
                readings.setdefault(entity_id, entity_id)
        for entity_id in saved_controls:
            controls.setdefault(entity_id, entity_id)

        errors = {}
        selected = user_input if user_input is not None else {
            CONF_SHARED_READINGS: [item for item in saved_readings if item in readings],
            CONF_SHARED_CONTROLS: saved_controls,
        }
        read_ids = selected.get(CONF_SHARED_READINGS, [])
        control_ids = selected.get(CONF_SHARED_CONTROLS, [])
        if user_input is not None:
            if not set(read_ids) <= readings.keys() or not set(control_ids) <= controls.keys():
                errors["base"] = "invalid_selection"
            else:
                self._chosen_readings = {key: readings[key] for key in read_ids}
                self._chosen_controls = {key: controls[key] for key in control_ids}
                if not read_ids and not control_ids:
                    return self.finish_sources({
                        CONF_SHARED_READINGS: [], CONF_SHARED_CONTROLS: [],
                        CONF_ACTIVE_READINGS: [], CONF_ACTIVE_CONTROLS: [],
                    })
                return await self.async_step_active()

        return self.async_show_form(
            step_id="entities",
            data_schema=vol.Schema({
                vol.Optional(CONF_SHARED_READINGS, default=read_ids): dropdown(readings, multiple=True),
                vol.Optional(CONF_SHARED_CONTROLS, default=control_ids): dropdown(controls, multiple=True),
            }),
            errors=errors,
        )

    async def async_step_active(self, user_input: dict[str, Any] | None = None):
        saved = self._saved_sources or {}
        errors = {}
        schema = {}
        active = {}
        for active_key, shared_key, choices in (
            (CONF_ACTIVE_READINGS, CONF_SHARED_READINGS, self._chosen_readings),
            (CONF_ACTIVE_CONTROLS, CONF_SHARED_CONTROLS, self._chosen_controls),
        ):
            previous = set(saved.get(shared_key, []))
            previously_active = set(saved.get(active_key, previous))
            default = [key for key in choices if key not in previous or key in previously_active]
            if choices:
                schema[vol.Optional(active_key, default=default)] = selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[{"value": key, "label": label} for key, label in choices.items()],
                        mode=selector.SelectSelectorMode.LIST,
                        multiple=True,
                    )
                )
            active[active_key] = (user_input or {}).get(active_key, [])
            if not set(active[active_key]) <= choices.keys():
                errors["base"] = "invalid_selection"
        if user_input is not None and not errors:
            return self.finish_sources({
                CONF_SHARED_READINGS: list(self._chosen_readings),
                CONF_SHARED_CONTROLS: list(self._chosen_controls),
                **active,
            })
        return self.async_show_form(step_id="active", data_schema=vol.Schema(schema), errors=errors)


class HusbokenConfigFlow(SourceSteps, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 2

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
                        return await self.async_step_entities()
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
        saved = self._saved_sources
        errors = {}
        enabled = saved.get(CONF_TRANSFER_ORIGINALS, False)
        path = saved.get(CONF_TRANSFER_PATH) or DEFAULT_TRANSFER_PATH
        if user_input is not None:
            enabled = user_input[CONF_TRANSFER_ORIGINALS]
            path = user_input[CONF_TRANSFER_PATH].strip() or DEFAULT_TRANSFER_PATH
            if enabled and not valid_destination(path):
                errors[CONF_TRANSFER_PATH] = "invalid_transfer_path"
            else:
                self._transfer = {CONF_TRANSFER_ORIGINALS: enabled, CONF_TRANSFER_PATH: path}
                return await self.async_step_entities()
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(CONF_TRANSFER_ORIGINALS, default=enabled): selector.BooleanSelector(),
                vol.Required(CONF_TRANSFER_PATH, default=path): selector.TextSelector(),
            }),
            errors=errors,
        )

    def finish_sources(self, sources: dict):
        return self.async_create_entry(title="", data={**self.config_entry.options, **self._transfer, **sources})
