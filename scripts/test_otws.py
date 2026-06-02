"""测试 OTWS 门户考勤: python scripts/test_otws.py 1996629657037832192 2026-05-24 2026-05-25"""
import json
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)


def main() -> None:
    if len(sys.argv) < 4:
        print("Usage: python scripts/test_otws.py <worker_id> <start_date> [end_date] [worker_no]")
        sys.exit(1)

    worker_id = sys.argv[1]
    start = date.fromisoformat(sys.argv[2])
    end = date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else start
    worker_no = sys.argv[4] if len(sys.argv) > 4 else None

    from app.adapters.otws_client import OtwsClientError
    from app.adapters.portal import OtwsPortalAdapter, portal_shift_to_dict

    adapter = OtwsPortalAdapter()
    try:
        shifts = adapter.fetch_shifts_range(
            start,
            end,
            worker_id_list=[worker_id],
            worker_no=worker_no,
        )
    except OtwsClientError as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)

    print(f"=== parsed {len(shifts)} shift(s) ===")
    for s in shifts:
        print(json.dumps(portal_shift_to_dict(s), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
