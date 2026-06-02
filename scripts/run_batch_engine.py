"""Re-run reconciliation engine: python -m scripts.run_batch_engine YYYY-MM-DD"""
import sys
from datetime import date

from app.core.timezone_utils import local_date
from app.db.session import SessionLocal
from app.services.batch_engine import run_batch_engine


def main() -> None:
    work_date = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else local_date()
    db = SessionLocal()
    try:
        n = run_batch_engine(db, work_date)
        print(f"Engine evaluated {n} records for {work_date}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
