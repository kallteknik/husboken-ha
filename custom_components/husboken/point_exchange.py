"""Versioned entity catalog and command exchange with Husboken."""

import math
from datetime import timedelta
import re
from uuid import uuid4

from homeassistant.const import STATE_ON, STATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Context, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt

from .client import ExchangeError

SUPPORTED_UNITS = {
    "temperature": {"°C", "°F", "K"},
    "energy": {"Wh", "kWh", "MWh"},
    "power": {"W", "kW", "MW"},
}
CONTROL_KINDS = {"number", "switch", "run"}
UNAVAILABLE = {STATE_UNAVAILABLE, STATE_UNKNOWN}


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def number_limits(state):
    keys = ("min_temp", "max_temp", "target_temp_step") if state.domain == "climate" else ("min", "max", "step")
    low, high, step = (number(state.attributes.get(key)) for key in keys)
    if low is not None and high is not None and step is not None and low < high and step > 0:
        return low, high, step
    return None


def entity_kind(state):
    domain = state.domain
    if domain == "sensor":
        device_class = state.attributes.get("device_class")
        unit = state.attributes.get("unit_of_measurement")
        if device_class in SUPPORTED_UNITS:
            return device_class if unit in SUPPORTED_UNITS[device_class] else None
        if state.state in (STATE_ON, STATE_OFF):
            return "binary"
        return "numeric" if number(state.state) is not None else None
    if domain == "binary_sensor":
        return "binary"
    if domain in ("automation", "script"):
        return "run"
    if domain in ("switch", "input_boolean"):
        return "switch"
    if domain == "climate":
        if (state.attributes.get("preset_mode") in (None, "room")
            and state.attributes.get("temperature_unit") in SUPPORTED_UNITS["temperature"]
            and number(state.attributes.get("temperature")) is not None
            and number_limits(state) is not None):
            return "number"
    if domain in ("number", "input_number") and number_limits(state) is not None:
        return "number"
    return None


def entity_device(hass, entity_id):
    entry = er.async_get(hass).async_get(entity_id)
    device = dr.async_get(hass).async_get(entry.device_id) if entry and entry.device_id else None
    return (device.name_by_user or device.name or "") if device else ""


def entity_options(hass):
    readings, controls = {}, {}
    for state in hass.states.async_all():
        kind = entity_kind(state)
        if kind is None:
            continue
        label = " · ".join(filter(None, (entity_device(hass, state.entity_id), state.name, state.entity_id)))
        if kind != "run":
            readings[state.entity_id] = label
        if kind in CONTROL_KINDS:
            controls[state.entity_id] = label
    return readings, controls


