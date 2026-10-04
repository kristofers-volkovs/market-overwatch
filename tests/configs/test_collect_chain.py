import pytest

from src.configs import AppContext, collect_chain, error_context


class TestCollectChain:
    def test_orders_outermost_context_first_and_root_cause_last(self) -> None:
        with (
            pytest.raises(AppContext) as exc_info,
            error_context("outer"),
            error_context("inner"),
        ):
            raise ValueError("root")

        chain = collect_chain(exc_info.value)

        assert [type(link) for link in chain] == [AppContext, AppContext, ValueError]
        assert [str(link) for link in chain] == ["outer", "inner", "root"]

    def test_follows_implicit_context_when_there_is_no_cause(self) -> None:
        first = KeyError("first")
        second = RuntimeError("second")
        second.__context__ = first

        assert collect_chain(second) == [second, first]

    def test_prefers_cause_over_context(self) -> None:
        cause = ValueError("cause")
        context = KeyError("context")
        head = RuntimeError("head")
        head.__cause__ = cause
        head.__context__ = context

        assert collect_chain(head) == [head, cause]

    def test_stops_at_suppressed_context(self) -> None:
        context = KeyError("context")
        head = RuntimeError("head")
        head.__context__ = context
        head.__suppress_context__ = True

        assert collect_chain(head) == [head]

    def test_visits_each_exception_once_in_a_cycle(self) -> None:
        first = ValueError("first")
        second = KeyError("second")
        first.__context__ = second
        second.__context__ = first

        assert collect_chain(first) == [first, second]
