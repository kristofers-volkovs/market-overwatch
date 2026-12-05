"""Errors raised at the ss.lv HTTP boundary."""

from src.scrapers import ScraperError

REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})


class SslvError(ScraperError):
    """An ss.lv request was refused, failed, or returned something unusable."""

    def __init__(
        self,
        msg: str,
        *,
        url: str,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(msg)
        self.url = url
        self.status_code = status_code
        self.retryable = retryable

    @property
    def redirected(self) -> bool:
        return self.status_code in REDIRECT_STATUS_CODES

    def compose_message(self) -> str:
        return (
            f"{type(self).__name__}: {self.msg}"
            f" | url={self.url}"
            f" | status_code={self.status_code}"
            f" | retryable={self.retryable}"
        )
