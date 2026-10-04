"""ss.lv boundary: the rate-gated HTTP client and (later) pure page parsers."""

from src.sslv.client import SslvClient
from src.sslv.exceptions import SslvError

__all__ = ["SslvClient", "SslvError"]
