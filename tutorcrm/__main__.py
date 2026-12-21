import argparse
from pathlib import Path

import uvicorn

from .api import create_app


def main():
    parser = argparse.ArgumentParser(description="TutorCRM")
    parser.add_argument("--demo", action="store_true", help="Отдельная база с примерами")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    db = Path("demo.sqlite3" if args.demo else "tutor.sqlite3").resolve()
    uvicorn.run(create_app(db, demo=args.demo), host="127.0.0.1", port=args.port,
                proxy_headers=False)


if __name__ == "__main__":
    main()
