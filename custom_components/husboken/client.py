"""Client for the existing Husboken test protocol."""

import asyncio
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout


class ExchangeError(Exception):
    """A safe, user-facing exchange error."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def valid_url(url: str) -> bool:
    try:
        address = urlsplit(url)
        return (
            address.scheme == "https"
            and bool(address.hostname)
            and address.username is None
            and address.password is None
            and not address.query
            and not address.fragment
            and bool(address.path.strip("/"))
        )
    except ValueError:
        return False


class HusbokenClient:
    def __init__(self, session: ClientSession, url: str, token: str) -> None:
        self._session = session
        self._url = url
        self._token = token

    async def exchange(
        self, payload: dict, expected_http: int = 200
    ) -> dict:
        try:
            async with self._session.post(
                self._url,
                json=payload,
                headers={"X-Husboken-Token": f"Bearer {self._token}"},
                allow_redirects=False,
                timeout=ClientTimeout(total=10),
            ) as response:
                if response.status != expected_http:
                    raise ExchangeError(
                        f"Husboken: HTTP {response.status}", response.status
                    )
                result = await response.json()
        except (ClientError, asyncio.TimeoutError, ValueError):
            raise ExchangeError("Husboken: invalid response or connection failed") from None
        if not isinstance(result, dict):
            raise ExchangeError("Husboken: invalid response")
        return result
