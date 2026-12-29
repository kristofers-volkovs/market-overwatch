"""settings

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-29 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The defaults `src.app.setting_declarations` names, in minutes.
INSERT_DEFAULTS = """
INSERT INTO settings (key, value, updated_at)
VALUES ('shallow_scan_interval_minutes', 60, now()),
       ('deep_scan_interval_minutes', 1440, now())
"""


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.execute(INSERT_DEFAULTS)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("settings")
