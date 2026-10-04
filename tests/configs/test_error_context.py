import asyncio

import pytest

from src.configs import AppContext, error_context


class TestErrorContext:
    def test_wraps_exception_with_label_and_cause(self) -> None:
        with pytest.raises(AppContext) as exc_info, error_context("loading page"):
            raise ValueError("bad markup")

        frame = exc_info.value
        assert frame.msg == "loading page"
        assert str(frame) == "loading page"
        assert isinstance(frame.exc, ValueError)
        assert frame.__cause__ is frame.exc

    def test_passes_through_when_block_succeeds(self) -> None:
        with error_context("doing nothing"):
            result = 1 + 1

        assert result == 2

    def test_does_not_wrap_cancellation(self) -> None:
        with pytest.raises(asyncio.CancelledError), error_context("waiting"):
            raise asyncio.CancelledError
