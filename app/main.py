from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from loguru import logger

from app.api.v1.auth_setup import router as auth_setup_router
from app.api.v1.health import router as health_router
from app.api.v1.identity import router as identity_router
from app.api.v1.ingestion import router as ingestion_router
from app.api.v1.otws_auth import router as otws_auth_router
from app.api.v1.zkeco_auth import router as zkeco_auth_router
from app.api.v1.reconciliation import router as reconciliation_router
from app.config import get_settings
from app.db.init_db import ensure_schema, tables_exist
from app.db.session import SessionLocal
from app.services.ingestion import ingest_day


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if settings.database_url.startswith("sqlite"):
        ensure_schema()
        logger.info("SQLite schema ready: {}", settings.database_url)
        providers_live = (
            settings.attendance_provider.lower() == "zkeco"
            or settings.portal_provider.lower() == "otws"
        )
        if not providers_live and not _has_recon_rows():
            db = SessionLocal()
            try:
                ids = ingest_day(db)
            finally:
                db.close()
            logger.info("Seeded demo data: {} recon records", len(ids))
    if settings.identity_warm_memory_on_startup:
        from app.services.worker_resolve import warm_identity_memory_from_db

        warm_identity_memory_from_db()
    yield


def _has_recon_rows() -> bool:
    from app.models.recon import ReconAttendanceMaster

    db = SessionLocal()
    try:
        return db.query(ReconAttendanceMaster).limit(1).first() is not None
    finally:
        db.close()


app = FastAPI(
    title="ARM - 劳务考勤核对中台",
    description="Attendance Reconciliation Middleware",
    version="0.1.0",
    lifespan=lifespan,
)

_STATIC = Path(__file__).resolve().parent / "static"


@app.get("/", include_in_schema=False)
def attendance_ui():
    from app.services.auth_gate import get_auth_readiness

    if not get_auth_readiness(verify=None).get("can_enter"):
        return RedirectResponse(url="/login", status_code=302)
    return FileResponse(_STATIC / "attendance.html")


@app.get("/login", include_in_schema=False)
def login_ui():
    from app.services.auth_gate import get_auth_readiness

    if get_auth_readiness(verify=None).get("can_enter"):
        return RedirectResponse(url="/", status_code=302)
    return FileResponse(_STATIC / "login.html")


app.include_router(health_router)
app.include_router(auth_setup_router)
app.include_router(otws_auth_router)
app.include_router(zkeco_auth_router)
app.include_router(identity_router)
app.include_router(ingestion_router)
app.include_router(reconciliation_router)
