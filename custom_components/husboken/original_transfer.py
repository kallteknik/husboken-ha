"""Background transfer loop for camera originals."""
import asyncio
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

    async def failure(self, error):
        if isinstance(error, ExchangeError):
            message = str(error)
        elif isinstance(error, OSError):
            message = f"Network share I/O failed: {error.strerror or type(error).__name__}"
        else:
            message = "Original download was interrupted"
        await self.record(last_error=message, last_error_at=self.now())

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    async def acknowledge(self, item):
        await self.hass.async_add_executor_job(verify_original, self.path, item)
        try:
            result = await self.client.exchange({
                "operation": "original_ack_v1", "id": item["id"], "sha256": item["sha256"],
            })
        except ExchangeError as error:
            if error.status in (404, 409):
                await self.record(pending=None)
            raise
        if result.get("status") != "acknowledged" or result.get("id") != item["id"]:
            raise ExchangeError("Husboken did not confirm the original transfer")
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
            except ExchangeError as error:
                if error.status in (404, 409):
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
                    await self.failure(error)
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
            try:
                await asyncio.wait_for(self.stopping.wait(), timeout=30)
            except TimeoutError:
                pass
