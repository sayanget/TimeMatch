from sqlalchemy import select

from sqlalchemy.orm import Session



from app.models.identity import UserIdentityMap, VendorUserBinding





def _user_uid_for_worker_no(worker_no: str) -> str:

    return f"UID-{(worker_no or '').strip().upper()}"





def lookup_portal_worker_id_by_worker_no(db: Session, worker_no: str) -> str | None:

    """ATTENDANCE 工号 → PORTAL worker_id（本地身份表，O(1)）。"""

    no = (worker_no or "").strip().upper()

    if not no:

        return None

    user_uid = _user_uid_for_worker_no(no)

    row = db.execute(

        select(UserIdentityMap.external_id).where(

            UserIdentityMap.user_uid == user_uid,

            UserIdentityMap.source_system == "PORTAL",

        )

    ).scalar_one_or_none()

    if row:

        return str(row).strip() or None

    # 兼容旧数据：仅 ATTENDANCE 行、通过 user_uid 关联

    uid = resolve_user_uid(db, "ATTENDANCE", no)

    if not uid:

        return None

    row = db.execute(

        select(UserIdentityMap.external_id).where(

            UserIdentityMap.user_uid == uid,

            UserIdentityMap.source_system == "PORTAL",

        )

    ).scalar_one_or_none()

    return str(row).strip() if row else None





def upsert_worker_portal_link(

    db: Session,

    *,

    worker_no: str,

    portal_worker_id: str,

    employee_name: str | None = None,

) -> str:

    """写入/更新 工号 ↔ worker_id 映射，返回 user_uid。"""

    no = (worker_no or "").strip().upper()

    wid = str(portal_worker_id or "").strip()

    if not no or not wid:

        raise ValueError("worker_no and portal_worker_id required")

    user_uid = _user_uid_for_worker_no(no)

    name = (employee_name or "").strip() or None



    for source, external_id in (("ATTENDANCE", no), ("PORTAL", wid)):

        row = db.execute(

            select(UserIdentityMap).where(

                UserIdentityMap.source_system == source,

                UserIdentityMap.external_id == external_id,

            )

        ).scalar_one_or_none()

        if row:

            row.user_uid = user_uid

            if name and source == "ATTENDANCE":

                row.employee_name = name

        else:

            db.add(

                UserIdentityMap(

                    user_uid=user_uid,

                    source_system=source,

                    external_id=external_id,

                    employee_name=name if source == "ATTENDANCE" else None,

                )

            )

    if name:

        portal = db.execute(

            select(UserIdentityMap).where(

                UserIdentityMap.source_system == "PORTAL",

                UserIdentityMap.external_id == wid,

            )

        ).scalar_one_or_none()

        if portal and not portal.employee_name:

            portal.employee_name = name

    return user_uid





def resolve_user_uid(db: Session, source_system: str, external_id: str) -> str | None:

    row = db.execute(

        select(UserIdentityMap.user_uid).where(

            UserIdentityMap.source_system == source_system,

            UserIdentityMap.external_id == external_id,

        )

    ).scalar_one_or_none()

    return row





def get_vendor_for_user(db: Session, user_uid: str) -> str | None:

    return db.execute(

        select(VendorUserBinding.vendor_id)

        .where(VendorUserBinding.user_uid == user_uid)

        .order_by(VendorUserBinding.id.desc())

        .limit(1)

    ).scalar_one_or_none()


