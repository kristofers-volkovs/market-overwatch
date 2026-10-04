"""Provider-owned Protocols for the ss.lv boundary."""

from typing import Protocol


class SslvClientProtocol(Protocol):
    async def fetch(self, *, url: str) -> str: ...
