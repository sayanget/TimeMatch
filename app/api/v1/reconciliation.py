from datetime import date

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.reconciliation import (
    CompareResultData,
    CompareResultResponse,
    DisputeSubmitRequest,
    FeishuBitableWebhookPayload,
    SupervisorConfirmRequest,
    WritebackRequest,
)
from app.services.compare import build_compare_result
from app.services.dispute import submit_dispute
from app.services.supervisor import supervisor_confirm
from app.services.writeback import execute_writeback_and_lock

router = APIRouter(prefix="/api/v1/reconciliation", tags=["reconciliation"])


@router.get("/compare-result", response_model=CompareResultResponse)
def compare_result(
    recon_id: str | None = None,
    user_uid: str | None = None,
    work_date: date | None = None,
    db: Session = Depends(get_db),
):
    data = build_compare_result(db, recon_id=recon_id, user_uid=user_uid, work_date=work_date)
    return CompareResultResponse(data=CompareResultData(**data))


@router.post("/disputes")
def create_dispute(body: DisputeSubmitRequest, request: Request, db: Session = Depends(get_db)):
    record = submit_dispute(
        db,
        recon_id=body.recon_id,
        vendor_id=body.vendor_id,
        claim_hours=body.claim_hours,
        claim_reason=body.claim_reason,
        vendor_operator_id=body.vendor_operator_id,
        idempotency_key=body.idempotency_key,
        claim_in_time=body.claim_in_time,
        claim_out_time=body.claim_out_time,
        operator_ip=request.client.host if request.client else None,
    )
    return {"code": 200, "message": "success", "data": {"recon_id": record.recon_id, "dispute_status": record.dispute_status}}


@router.post("/supervisor-confirm")
def confirm_supervisor(body: SupervisorConfirmRequest, request: Request, db: Session = Depends(get_db)):
    record = supervisor_confirm(
        db,
        recon_id=body.recon_id,
        supervisor_feishu_id=body.supervisor_feishu_id,
        actual_in=body.actual_in,
        actual_out=body.actual_out,
        meal_break_taken=body.meal_break_taken,
        meal_break_attestation=body.meal_break_attestation,
        operator_ip=request.client.host if request.client else None,
        idempotency_key=body.idempotency_key,
    )
    return {"code": 200, "message": "success", "data": {"recon_id": record.recon_id, "dispute_status": record.dispute_status}}


@router.post("/writeback")
def writeback(body: WritebackRequest, db: Session = Depends(get_db)):
    record = execute_writeback_and_lock(db, body.recon_id)
    return {
        "code": 200,
        "message": "success",
        "data": {"recon_id": record.recon_id, "dispute_status": record.dispute_status, "portal_locked": record.portal_locked},
    }


@router.post("/webhooks/feishu-bitable")
def feishu_bitable_webhook(body: FeishuBitableWebhookPayload, request: Request, db: Session = Depends(get_db)):
    idem = body.idempotency_key or f"feishu-{body.recon_id}-{body.vendor_id}"
    record = submit_dispute(
        db,
        recon_id=body.recon_id,
        vendor_id=body.vendor_id,
        claim_hours=body.claim_hours,
        claim_reason=body.claim_reason,
        vendor_operator_id=body.vendor_operator_id,
        idempotency_key=idem,
        operator_ip=request.client.host if request.client else None,
    )
    return {"code": 200, "message": "dispute accepted", "data": {"recon_id": record.recon_id}}
