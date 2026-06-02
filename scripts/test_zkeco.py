"""测试 ZKTeco 考勤拉取: python scripts/test_zkeco.py WE013207 2026-05-24 2026-05-25"""
import json
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

# 测试前请在 .env 中设置 ATTENDANCE_PROVIDER=zkeco 与 ZKECO_SESSION_ID 等


def main() -> None:
    if len(sys.argv) < 3:
        print("Usage: python scripts/test_zkeco.py <PIN> <start_date> [end_date]")
        sys.exit(1)

    pin = sys.argv[1]
    start = date.fromisoformat(sys.argv[2])
    end = date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else start

    from app.adapters.attendance import ZkecoAttendanceAdapter
    from app.adapters.zkeco_client import ZkecoClient, ZkecoClientError

    client = ZkecoClient()
    try:
        payload = client.fetch_original_records(pin=pin, start_date=start, end_date=end)
        print("=== raw payload (truncated) ===")
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:4000])

        adapter = ZkecoAttendanceAdapter()
        rows, records = adapter.fetch_pin_range(pin, start, end)
        print(f"\n=== parsed rows: {len(rows)} ===")
        if rows:
            print("first row keys:", list(rows[0].keys()))
        print("\n=== aggregated by day ===")
        if records:
            for r in records:
                print(
                    f"  {r.work_date} {r.employee_name} first={r.first_punch} last={r.last_punch} "
                    f"count={len(r.raw_punches)} meal={r.has_meal_punch}"
                )
        else:
            print("(no punches parsed — check field mapping in zkeco_client.py)")
    except ZkecoClientError as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
