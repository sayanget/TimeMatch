"""试调 OTWS 派遣 pageList。用法:
  python scripts/test_otws_dispatch.py <worker_id> <start_date> [end_date]
"""
from __future__ import annotations

import json
import sys
from datetime import date

from app.adapters.otws_client import OtwsClient, OtwsClientError
from app.config import get_settings
from app.services.dispatch_check import fetch_worker_dispatch


def main() -> None:
    if len(sys.argv) < 3:
        print(__doc__.strip())
        sys.exit(1)
    worker_id = sys.argv[1].strip()
    start = date.fromisoformat(sys.argv[2])
    end = date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else start

    get_settings.cache_clear()
    client = OtwsClient()
    try:
        parsed = fetch_worker_dispatch(
            client, worker_id=worker_id, start_date=start, end_date=end
        )
    except OtwsClientError as exc:
        print(f"ERROR: {exc}")
        sys.exit(2)
    print(json.dumps(parsed, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
