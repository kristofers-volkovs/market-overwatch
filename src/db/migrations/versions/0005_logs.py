"""logs

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-30 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The default `src.app.setting_declarations` names, in days.
INSERT_DEFAULT = """
INSERT INTO settings (key, value, updated_at)
VALUES ('log_retention_days', 90, now())
"""
DELETE_SETTING = "DELETE FROM settings WHERE key = 'log_retention_days'"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "logs",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("logger", sa.Text(), nullable=False),
        sa.Column("location", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("traceback", sa.Text(), nullable=True),
        sa.Column("scan_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_logs_created_at", "logs", ["created_at"])
    op.create_index("ix_logs_scan_id", "logs", ["scan_id"])
    op.execute(INSERT_DEFAULT)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(DELETE_SETTING)
    op.drop_table("logs")
