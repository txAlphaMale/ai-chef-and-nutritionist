"""add per-member diet targets

Revision ID: d5b2f8a1c7e3
Revises: c3a9e7b5d1f2
Create Date: 2026-11-30 00:00:02.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d5b2f8a1c7e3"
down_revision: Union[str, None] = "c3a9e7b5d1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # All nullable, no default: NULL means "follow the household setting",
    # which is exactly how generation behaved before these columns existed.
    with op.batch_alter_table("household_members") as batch_op:
        batch_op.add_column(sa.Column("dietary_pattern", sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column("net_carb_limit_g", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("diet_notes", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("household_members") as batch_op:
        batch_op.drop_column("diet_notes")
        batch_op.drop_column("net_carb_limit_g")
        batch_op.drop_column("dietary_pattern")
