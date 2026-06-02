"""initial schema

Revision ID: 001
Revises:
Create Date: 2026-05-27

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "vendor_master",
        sa.Column("vendor_id", sa.String(64), primary_key=True),
        sa.Column("vendor_name", sa.String(128), nullable=False),
        sa.Column("feishu_tenant_scope", sa.String(128)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_table(
        "user_identity_map",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_uid", sa.String(64), nullable=False),
        sa.Column("source_system", sa.String(32), nullable=False),
        sa.Column("external_id", sa.String(128), nullable=False),
        sa.Column("employee_name", sa.String(64)),
        sa.Column("effective_from", sa.Date()),
        sa.Column("effective_to", sa.Date()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_system", "external_id", name="uq_identity_source_external"),
    )
    op.create_index("ix_user_identity_map_user_uid", "user_identity_map", ["user_uid"])

    op.create_table(
        "vendor_user_binding",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_uid", sa.String(64), nullable=False),
        sa.Column("vendor_id", sa.String(64), nullable=False),
        sa.Column("supervisor_feishu_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_vendor_user_binding_user_uid", "vendor_user_binding", ["user_uid"])
    op.create_index("ix_vendor_user_binding_vendor_id", "vendor_user_binding", ["vendor_id"])

    op.create_table(
        "recon_attendance_master",
        sa.Column("recon_id", sa.String(64), primary_key=True),
        sa.Column("user_uid", sa.String(64), nullable=False),
        sa.Column("vendor_id", sa.String(64), nullable=False),
        sa.Column("employee_name", sa.String(64)),
        sa.Column("work_date_local", sa.Date(), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("portal_shift_start", sa.DateTime(timezone=True)),
        sa.Column("portal_shift_end", sa.DateTime(timezone=True)),
        sa.Column("portal_plan_hours", sa.Numeric(4, 2)),
        sa.Column("clock_in_actual", sa.DateTime(timezone=True)),
        sa.Column("clock_out_actual", sa.DateTime(timezone=True)),
        sa.Column("raw_punch_count", sa.Integer(), server_default="0"),
        sa.Column("has_meal_punch", sa.Boolean(), server_default=sa.text("false")),
        sa.Column("dispute_status", sa.String(32), server_default="NONE"),
        sa.Column("engine_conclusion", sa.String(64)),
        sa.Column("action_required", sa.String(64)),
        sa.Column("final_settle_hours", sa.Numeric(4, 2)),
        sa.Column("portal_locked", sa.Boolean(), server_default=sa.text("false")),
        sa.Column("comparison_snapshot", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.UniqueConstraint("user_uid", "work_date_local", name="uq_recon_user_work_date"),
    )
    op.create_index("ix_recon_user_uid", "recon_attendance_master", ["user_uid"])
    op.create_index("ix_recon_vendor_id", "recon_attendance_master", ["vendor_id"])
    op.create_index("ix_recon_work_date", "recon_attendance_master", ["work_date_local"])
    op.create_index("ix_recon_dispute_status", "recon_attendance_master", ["dispute_status"])

    op.create_table(
        "recon_dispute_detail",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("recon_id", sa.String(64), nullable=False),
        sa.Column("claim_hours", sa.Numeric(4, 2)),
        sa.Column("claim_reason", sa.Text()),
        sa.Column("claim_in_time", sa.DateTime(timezone=True)),
        sa.Column("claim_out_time", sa.DateTime(timezone=True)),
        sa.Column("vendor_operator_id", sa.String(64)),
        sa.Column("idempotency_key", sa.String(128)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_dispute_recon_id", "recon_dispute_detail", ["recon_id"])

    op.create_table(
        "recon_audit_log",
        sa.Column("log_id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("recon_id", sa.String(64), nullable=False),
        sa.Column("operator_role", sa.String(32), nullable=False),
        sa.Column("operator_id", sa.String(64), nullable=False),
        sa.Column("action_type", sa.String(32), nullable=False),
        sa.Column("meal_break_compliant", sa.Boolean()),
        sa.Column("before_value", postgresql.JSONB()),
        sa.Column("after_value", postgresql.JSONB()),
        sa.Column("operator_ip", sa.String(64)),
        sa.Column("feishu_open_id", sa.String(64)),
        sa.Column("idempotency_key", sa.String(128)),
        sa.Column("request_id", sa.String(64)),
        sa.Column("payload_hash", sa.String(64)),
        sa.Column("note", sa.Text()),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("log_id"),
    )
    op.create_index("ix_audit_recon_id", "recon_audit_log", ["recon_id"])

    op.create_table(
        "portal_writeback_queue",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("recon_id", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), server_default="PENDING"),
        sa.Column("attempt_count", sa.Integer(), server_default="0"),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_writeback_recon_id", "portal_writeback_queue", ["recon_id"])

    op.execute(
        """
        CREATE OR REPLACE FUNCTION recon_audit_log_deny_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'recon_audit_log is insert-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_recon_audit_log_no_update
        BEFORE UPDATE OR DELETE ON recon_audit_log
        FOR EACH ROW EXECUTE FUNCTION recon_audit_log_deny_mutation();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_recon_audit_log_no_update ON recon_audit_log")
    op.execute("DROP FUNCTION IF EXISTS recon_audit_log_deny_mutation")
    op.drop_table("portal_writeback_queue")
    op.drop_table("recon_audit_log")
    op.drop_table("recon_dispute_detail")
    op.drop_table("recon_attendance_master")
    op.drop_table("vendor_user_binding")
    op.drop_table("user_identity_map")
    op.drop_table("vendor_master")
