"""仅初始化数据库表：python scripts/init_db.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import os

os.chdir(ROOT)

from app.db.init_db import ensure_schema  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services.ingestion import ingest_day  # noqa: E402


def main() -> None:
    ensure_schema()
    ids = ingest_day(SessionLocal())
    print(f"OK: tables created, seeded {len(ids)} records")
    for rid in ids:
        print(f"  - {rid}")


if __name__ == "__main__":
    main()
