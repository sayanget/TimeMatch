import hashlib
import json
from typing import Any

from sqlalchemy.orm import Session

from app.core.enums import OperatorRole
from app.models.audit import ReconAuditLog


def _hash_payload(data: dict[str, Any] | None) -> str | None:
    if not data:
        return None
    raw = json.dumps(data, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def append_audit(
    db: Session,
    *,
    recon_id: str,
    operator_role: OperatorRole | str,
    operator_id: str,
    action_type: str,
    before_value: dict[str, Any] | None = None,
    after_value: dict[str, Any] | None = None,
    meal_break_compliant: bool | None = None,
    operator_ip: str | None = None,
    feishu_open_id: str | None = None,
    idempotency_key: str | None = None,
    request_id: str | None = None,
    note: str | None = None,
) -> ReconAuditLog:
    entry = ReconAuditLog(
        recon_id=recon_id,
        operator_role=str(operator_role),
        operator_id=operator_id,
        action_type=action_type,
        meal_break_compliant=meal_break_compliant,
        before_value=before_value,
        after_value=after_value,
        operator_ip=operator_ip,
        feishu_open_id=feishu_open_id,
        idempotency_key=idempotency_key,
        request_id=request_id,
        payload_hash=_hash_payload(after_value or before_value),
        note=note,
    )
    db.add(entry)
    return entry
