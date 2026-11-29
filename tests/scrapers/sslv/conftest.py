from pathlib import Path

FIXTURES_DIRECTORY = Path(__file__).parent / "fixtures"


def read_fixture(name: str) -> str:
    """Return a saved ss.lv page from fixtures/ as text."""
    return (FIXTURES_DIRECTORY / name).read_text(encoding="utf-8")
