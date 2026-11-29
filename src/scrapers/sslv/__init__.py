"""ss.lv boundary: the rate-gated HTTP client and (later) pure page parsers."""

from src.scrapers.sslv.client import SslvClient
from src.scrapers.sslv.exceptions import SslvError

__all__ = ["SslvClient", "SslvError"]
