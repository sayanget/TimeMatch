from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class ApiResponse(BaseModel):
    code: int = 200
    message: str = "success"


class DisputeSubmitRequest(BaseModel):
    recon_id: str
    vendor_id: str
    claim_hours: Decimal | None = None
    claim_reason: str
    vendor_operator_id: str
    idempotency_key: str
    claim_in_time: datetime | None = None
    claim_out_time: datetime | None = None


class SupervisorConfirmRequest(BaseModel):
    recon_id: str
    supervisor_feishu_id: str
    actual_in: datetime
    actual_out: datetime
    meal_break_taken: bool
    meal_break_attestation: bool = Field(
        ...,
        description="Required attestation when shift > 5h without physical meal punch",
    )
    idempotency_key: str | None = None


class WritebackRequest(BaseModel):
    recon_id: str


class FeishuBitableWebhookPayload(BaseModel):
    recon_id: str
    vendor_id: str
    claim_reason: str = "Feishu bitable dispute trigger"
    claim_hours: Decimal | None = Decimal("8.0")
    vendor_operator_id: str = "feishu_webhook"
    idempotency_key: str | None = None


class CompareResultData(BaseModel):
    recon_id: str
    employee_name: str | None
    vendor_name: str
    comparison_matrix: dict
    engine_conclusion: str | None
    action_required: str | None
    dispute_status: str
    final_settle_hours: float | None
    portal_locked: bool


class CompareResultResponse(ApiResponse):
    data: CompareResultData
