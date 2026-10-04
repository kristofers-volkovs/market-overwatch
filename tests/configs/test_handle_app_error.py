import logging

import pytest

from src.configs import BaseAppError, error_context, handle_app_error
from src.sslv import SslvError


class TestHandleAppError:
    def test_logs_head_and_numbered_causes_with_compose_message(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        with pytest.raises(BaseAppError) as exc_info, error_context("crawling flats"):
            raise SslvError(
                "HTTP 503", url="https://www.ss.lv/lv/", status_code=503, retryable=True
            )

        handle_app_error(exc_info.value)

        errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
        assert errors == [
            "AppContext: crawling flats",
            "  caused by [1] SslvError: HTTP 503 | url=https://www.ss.lv/lv/"
            " | status_code=503 | retryable=True",
        ]
        assert any(
            r.levelno == logging.DEBUG and r.getMessage().startswith("Trace:")
            for r in caplog.records
        )