class PointExchange:
    """Only configured entities can be shared or receive commands."""

    def __init__(self, hass, read_ids, control_ids, exchange, *, paused_readings=(), paused_controls=()):
        self.hass = hass
        self.read_ids = frozenset(read_ids) - {"none"}
        self.control_ids = frozenset(control_ids)
        self.paused_readings = sorted(set(paused_readings) - self.read_ids - {"none"})
        self.paused_controls = sorted(set(paused_controls) - self.control_ids - {"none"})
        self.exchange = exchange
        self.supported = None
        self.climate_supported = False
        self.capabilities = set()
        self.point_statuses = None
        self.sent_readings = {}
        self.acknowledgments = {}
        self.seen = {}

    def snapshot(self):
        entities, readings = [], []
        for entity_id in sorted(self.read_ids | self.control_ids):
            state = self.hass.states.get(entity_id)
            if state is None or (kind := entity_kind(state)) is None:
                continue
            thermostat = state.domain == "climate"
            if state.domain == "input_boolean" and "input_boolean" not in self.capabilities:
                continue
            if thermostat and not self.climate_supported:
                continue
            unit_key = "temperature_unit" if thermostat else "unit_of_measurement"
            unit = state.attributes.get(unit_key) or ""
            can_read = kind != "run" and entity_id not in self.paused_readings and (
                entity_id in self.read_ids or ("independent_read_control" not in self.capabilities
                                              and kind == "number" and entity_id in self.control_ids)
            )
            if entity_id not in self.control_ids:
                if kind == "run":
                    continue
                kind = {"number": "numeric", "switch": "binary"}.get(kind, kind)
            entity = {
                "entity_id": entity_id, "kind": kind, "unit": unit,
                "read": can_read, "control": entity_id in self.control_ids and kind in CONTROL_KINDS,
                "name": state.name[:120], "device": entity_device(self.hass, entity_id)[:120],
            }
            if kind == "number":
                entity.update(zip(("min", "max", "step"), number_limits(state)))
            entities.append(entity)
            if not can_read:
                continue
            if kind in ("switch", "binary"):
                value = state.state == STATE_ON if state.state in (STATE_ON, STATE_OFF) else None
            else:
                value = number(state.attributes.get("temperature") if thermostat else state.state)
            if value is not None:
                readings.append({"entity_id": entity_id, "value": value, "unit": unit,
                                 "measured_at": state.last_updated.isoformat()})
        return entities, readings

    async def sync(self):
        if self.supported is None:
            try:
                result = await self.exchange({"operation": "sync_v1"})
            except ExchangeError as error:
                if error.status != 422:
                    raise
                self.supported = False
            else:
                self.supported = result.get("api_version") == 1
                self.capabilities = set(result.get("capabilities", []))
                self.climate_supported = "climate_setpoint" in self.capabilities
        if not self.supported:
            return False

        entities, readings = self.snapshot()
        result = await self.exchange_catalog(entities, readings)
        if result.get("api_version") != 1 or not isinstance(result.get("commands"), list):
            raise ExchangeError("Husboken returned an invalid sync response")
        for reading in readings:
            self.sent_readings[reading["entity_id"]] = reading
        self.capabilities = set(result.get("capabilities", []))
        self.climate_supported = "climate_setpoint" in self.capabilities
        overview = result.get("point_statuses")
        self.point_statuses = overview if isinstance(overview, list) and all(
            isinstance(point, dict)
            and isinstance(point.get("id"), str)
            and point.get("status") in ("connected", "not_connected", "paused")
            and ("source" not in point or isinstance(point["source"], str))
            for point in overview
        ) else None
        self.consume_acks(result)
        commands = []
        now = dt.utcnow()
        self.seen = {key: expires for key, expires in self.seen.items() if expires > now}
        for command in result["commands"]:
            request_id = command.get("id") if isinstance(command, dict) else None
            if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
                raise ExchangeError("Husboken returned an invalid command ID")
            if request_id in self.seen:
                continue
            self.seen[request_id] = now + timedelta(minutes=5)
            self.acknowledgments[request_id] = "received"
            commands.append(command)
        if commands:
            await self.flush_acks(remove=False)
            for command in commands:
                self.acknowledgments[command["id"]] = await self.execute(command)
            await self.flush_acks()
        return True

    async def exchange_catalog(self, entities, readings):
        lists = {
            "entities": entities, "readings": readings,
            "paused_readings": self.paused_readings, "paused_controls": self.paused_controls,
        }
        largest = max(map(len, lists.values()))
        if largest <= 200:
            return await self.exchange({
                "operation": "sync_v1", **lists, "poll": True, "acknowledgments": self.pending_acks(),
            })
        if "catalog_batches" not in self.capabilities:
            raise ExchangeError("Update the Husboken server before sharing more than 200 entities")
        stride = 100
        total = (largest + stride - 1) // stride
        batch_id = uuid4().hex
        for part in range(total):
            final = part == total - 1
            start = part * stride
            result = await self.exchange({
                "operation": "sync_v1",
                **{name: values[start:start + stride] for name, values in lists.items()},
                "batch": {"id": batch_id, "part": part, "total": total},
                "poll": final,
                "acknowledgments": self.pending_acks() if final else [],
            })
            if not final and result.get("status") != "partial":
                raise ExchangeError("Husboken did not stage the catalog part")
        return result

    def pending_acks(self):
        return [{"id": key, "state": state} for key, state in list(self.acknowledgments.items())[:200]]

    def consume_acks(self, result, *, keep_received=False):
        for ack in result.get("acknowledgments", []):
            request_id = ack["id"]
            if keep_received and self.acknowledgments.get(request_id) == "received":
                continue
            self.acknowledgments.pop(request_id, None)

    async def flush_acks(self, *, remove=True):
        result = await self.exchange({"operation": "sync_v1", "acknowledgments": self.pending_acks()})
        self.consume_acks(result, keep_received=not remove)

    async def execute(self, command):
        entity_id = command.get("entity_id")
        if not isinstance(entity_id, str) or entity_id not in self.control_ids:
            return "denied"
        expiry = command.get("expires_at")
        expires = dt.parse_datetime(expiry) if isinstance(expiry, str) else None
        if expires is None or expires.tzinfo is None:
            return "denied"
        if expires <= dt.utcnow():
            return "expired"
        state = self.hass.states.get(entity_id)
        if state is None or state.state in UNAVAILABLE:
            return "denied"
        kind = entity_kind(state)
        operation = command.get("operation")
        value = command.get("value")
        data = {"entity_id": entity_id}
        try:
            if operation == "set_number" and kind == "number":
                if not isinstance(value, (int, float)) or number(value) is None:
                    return "denied"
                low, high, step = number_limits(state)
                if not low <= value <= high:
                    return "denied"
                steps = (value - low) / step
                if not math.isfinite(steps) or abs(steps - round(steps)) >= 0.000001:
                    return "denied"
                if state.domain == "climate":
                    data["temperature"] = value
                    await self.hass.services.async_call("climate", "set_temperature", data, blocking=True)
                else:
                    data["value"] = value
                    await self.hass.services.async_call(state.domain, "set_value", data, blocking=True)
            elif operation == "set_switch" and kind == "switch" and isinstance(value, bool):
                await self.hass.services.async_call(state.domain, "turn_on" if value else "turn_off", data, blocking=True)
            elif operation == "run_automation" and state.domain == "automation" and state.state == STATE_ON:
                return await self.run_entity("automation_triggered", "automation", "trigger",
                                             {**data, "skip_condition": False}, entity_id)
            elif operation == "run_script" and state.domain == "script":
                return await self.run_entity("script_started", "script", entity_id.split(".", 1)[1], {}, entity_id)
            else:
                return "denied"
        except HomeAssistantError:
            return "unknown"
        return "executed"

    async def run_entity(self, event_type, domain, service, data, entity_id):
        context = Context()
        started = False

        @callback
        def on_start(event):
            nonlocal started
            if event.data.get("entity_id") == entity_id and context.id in (event.context.id, event.context.parent_id):
                started = True

        remove_listener = self.hass.bus.async_listen(event_type, on_start)
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True, context=context)
        finally:
            remove_listener()
        return "executed" if started else "unknown"
