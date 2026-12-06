import asyncio

import pytest

from src.configs import error_context


class TestErrorContext:
    def test_reraises_the_original_exception_with_a_note(self) -> None:
        original = ValueError("bad markup")

        with pytest.raises(ValueError) as exc_info, error_context("loading page"):
            raise original

        assert exc_info.value is original
        assert exc_info.value.__notes__ == ["loading page"]

    def test_renders_fields_pipe_joined_in_order(self) -> None:
        with (
            pytest.raises(ValueError) as exc_info,
            error_context("crawling flats", category="flats", page=2),
        ):
            raise ValueError("root")

        assert exc_info.value.__notes__ == ["crawling flats | category=flats | page=2"]

    def test_does_not_touch_cancellation(self) -> None:
        with (
            pytest.raises(asyncio.CancelledError) as exc_info,
            error_context("waiting"),
        ):
            raise asyncio.CancelledError

        assert not hasattr(exc_info.value, "__notes__")
