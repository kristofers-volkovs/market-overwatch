import asyncio
import logging
import signal
from collections.abc import Iterator
from pathlib import Path

import pytest

from src.__main__ import main
from src.configs.log import NOISY_LIBRARY_LOGGERS


@pytest.fixture
def restored_process_state() -> Iterator[None]:
    """Undo what main() changes process-wide: root handlers, logger levels, SIGTERM."""
    root = logging.getLogger()
    handlers = list(root.handlers)
    root_level = root.level
    library_levels = {
        name: logging.getLogger(name).level for name in NOISY_LIBRARY_LOGGERS
    }
    sigterm_handler = signal.getsignal(signal.SIGTERM)
    yield
    for handler in list(root.handlers):
        root.removeHandler(handler)
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(root_level)
    for name, level in library_levels.items():
        logging.getLogger(name).setLevel(level)
    signal.signal(signal.SIGTERM, sigterm_handler)


@pytest.fixture
def invalid_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Only POSTGRES_PORT is invalid; no `.env` in the working directory."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("POSTGRES_PORT", "notanint")
    monkeypatch.setenv("POSTGRES_USER", "demo")
    monkeypatch.setenv("POSTGRES_PASSWORD", "demo")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token-never-sent")


@pytest.mark.usefixtures("restored_process_state", "invalid_environment")
class TestMain:
    def test_settings_failure_is_logged_and_exits_with_code_1(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        logged = capsys.readouterr().err
        assert "ValidationError" in logged
        assert "POSTGRES_PORT" in logged
        assert "  while loading settings" in logged
        assert "Trace:" in logged


@pytest.fixture
def valid_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("POSTGRES_USER", "demo")
    monkeypatch.setenv("POSTGRES_PASSWORD", "demo")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token-never-sent")


@pytest.mark.usefixtures("restored_process_state", "valid_environment")
@pytest.mark.parametrize("stop_signal", [signal.SIGINT, signal.SIGTERM])
def test_a_stop_lets_the_application_end_what_it_does_in_the_background(
    stop_signal: signal.Signals, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended_in_order: list[str] = []

    async def write_until(stopping: asyncio.Event) -> None:
        await stopping.wait()
        ended_in_order.append("last write")

    async def run_until_stopped(**_: object) -> None:
        stopping = asyncio.Event()
        writing = asyncio.create_task(write_until(stopping))
        try:
            asyncio.get_running_loop().call_soon(signal.raise_signal, stop_signal)
            await asyncio.Event().wait()
        finally:
            stopping.set()
            await writing
            ended_in_order.append("application")

    monkeypatch.setattr("src.__main__.run", run_until_stopped)

    main()

    assert ended_in_order == ["last write", "application"]
