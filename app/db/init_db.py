from sqlalchemy import inspect

from app.db.session import Base, engine
from app.models import (  # noqa: F401 — register tables
    IngestionQueryDay,
    IngestionQueryLog,
    PortalWritebackQueue,
    ReconAttendanceMaster,
    ReconAuditLog,
    ReconDisputeDetail,
    UserIdentityMap,
    VendorMaster,
    VendorUserBinding,
    OtwsOptionsCache,
)


def ensure_schema() -> None:
    Base.metadata.create_all(bind=engine)


def tables_exist() -> bool:
    return bool(inspect(engine).get_table_names())
