"""测试 curl 解析: python scripts/test_parse_curl.py [curl文件路径]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.otws_auth import parse_curl_detailed

SAMPLE = r"""
curl 'https://otws-us.igofoex.com/api/v2/login/current_user_info' \
  -H 'Authorization: Bearer eyJhbGci.test.token.part' \
  -b 'token=eyJhbGci.test.token.part; acw_tc=abc123; SESSION=ZjJjZDE1MzgtZTA3OS00OGU5; sidebarStatus=0' \
  --data-raw '{}'
"""


def main() -> None:
    text = Path(sys.argv[1]).read_text(encoding="utf-8") if len(sys.argv) > 1 else SAMPLE
    d = parse_curl_detailed(text)
    print("url:", d["request_url"])
    print("bearer:", d["bearer_token"][:20], "...")
    print("cookie_parts:", d["cookie_parts"])
    print("hints:", d["hints"])


if __name__ == "__main__":
    main()
