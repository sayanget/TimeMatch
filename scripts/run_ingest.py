"""Daily ingestion: python -m scripts.run_ingest [YYYY-MM-DD]"""
import sys
from datetime import date

from app.db.session import SessionLocal
from app.services.ingestion import ingest_day


def main() -> None:
    work_date = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else None
    db = SessionLocal()
    try:
        ids = ingest_day(db, work_date)
        print(f"Ingested {len(ids)} records: {ids}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
