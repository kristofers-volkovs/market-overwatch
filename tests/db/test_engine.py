import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from src.configs import Settings, render_error
from src.db import build_engine


@pytest.mark.usefixtures("engine")  # makes the database
async def test_values_stay_out_of_the_errors(settings: Settings) -> None:
    """Their text is saved and shown, and a value may be a seller's words."""
    engine = build_engine(settings=settings)
    try:
        with pytest.raises(SQLAlchemyError) as raised:
            async with engine.connect() as connection:
                await connection.execute(
                    text("SELECT 1 FROM no_such_table WHERE title = :title"),
                    {"title": "call 26000000"},
                )
    finally:
        await engine.dispose()

    rendered = render_error(raised.value)
    assert "no_such_table" in rendered
    assert "26000000" not in rendered
