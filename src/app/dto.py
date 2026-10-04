"""Pydantic DTOs returned by services. The only service output other layers see."""

from pydantic import BaseModel, ConfigDict


class StatusReport(BaseModel):
    """Health snapshot for /ping."""

    model_config = ConfigDict(frozen=True)

    database_ok: bool
    migration_revision: str | None
