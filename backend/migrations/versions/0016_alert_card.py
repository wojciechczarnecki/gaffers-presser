"""alert card

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-15 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
import sqlmodel
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0016"
down_revision: Union[str, None] = "0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "alert_card",
        sa.Column("alert_id", sa.Integer(), nullable=False),
        sa.Column("player_season", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("player_fpl_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("grade", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("anchor_x_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["alert_id"], ["alert.id"]),
        sa.ForeignKeyConstraint(
            ["player_season", "player_fpl_id"], ["player.season", "player.fpl_id"]
        ),
        sa.ForeignKeyConstraint(["anchor_x_id"], ["tweet.x_id"]),
        sa.PrimaryKeyConstraint("alert_id", "player_season", "player_fpl_id"),
    )


def downgrade() -> None:
    op.drop_table("alert_card")
