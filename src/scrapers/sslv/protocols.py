"""Provider-owned Protocols for the ss.lv boundary."""

from contextlib import AbstractAsyncContextManager
from typing import Protocol


class SslvSessionProtocol(Protocol):
    async def fetch(self, *, url: str) -> str: ...

    async def redirect_location(
        self, *, url: str, form: dict[str, str] | None = None
    ) -> str:
        """GET, or POST `form`; return the Location header. SslvError when the answer is no redirect."""
        ...


class SslvClientProtocol(Protocol):
    async def fetch(self, *, url: str) -> str: ...

    def session(self) -> AbstractAsyncContextManager[SslvSessionProtocol]: ...
