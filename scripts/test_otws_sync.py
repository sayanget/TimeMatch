"""试调 OTWS sync_attendance。用法:
  python scripts/test_otws_sync.py 2026-05-25 2026-05-27 [worker_no]
"""
from __future__ import annotations

import sys
from datetime import date

from app.adapters.otws_client import OtwsClient, OtwsClientError
from app.config import get_settings


def main() -> None:
    if len(sys.argv) < 3:
        print(__doc__.strip())
        sys.exit(1)
    start = date.fromisoformat(sys.argv[1])
    end = date.fromisoformat(sys.argv[2])
    worker_no = sys.argv[3].strip() if len(sys.argv) > 3 else ""

    get_settings.cache_clear()
    s = get_settings()
    client = OtwsClient()
    worker_ids: list[str] = []
    if worker_no:
        wid = client.resolve_worker_id(worker_no, start_date=start, end_date=end)
        if not wid:
            print(f"worker_no not found: {worker_no}")
            sys.exit(2)
        worker_ids = [wid]
        print(f"resolved {worker_no} -> {wid}")

    try:
        payload = client.sync_attendance(
            start_date=start,
            end_date=end,
            warehouse_code=s.otws_default_warehouse_code,
            worker_id_list=worker_ids,
        )
    except OtwsClientError as exc:
        print(f"ERROR: {exc}")
        sys.exit(2)
    print("OK:", payload)


if __name__ == "__main__":
    main()
