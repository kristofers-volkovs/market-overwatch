import asyncio

import pytest

from src.configs import error_context
from src.scrapers.sslv import SslvError


class TestErrorContext:
    def test_reraises_the_original_exception_with_a_note(self) -> None:
        original = ValueError("bad markup")

        with pytest.raises(ValueError) as exc_info, error_context("loading page"):
            raise original

        assert exc_info.value is original
        assert exc_info.value.__notes__ == ["loading page"]

    def test_nested_contexts_add_notes_inner_first(self) -> None:
        with (
            pytest.raises(ValueError) as exc_info,
            error_context("outer"),
            error_context("inner"),
        ):
            raise ValueError("root")

        assert exc_info.value.__notes__ == ["inner", "outer"]

    def test_renders_fields_pipe_joined_in_order(self) -> None:
        with (
            pytest.raises(ValueError) as exc_info,
            error_context("crawling flats", category="flats", page=2),
        ):
            raise ValueError("root")

        assert exc_info.value.__notes__ == ["crawling flats | category=flats | page=2"]

    def test_passes_through_when_block_succeeds(self) -> None:
        with error_context("doing nothing"):
            result = 1 + 1

        assert result == 2

    def test_does_not_touch_cancellation(self) -> None:
        with (
            pytest.raises(asyncio.CancelledError) as exc_info,
            error_context("waiting"),
        ):
            raise asyncio.CancelledError

        assert not hasattr(exc_info.value, "__notes__")

    def test_typed_error_stays_catchable_through_layers(self) -> None:
        caught: SslvError | None = None
        try:
            with error_context("running crawl cycle"), error_context("crawling flats"):
                raise SslvError(
                    "HTTP 503",
                    url="https://www.ss.lv/lv/",
                    status_code=503,
                    retryable=True,
                )
        except SslvError as exc:
            caught = exc

        assert caught is not None
        assert caught.retryable is True
