from datetime import date, datetime

from sqlalchemy import Date, DateTime, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class VendorMaster(Base):
    __tablename__ = "vendor_master"

    vendor_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    vendor_name: Mapped[str] = mapped_column(String(128), nullable=False)
    feishu_tenant_scope: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserIdentityMap(Base):
    __tablename__ = "user_identity_map"
    __table_args__ = (UniqueConstraint("source_system", "external_id", name="uq_identity_source_external"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_uid: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_system: Mapped[str] = mapped_column(String(32), nullable=False)  # PORTAL | ATTENDANCE | FEISHU
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    employee_name: Mapped[str | None] = mapped_column(String(64))
    effective_from: Mapped[date | None] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VendorUserBinding(Base):
    __tablename__ = "vendor_user_binding"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_uid: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    vendor_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    supervisor_feishu_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
