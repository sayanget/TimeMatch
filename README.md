# ARM — 劳务考勤核对中台

Attendance Reconciliation Middleware：打通门户排班、物理考勤与飞书劳务端，完成异议仲裁与门户写回锁定。

## 无 Docker 本地测试（推荐）

使用 **SQLite** 文件库 `arm_dev.db`，无需 Postgres / Docker。

```powershell
cd "d:\project\劳务核对"

# 首次：虚拟环境 + 依赖
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt

# 启动（自动建表 + 写入 Mock 演示数据）
python scripts\run_dev.py
```

或双击 **`启动.bat`**（推荐，含首次环境初始化与自动打开浏览器），亦可使用 **`run_dev.bat`**。

启动后访问（默认 `0.0.0.0:9090`，局域网可用本机 IP）：

- 考勤查询：<http://127.0.0.1:9090/>
- 健康检查：<http://127.0.0.1:9090/health>
- API 文档：<http://127.0.0.1:9090/docs>

首次启动会在当前目录生成 `arm_dev.db`，并自动 seed 张三（缺出卡）、李四、王五（无排班）等 Mock 记录。

### 浏览器 / Swagger 快速测

1. 打开 <http://127.0.0.1:9090/docs>
2. `GET /api/v1/reconciliation/compare-result` → `user_uid=UID-001`，`work_date` 填今天
3. 用返回的 `recon_id`（如 `REC20260527_UID001`）走 `disputes` → `supervisor-confirm` → `writeback`

### PowerShell 示例（今天日期）

```powershell
$today = (Get-Date).ToString("yyyy-MM-dd")
Invoke-RestMethod "http://127.0.0.1:9090/api/v1/reconciliation/compare-result?user_uid=UID-001&work_date=$today"
```

仅初始化数据库（不启动服务）：`python scripts\init_db.py`

---

## 使用 PostgreSQL（可选）

```bash
docker compose -p arm up -d
# .env 中设置 DATABASE_URL=postgresql://arm:arm@localhost:5432/arm
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 9090
```

## 阶段能力（P0–P6）

| 阶段 | 能力 |
|------|------|
| P0 | 库表、身份映射、审计日志 |
| P1 | Mock 门户/考勤、`POST /api/v1/ingestion/run-daily` |
| P2 | 对账引擎 A–E、`scripts/run_batch_engine.py` |
| P3 | `GET /api/v1/reconciliation/compare-result` |
| P4 | `POST /api/v1/reconciliation/webhooks/feishu-bitable` |
| P5 | `POST /api/v1/reconciliation/supervisor-confirm` |
| P6 | `POST /api/v1/reconciliation/writeback` |

## 配置

见 `.env.example`。默认 `DATABASE_URL=sqlite:///./arm_dev.db`。

### 对接 ZKTeco 考勤（iclock）

1. 复制 `.env.example` → `.env`，设置：
   ```env
   ATTENDANCE_PROVIDER=zkeco
   ZKECO_SESSION_ID=你的sessionid
   ZKECO_CSRF_TOKEN=你的csrftoken
   ZKECO_EXTRA_COOKIE=dept_ids=197; ComeTime=2026-05-24; ...
   ZKECO_DEFAULT_PINS=WE013207
   ```
   凭证从浏览器 F12 → 复制 curl 里 `-b` 的 cookie（**不要提交到 Git**）。

2. 联调预览：
   ```powershell
   python scripts\test_zkeco.py WE013207 2026-05-24 2026-05-25
   ```
   或启动服务后访问：
   `GET /api/v1/ingestion/zkeco/preview?pin=WE013207&start_date=2026-05-24&end_date=2026-05-25`

3. 在 `user_identity_map` 中把 `source_system=ATTENDANCE` 的 `external_id` 设为员工 PIN（如 `WE013207`），再执行 `POST /api/v1/ingestion/run-daily`。

**跨日班次**：默认 `ZKECO_WORK_DAY_CUTOFF_HOUR=6`，凌晨 6 点前的打卡归入前一 `work_date`（如 5-24 的 `01:45` → `work_date=2026-05-23`；5-25 的 `02:06` → `work_date=2026-05-24`）。可在 `.env` 关闭或调整小时数。

### 对接 OTWS 门户排班

1. `.env` 设置：
   ```env
   PORTAL_PROVIDER=otws
   OTWS_BEARER_TOKEN=你的Bearer令牌
   OTWS_TIME_ZONE=-7
   OTWS_DEFAULT_WORKER_IDS=1996629657037832192
   ```
   `worker_id` 与 `worker_no`（如 `WE013207`）身份映射示例已写入 seed：`PORTAL` → `1996629657037832192`，`ATTENDANCE` → `WE013207`。

