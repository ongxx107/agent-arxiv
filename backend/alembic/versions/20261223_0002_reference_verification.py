"""reference verification

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-23 19:00:12.614745
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "external_works",
        sa.Column(
            "verification", sa.String(length=12), server_default="unverified", nullable=False
        ),
    )
    # Until now a fetch timestamp was the only record that a registry had the work.
    op.execute("UPDATE external_works SET verification = 'verified' WHERE fetched_at IS NOT NULL")


def downgrade() -> None:
    op.drop_column("external_works", "verification")
