"""Background transfer loop for camera originals."""
import asyncio
import errno
from time import time
from datetime import datetime, timezone
from http.client import HTTPException

from homeassistant.helpers.storage import Store

from .client import ExchangeError
from .original_files import manifest, save_original, verify_original


class OriginalTransfer:
    def __init__(self, hass, entry, client, url, token, path, notify):
        self.hass = hass
        self.entry = entry
        self.client = client
        self.url = url
        self.token = token
        self.path = path
        self.notify = notify
        self.store = Store(hass, 1, f"husboken_original_transfer_{entry.entry_id}")
        self.state = {}
        self.stopping = asyncio.Event()
        self.task = None

    async def start(self):
        self.state = await self.store.async_load() or {}
        self.notify()
        self.task = self.entry.async_create_background_task(
            self.hass, self.run(), "husboken original transfer"
        )

    async def stop(self):
        self.stopping.set()
        if self.task is not None:
            await self.task

    async def record(self, **values):
        state = {**self.state, **values}
        if state != self.state:
            await self.store.async_save(state)
            self.state = state
            self.notify()

    async def failure(self, error, item=None):
        if isinstance(error, ExchangeError):
            message = str(error)
        elif isinstance(error, OSError):
            message = f"Network share I/O failed: {error.strerror or type(error).__name__}"
        else:
            message = "Original download was interrupted"
        reason = getattr(error, "transfer_reason", None)
        if reason is None:
            if isinstance(error, OSError):
                reason = "disk_full" if error.errno in {errno.ENOSPC, errno.EDQUOT} else "destination"
            else:
                reason = "network"
        raw_id = item.get("id") if isinstance(item, dict) else getattr(error, "transfer_id", None)
        item_id = raw_id if (
            isinstance(raw_id, str)
            and 1 <= len(raw_id.removeprefix("v")) <= 20
            and raw_id.removeprefix("v").isascii()
            and raw_id.removeprefix("v").isdecimal()
            and not raw_id.removeprefix("v").startswith("0")
        ) else None
        report = {"reason": reason}
        if item_id is not None:
            report["id"] = item_id
        key = f"{item_id}:{reason}"
        cutoff = time() - 900
        reported = {key: when for key, when in self.state.get("reported_failures", {}).items() if when >= cutoff}
        pending = self.state.get("transfer_failures", {}).copy()
        if key not in reported and key not in pending:
            if len(pending) >= 32:
                pending.pop(next(iter(pending)))
            pending[key] = report
        await self.record(last_error=message, last_error_at=self.now(),
                          transfer_failures=pending, reported_failures=reported)

    async def report_failures(self):
        for key, report in list(self.state.get("transfer_failures", {}).items())[:4]:
            if self.stopping.is_set():
                return
            try:
                result = await self.client.exchange({"operation": "original_failure_v1", **report})
                if result.get("status") != "recorded":
                    return
            except ExchangeError as error:
                if error.status not in (404, 422):
                    return
            pending = self.state["transfer_failures"].copy()
            pending.pop(key)
            reported = {**self.state.get("reported_failures", {}), key: time()}
            await self.record(transfer_failures=pending, reported_failures=reported)

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    async def acknowledge(self, item):
        try:
            await self.hass.async_add_executor_job(verify_original, self.path, item)
        except (ExchangeError, OSError) as error:
            error.transfer_id = item["id"]
            raise
        try:
            result = await self.client.exchange({
                "operation": "original_ack_v1", "id": item["id"], "sha256": item["sha256"],
            })
            if result.get("status") != "acknowledged" or result.get("id") != item["id"]:
                raise ExchangeError("Husboken did not confirm the original transfer")
        except ExchangeError as error:
            error.transfer_id = item["id"]
            error.transfer_reason = {404: "source_unavailable", 409: "integrity"}.get(error.status, "acknowledgment")
            if error.status in (404, 409):
                await self.record(pending=None)
            raise
        await self.record(pending=None, last_success=self.now(), last_filename=item["name"])

    async def save(self, item):
        await self.hass.async_add_executor_job(
            save_original, self.path, self.entry.entry_id, self.url, self.token, item,
        )

    async def poll(self):
        if self.state.get("pending"):
            item = manifest(self.state["pending"])
            try:
                await self.save(item)
            except (ExchangeError, OSError, HTTPException) as error:
                error.transfer_id = item["id"]
                if isinstance(error, ExchangeError) and error.status in (404, 409):
                    await self.record(pending=None)
                raise
            await self.acknowledge(item)

        for kind in ("originals_list_v1", "original_videos_list_v1"):
            await self.poll_queue(kind)

    async def poll_queue(self, operation):
        cursor = "0"
        while not self.stopping.is_set():
            try:
                result = await self.client.exchange({"operation": operation, "after": cursor})
            except ExchangeError as error:
                if operation == "original_videos_list_v1" and error.status == 422:
                    return  # The configured server predates camera video support.
                raise
            originals = result.get("originals")
            if result.get("status") != "ok" or not isinstance(originals, list) or len(originals) > 20:
                raise ExchangeError("Invalid pending originals response")
            for raw in originals:
                if self.stopping.is_set():
                    return
                try:
                    item = manifest(raw)
                    await self.save(item)
                except (ExchangeError, OSError, HTTPException) as error:
                    await self.failure(error, raw)
                    continue
                await self.record(pending=item)
                await self.acknowledge(item)
            next_cursor = result.get("next")
            if next_cursor is None:
                return
            if (not isinstance(next_cursor, str) or not next_cursor.isascii()
                    or not next_cursor.isdecimal() or len(next_cursor) > 20
                    or int(next_cursor) <= int(cursor)):
                raise ExchangeError("Invalid pending originals cursor")
            cursor = next_cursor

    async def run(self):
        while not self.stopping.is_set():
            try:
                await self.poll()
            except (ExchangeError, OSError, HTTPException) as error:
                await self.failure(error)
            await self.report_failures()
            try:
                await asyncio.wait_for(self.stopping.wait(), timeout=30)
            except TimeoutError:
                pass
