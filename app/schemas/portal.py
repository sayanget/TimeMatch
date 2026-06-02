from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class PortalSyncAttendanceRequest(BaseModel):
    """对应 OTWS POST /api/v2/attendance/sync_attendance 请求体。"""

    start_date: date
    end_date: date
    warehouse_code: str | None = Field(
        None, description="仓库编码，默认取 OTWS_DEFAULT_WAREHOUSE_CODE"
    )
    wp_code: str = ""
    work_group: str = ""
    worker_id_list: list[str] = Field(default_factory=list)
    worker_name_list: list[str] = Field(default_factory=list)
    worker_no: str | None = Field(
        None, description="工号；若提供且 worker_id_list 为空，将解析为 worker_id_list"
    )
    worker_id: str | None = Field(
        None, description="门户 worker_id；与 worker_no 二选一或同时提供（以 worker_no 解析为准）"
    )


class PortalSyncAttendanceResult(BaseModel):
    start_date: str
    end_date: str
    warehouse_code: str
    wp_code: str
    work_group: str
    worker_id_list: list[str]
    worker_name_list: list[str]
    otws_code: int | str | None = None
    otws_message: str | None = None
    otws_data: dict | list | str | int | float | bool | None = None


class PortalReCheckInRequest(BaseModel):
    """
    OTWS POST /api/v2/attendance/re_check_in — 列表页「补签」弹窗提交。

    check_in_type: ON_WORK 首打卡 / OFF_WORK 末打卡。
    attendance_id 与 attendance_ids 二选一（门户 body 为数组 attendance_ids）。
    """

    attendance_id: str | None = Field(None, description="单日考勤行 id（attendance/page 的 id）")
    attendance_ids: list[str] = Field(default_factory=list)
    check_in_date: date
    check_in_time: str = Field(..., description="补签时间，如 16:30 或 16:30:00")
    check_in_type: Literal["ON_WORK", "OFF_WORK"]
    reason: str = Field(..., description="补签原因，如「忘记打卡」")
    remark: str = ""
    worker_id: str | None = Field(None, description="可选，用于构造 Referer")
    worker_no: str | None = Field(None, description="可选，用于构造 Referer")


class PortalReCheckInResult(BaseModel):
    otws_code: int | str | None = None
    otws_message: str | None = None
    otws_data: dict | list | str | int | float | bool | None = None
    request_body: dict


class PortalDispatchSaveRequest(BaseModel):
    """
    OTWS POST /api/v2/tmp_worker_disp/saveOrUpdate — 临时工单日派遣新增/更新。

    template 通常来自对比结果 day.dispatch_save.template；缺失字段可放 overrides。
    """

    work_date: date
    worker_no: str
    worker_id: str | None = None
    punch_role: Literal["first", "last"] | None = Field(
        None, description="首卡/末卡入口，仅用于日志"
    )
    save_type: Literal["add", "update"] = "add"
    template: dict = Field(default_factory=dict, description="预填模板（pageList 解析）")
    overrides: dict = Field(default_factory=dict, description="覆盖 template 中的字段")


class PortalDispatchSaveResult(BaseModel):
    otws_code: int | str | None = None
    otws_message: str | None = None
    otws_data: dict | list | str | int | float | bool | None = None
    request_body: dict
