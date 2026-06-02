"""ingestion query log tables

Revision ID: 002
Revises: 001
Create Date: 2026-05-28

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ingestion_query_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("query_type", sa.String(32), nullable=False),
        sa.Column("pin", sa.String(64)),
        sa.Column("worker_no", sa.String(64)),
        sa.Column("worker_id", sa.String(64)),
        sa.Column("employee_name", sa.String(128)),
        sa.Column("start_date", sa.Date()),
        sa.Column("end_date", sa.Date()),
        sa.Column("fetch_end_date", sa.Date()),
        sa.Column("day_count", sa.Integer(), server_default="0"),
        sa.Column("summary", sa.JSON()),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ingestion_query_log_query_type", "ingestion_query_log", ["query_type"])
    op.create_index("ix_ingestion_query_log_worker_no", "ingestion_query_log", ["worker_no"])
    op.create_index("ix_ingestion_query_log_created_at", "ingestion_query_log", ["created_at"])

    op.create_table(
        "ingestion_query_day",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("query_log_id", sa.Integer(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("match_status", sa.String(32)),
        sa.Column("diffs_text", sa.Text()),
        sa.Column("day_payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["query_log_id"], ["ingestion_query_log.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ingestion_query_day_query_log_id", "ingestion_query_day", ["query_log_id"])
    op.create_index("ix_ingestion_query_day_work_date", "ingestion_query_day", ["work_date"])


def downgrade() -> None:
    op.drop_table("ingestion_query_day")
    op.drop_table("ingestion_query_log")
