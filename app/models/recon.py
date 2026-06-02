from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Date, DateTime, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class ReconAttendanceMaster(Base):
    __tablename__ = "recon_attendance_master"
    __table_args__ = (UniqueConstraint("user_uid", "work_date_local", name="uq_recon_user_work_date"),)

    recon_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_uid: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    vendor_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    employee_name: Mapped[str | None] = mapped_column(String(64))
    work_date_local: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="America/Los_Angeles")

    portal_shift_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    portal_shift_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    portal_plan_hours: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))

    clock_in_actual: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    clock_out_actual: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    raw_punch_count: Mapped[int] = mapped_column(Integer, default=0)
    has_meal_punch: Mapped[bool] = mapped_column(default=False)

    dispute_status: Mapped[str] = mapped_column(String(32), default="NONE", index=True)
    engine_conclusion: Mapped[str | None] = mapped_column(String(64))
    action_required: Mapped[str | None] = mapped_column(String(64))
    final_settle_hours: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))

    portal_locked: Mapped[bool] = mapped_column(default=False)
    comparison_snapshot: Mapped[dict | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ReconDisputeDetail(Base):
    __tablename__ = "recon_dispute_detail"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    recon_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    claim_hours: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    claim_reason: Mapped[str | None] = mapped_column(Text)
    claim_in_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_out_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    vendor_operator_id: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
