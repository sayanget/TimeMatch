"""预览/对比查询历史（完整 JSON + 按日索引）。"""

from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class IngestionQueryLog(Base):
    __tablename__ = "ingestion_query_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    query_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    pin: Mapped[str | None] = mapped_column(String(64), index=True)
    worker_no: Mapped[str | None] = mapped_column(String(64), index=True)
    worker_id: Mapped[str | None] = mapped_column(String(64), index=True)
    employee_name: Mapped[str | None] = mapped_column(String(128))
    start_date: Mapped[date | None] = mapped_column(Date, index=True)
    end_date: Mapped[date | None] = mapped_column(Date, index=True)
    fetch_end_date: Mapped[date | None] = mapped_column(Date)
    day_count: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict | None] = mapped_column(JSON)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    days: Mapped[list["IngestionQueryDay"]] = relationship(
        back_populates="query_log", cascade="all, delete-orphan"
    )


class IngestionQueryDay(Base):
    __tablename__ = "ingestion_query_day"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    query_log_id: Mapped[int] = mapped_column(
        ForeignKey("ingestion_query_log.id", ondelete="CASCADE"), index=True, nullable=False
    )
    work_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    match_status: Mapped[str | None] = mapped_column(String(32), index=True)
    diffs_text: Mapped[str | None] = mapped_column(Text)
    day_payload: Mapped[dict] = mapped_column(JSON, nullable=False)

    query_log: Mapped["IngestionQueryLog"] = relationship(back_populates="days")
