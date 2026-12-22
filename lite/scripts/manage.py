"""Maintenance commands: migrate, seed, pin, recompute, stats.

    python scripts/manage.py migrate
    python scripts/manage.py seed                       # load data/ats_directory.csv
    python scripts/manage.py pin greenhouse stripe      # crawl this board every run
    python scripts/manage.py recompute ET               # re-judge eligibility
    python scripts/manage.py stats

Reads DATABASE_URL (and the rest) from the environment, or from ./.env.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def main() -> None:
    load_dotenv(ROOT / ".env")
    from jobcrawl import boards
    from jobcrawl.catalog import recompute_eligibility, stats
    from jobcrawl.db import connect, migrate

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    seed = sub.add_parser("seed")
    seed.add_argument("--csv", default=str(ROOT / "data" / "ats_directory.csv"))
    pin = sub.add_parser("pin")
    pin.add_argument("vendor", choices=sorted(boards.SUPPORTED_VENDORS + ("workable", "smartrecruiters")))
    pin.add_argument("slug")
    pin.add_argument("--company", default="")
    recompute = sub.add_parser("recompute")
    recompute.add_argument("country")
    sub.add_parser("stats")
    args = parser.parse_args()

    conn = connect()
    if args.cmd == "migrate":
        migrate(conn)
        print("Schema is up to date.")
    elif args.cmd == "seed":
        print(f"Loaded {boards.seed(conn, Path(args.csv))} boards.")
    elif args.cmd == "pin":
        boards.pin(conn, args.vendor, args.slug, args.company)
        print(f"Pinned {args.vendor}/{args.slug}.")
    elif args.cmd == "recompute":
        print(recompute_eligibility(conn, args.country.upper()))
    elif args.cmd == "stats":
        print(json.dumps(stats(conn), indent=2, default=str))


if __name__ == "__main__":
    main()