2. 预览接口：
   `GET /api/v1/ingestion/portal/preview?worker_id=1996629657037832192&worker_no=WE013207&start_date=2026-05-24&end_date=2026-05-25`

   或脚本：`python scripts\test_otws.py 1996629657037832192 2026-05-24 2026-05-25`

3. 启动后打开 <http://127.0.0.1:9090/>，切换到 **「仅门户」** 或 **「对比」** 标签查询。

4. **手动更新考勤（sync_attendance）** — 与门户「更新考勤」按钮相同：
   - 页面：**「门户同步」** 标签，选择时间段、仓库 `warehouse_code`（默认 `8`），可选限定工号。
   - API：`POST /api/v1/ingestion/portal/sync-attendance`
     ```json
     {
       "start_date": "2026-05-25",
       "end_date": "2026-05-27",
       "warehouse_code": "8",
       "wp_code": "",
       "work_group": "",
       "worker_no": "WE013207"
     }
     ```
   - 脚本：`python scripts\test_otws_sync.py 2026-05-25 2026-05-27 WE013207`（工号可选，留空=仓库全员）

解析字段包括：`attend_date`、`on_work_time` / `off_work_time`、`cal_on_work_time` / `cal_off_work_time`、`workh`、`attend_status`、`abnormal_cause` 等。

### OTWS 登录页（凭证配置）

访问 <http://127.0.0.1:9090/login>，支持：

- **扫码登录**（Playwright 打开门户登录页，自动截取二维码；扫码成功后抓取 `token` / `SESSION` / `acw_tc` 写入 `.env`）
- **粘贴 curl**（`current_user_info` 或 `attendance/page`）
- 账号密码 / 手动填写

扫码登录首次需安装（**必须用项目 `.venv` 里的 Python**，系统 PATH 里没有 `playwright` 命令）：

```powershell
cd "D:\project\劳务核对"
.\.venv\Scripts\pip.exe install playwright
.\.venv\Scripts\python.exe -m playwright install chromium
```

或双击 `scripts\install_playwright.bat`，或：

```powershell
.\.venv\Scripts\python.exe scripts\install_playwright.py
```

可选 `.env`：`OTWS_QR_HEADLESS=false` 可在本地弹出浏览器窗口便于调试。

### 工号 → worker_id（避免重复翻页 OTWS）

对比/门户/同步统一走 **`resolve_portal_worker_id()`**，顺序为：

1. **内存缓存**（默认 24h，`OTWS_IDENTITY_MEMORY_TTL_SECONDS`）
2. **SQLite `user_identity_map`**（种子或首次 API 成功后写入）
3. **OTWS API**（仅未命中；含 `OTWS_RESOLVE_LOOKBACK_DAYS` 回溯）

预热或排查：`GET /api/v1/identity/portal-worker-id?worker_no=WE026778`

首次解析成功后，同一人再次查询 **不再依赖查询日期区间**，也不会因窄区间翻页失败。

### 查询历史落库与本地优先

- 每次 **对比 / 批量核对 / 仅门户 / 仅考勤机** 成功后写入 `ingestion_query_log` + `ingestion_query_day`。
- **默认先查本地库**（相同工号/PIN、日期区间、查询类型），命中则直接返回，**不再请求 OTWS/考勤机**。
- 批量核对另按工号各存一条 `compare`，点「单人详情」同样走本地优先。
- 需要重新拉数时：页面勾选 **「强制刷新」**，或 API 传 `force_refresh=true`。

### 批量核对（工号列表）

- 页面：**「批量核对」** 标签，每行一个工号（或逗号分隔），选择日期后 **批量对比**。
- API：
  - `POST /api/v1/ingestion/compare/batch/preview`
    ```json
    { "worker_nos": ["WE013207", "WE013191"], "start_date": "2026-05-24", "end_date": "2026-05-26" }
    ```
  - `POST /api/v1/ingestion/compare/batch/export` — body 为 preview 返回的 `data`（含 `workers[]`）
- 配置：`BATCH_COMPARE_MAX_WORKERS`（默认 50）、`BATCH_COMPARE_CONCURRENCY`（默认 3，并发拉 OTWS/ZKTeco）
- 每人返回显式 **`portal`** 区块：`records`（门户考勤列表）、`by_work_date`（每日有无）、`record_count` / `missing_days` 等；按日 `days[]` 含 `has_portal`
- Excel 增加 **「门户记录」** 工作表

- 关闭落库：`.env` 设置 `QUERY_LOG_PERSIST_ENABLED=false`
- 关闭读缓存（仍落库）：`QUERY_CACHE_READ_ENABLED=false`
- 列表：`GET /api/v1/ingestion/query-logs?worker_no=WE026778`
- 详情：`GET /api/v1/ingestion/query-logs/{id}`（含完整 `payload`）
