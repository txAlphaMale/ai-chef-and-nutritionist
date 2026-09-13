"""add meal plan entry confirmed deductions

Revision ID: a4e1c8f27d93
Revises: b7e2f5a83c14
Create Date: 2026-09-13 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a4e1c8f27d93'
down_revision: Union[str, None] = 'b7e2f5a83c14'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 2026-09-13 finding: confirming a meal plan entry deducted inventory
    # with no way back except manual data repair. This column records
    # exactly what a confirm actually deducted (item id + real delta, not
    # the nominal recipe quantity) so a new unconfirm endpoint can reverse
    # it precisely. Empty list, not null, for every pre-existing row --
    # nothing is retroactively known about deductions already applied
    # before this column existed, so those entries simply can't be
    # unconfirmed with an inventory reversal (unconfirm still works, it
    # just restores nothing to inventory for them -- see the router).
    with op.batch_alter_table("meal_plan_entries") as batch_op:
        batch_op.add_column(sa.Column("confirmed_deductions", sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("meal_plan_entries") as batch_op:
        batch_op.drop_column("confirmed_deductions")
