import pytest
from pydantic import SecretStr, ValidationError

from src.configs import Settings

REQUIRED_FIELDS = {
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "DISCORD_BOT_TOKEN",
    "DISCORD_OWNER_ID",
}


@pytest.fixture
def explicit_settings() -> Settings:
    """Settings from literal values only, so neither .env nor the environment matters."""
    return Settings(
        _env_file=None,
        POSTGRES_USER="watcher",
        POSTGRES_PASSWORD=SecretStr("p@ss/word"),
        DISCORD_BOT_TOKEN=SecretStr("token"),
        DISCORD_OWNER_ID=1,
        POSTGRES_HOST="db.internal",
        POSTGRES_PORT=5432,
        POSTGRES_DB="market_overwatch",
    )


class TestSettings:
    def test_missing_required_fields_are_reported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in REQUIRED_FIELDS:
            monkeypatch.delenv(name, raising=False)

        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None)

        missing = {str(error["loc"][0]) for error in exc_info.value.errors()}
        assert missing == REQUIRED_FIELDS

    def test_database_url_uses_asyncpg_and_escapes_password(
        self, explicit_settings: Settings
    ) -> None:
        url = explicit_settings.database_url()

        assert url.drivername == "postgresql+asyncpg"
        assert (url.host, url.port, url.database) == (
            "db.internal",
            5432,
            "market_overwatch",
        )
        assert url.password == "p@ss/word"
        assert "p%40ss%2Fword" in url.render_as_string(hide_password=False)

    def test_database_url_can_target_another_database(
        self, explicit_settings: Settings
    ) -> None:
        url = explicit_settings.database_url(database="postgres")

        assert url.database == "postgres"
