"""add household max prep time

Revision ID: b8f2d4c916a5
Revises: a4e1c8f27d93
Create Date: 2026-09-13 00:00:01.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b8f2d4c916a5'
down_revision: Union[str, None] = 'a4e1c8f27d93'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 2026-09-13 finding: "quick preparations preferred" had no structured
    # representation anywhere in generation. Nullable, no default -- None
    # means no constraint stated, which is generation's exact behaviour
    # before this column existed.
    with op.batch_alter_table("household_preferences") as batch_op:
        batch_op.add_column(sa.Column("max_prep_time_minutes", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("household_preferences") as batch_op:
        batch_op.drop_column("max_prep_time_minutes")
