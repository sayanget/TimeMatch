from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_SQLITE = f"sqlite:///{(_PROJECT_ROOT / 'arm_dev.db').as_posix()}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = _DEFAULT_SQLITE
    app_host: str = "0.0.0.0"
    app_port: int = 9090
    app_timezone: str = "America/Los_Angeles"
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_verification_token: str = ""
    portal_api_base_url: str = "http://localhost:9001"
    attendance_api_base_url: str = "http://localhost:9002"
    portal_writeback_enabled: bool = True
    # portal: mock | otws
    portal_provider: str = "mock"
    otws_base_url: str = "https://otws-us.igofoex.com"
    otws_bearer_token: str = ""
    otws_session_cookie: str = ""
    otws_time_zone: str = "-7"
    otws_default_worker_ids: str = ""
    otws_page_size: int = 50
    otws_max_pages: int = 20
    # 按工号反查 worker_id 时最多翻页数（查询区间内）
    otws_resolve_max_pages: int = 8
    # 回溯反查时最多翻页（避免 90 天 × 50 页导致请求超时）
    otws_resolve_lookback_max_pages: int = 12
    # 查询区间内未命中时，向前扩展天数再反查 worker_id（如 WE026778 仅历史考勤有记录）
    otws_resolve_lookback_days: int = 90
    # 派遣 pageList 用 supplier_employee_number 服务端筛工号（1 次请求即可，勿全量翻页）
    otws_dispatch_resolve_use_worker_no_filter: bool = True
    # 补派遣下拉选项 SQLite 缓存（命中后不再请求 OTWS）
    otws_dispatch_options_cache_enabled: bool = True
    otws_dispatch_options_cache_ttl_seconds: int = 86400
    # 工号→worker_id 内存缓存 TTL（秒），命中后不再请求 OTWS
    otws_identity_memory_ttl_seconds: int = 86400
    # 启动时从 user_identity_map 预热工号↔worker_id 内存缓存
    identity_warm_memory_on_startup: bool = True
    # 预览/对比查询结果写入数据库
    query_log_persist_enabled: bool = True
    # 查询时优先读本地库，未命中再请求 OTWS/考勤机
    query_cache_read_enabled: bool = True
    otws_request_timeout: float = 30.0
    # attendance/page 筛选（与浏览器 curl 一致；confirm 留空=不过滤）
    otws_attend_status: str = "NORMAL,ABNORMAL,NO_ATTENDANCE"
    otws_attend_confirm_status: str = ""
    # 账号密码登录时依次尝试的 API 路径（逗号分隔）
    otws_login_paths: str = "/api/v2/login,/api/v2/auth/login,/api/v2/user/login,/api/v2/account/login"
    # sync_attendance 默认仓库（与门户「更新考勤」一致，如 8）
    otws_default_warehouse_code: str = "8"

    # attendance: mock | zkeco
    attendance_provider: str = "mock"
    zkeco_base_url: str = "https://oehr-zkeco-us.igofoex.com"
    zkeco_session_id: str = ""
    zkeco_csrf_token: str = ""
    zkeco_extra_cookie: str = ""
    zkeco_default_pins: str = ""
    zkeco_dept_ids: str = "197"
    # 部门筛选是否包含子部门（对应 isContainChild=1）
    zkeco_dept_contain_children: bool = True
    # original_records jqGrid POST body 的 sidx（浏览器预览为 DeptID）
    zkeco_original_records_sidx: str = "DeptID"
    zkeco_data_source: str = "original_records"  # original_records | transactions
    zkeco_max_pages: int = 5
    zkeco_request_timeout: float = 30.0
    # 凌晨打卡归前一工作日：本地时间 < cutoff 算前一天（如 01:45 算上一 work_date）
    zkeco_work_day_cutoff_enabled: bool = True
    zkeco_work_day_cutoff_hour: int = 6
    # 门户 vs 考勤机对比容差
    compare_time_tolerance_minutes: int = 15
    compare_hours_threshold: float = 0.25
    # 单日考勤打卡低于此次数时提示缺签到表，并按此次数展示补签占位格
    compare_min_punches_sign_sheet: int = 4
    # 查询结束日向后延伸天数（晚班次日凌晨下班打卡）
    query_end_date_extend_days: int = 1
    # 批量对比：工号上限与并发（仅工号列表）
    batch_compare_max_workers: int = 50
    batch_compare_concurrency: int = 3
    # 对接 OTWS 时批量并发上限（门户易对并发返回 403，默认 1）
    batch_compare_otws_max_concurrency: int = 1
    # OTWS 请求最小间隔（秒），批量/串行锁下相邻两次 POST 的间隔
    otws_min_request_interval_seconds: float = 0.3
    # 扫码登录（Playwright）
    otws_qr_login_timeout_seconds: int = 180
    otws_qr_headless: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
