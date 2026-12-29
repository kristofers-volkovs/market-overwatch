"""errors and scan labels

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-29 08:49:10.306360

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The fields are those of `ScanLabel`.
LABEL_FROM_TARGET = """
UPDATE scans SET label = jsonb_build_object(
    'source', target.source,
    'category_path', target.category_path,
    'target_url', target.display_url,
    'search', target.search,
    'filter_lines', coalesce(
        (
            SELECT jsonb_agg(
                (filter.value ->> 'label') || ': ' || (filter.value ->> 'display')
                ORDER BY filter.position
            )
            FROM jsonb_array_elements(target.filters)
                WITH ORDINALITY AS filter (value, position)
        ),
        '[]'::jsonb
    )
)
FROM overwatch_targets AS target
WHERE target.id = scans.target_id
"""


# The application made none of these before, but the schema allows them, and a downgrade
# leaves them: what was scanned is not known any more, only on which site.
LABEL_WITHOUT_TARGET = """
UPDATE scans SET label = jsonb_build_object(
    'source', 'sslv',
    'category_path', '',
    'target_url', 'https://www.ss.lv/lv/',
    'search', '',
    'filter_lines', '[]'::jsonb
)
WHERE label IS NULL
"""


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "errors",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scan_id", sa.Integer(), nullable=True),
        sa.Column("error_type", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("stack_trace", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["scan_id"],
            ["scans.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_errors_scan_id_created_at",
        "errors",
        ["scan_id", "created_at"],
        unique=False,
    )
    op.add_column(
        "scans",
        sa.Column("label", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.execute(LABEL_FROM_TARGET)
    op.execute(LABEL_WITHOUT_TARGET)
    op.alter_column("scans", "label", nullable=False)
    op.alter_column(
        "scans",
        "started_at",
        existing_type=postgresql.TIMESTAMP(timezone=True),
        nullable=True,
    )
    op.create_index(
        "ix_scans_finished_at_id", "scans", ["finished_at", "id"], unique=False
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_scans_finished_at_id", table_name="scans")
    op.execute(
        "UPDATE scans SET started_at = coalesce(finished_at, now()) WHERE started_at IS NULL"
    )
    op.alter_column(
        "scans",
        "started_at",
        existing_type=postgresql.TIMESTAMP(timezone=True),
        nullable=False,
    )
    op.drop_column("scans", "label")
    op.drop_index("ix_errors_scan_id_created_at", table_name="errors")
    op.drop_table("errors")
    op.execute("UPDATE scans SET stats = stats - 'error_count'")
