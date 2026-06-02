"""解析 re_check_in curl: python scripts/test_re_check_in_curl.py [curl文件]"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.adapters.otws_client import build_re_check_in_body, parse_re_check_in_curl

SAMPLE = r"""
curl 'https://otws-us.igofoex.com/api/v2/attendance/re_check_in' \
  -H 'Authorization: Bearer eyJ.test.token' \
  -b 'SESSION=abc; acw_tc=def' \
  --data-raw '{"attendance_ids":["2059349268828782595"],"checked_date_time":"2026-05-25 16:30:00","reason":"忘记打卡","check_in_type":"ON_WORK","check_in_time":"16:30","check_in_date":"2026-05-25","remark":""}'
"""


def main() -> None:
    text = Path(sys.argv[1]).read_text(encoding="utf-8") if len(sys.argv) > 1 else SAMPLE
    parsed = parse_re_check_in_curl(text)
    print("=== parse_re_check_in_curl ===")
    print("url:", parsed["request_url"])
    print("body:", json.dumps(parsed["body"], ensure_ascii=False, indent=2))
    print("field_docs:", parsed["field_docs"])

    body = parsed["body"]
    rebuilt = build_re_check_in_body(
        attendance_ids=body["attendance_ids"],
        check_in_date=__import__("datetime").date.fromisoformat(body["check_in_date"]),
        check_in_time=body["check_in_time"],
        check_in_type=body["check_in_type"],
        reason=body["reason"],
        remark=body.get("remark") or "",
    )
    print("\n=== build_re_check_in_body (rebuilt) ===")
    print(json.dumps(rebuilt, ensure_ascii=False, indent=2))
    assert rebuilt == body, (rebuilt, body)
    print("\nOK: rebuilt body matches curl")


if __name__ == "__main__":
    main()
