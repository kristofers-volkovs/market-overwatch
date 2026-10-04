"""Errors raised at the ss.lv HTTP boundary."""

from src.configs import BaseAppError


class SslvError(BaseAppError):
    """An ss.lv request was refused, failed, or returned something unusable."""

    def __init__(
        self,
        msg: str,
        *,
        url: str,
        status_code: int | None = None,
        retryable: bool = False,
        exc: Exception | None = None,
    ) -> None:
        super().__init__(msg, exc=exc)
        self.url = url
        self.status_code = status_code
        self.retryable = retryable

    def compose_message(self) -> str:
        return (
            f"{type(self).__name__}: {self.msg}"
            f" | url={self.url}"
            f" | status_code={self.status_code}"
            f" | retryable={self.retryable}"
        )
