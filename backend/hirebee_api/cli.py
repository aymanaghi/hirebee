"""Local administrator commands. Do not paste candidate tokens in public logs."""
import argparse
import sys

from .config import Settings
from .db import PostgresRepository
from .feed import FeedError, load_snapshot


def main():
    parser = argparse.ArgumentParser(description="HireBee backend administration")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    commands.add_parser("create-account")
    feed = commands.add_parser("import-feed")
    feed.add_argument("--file", required=True, help="Local jobs.json path, or - for stdin")
    args = parser.parse_args()
    try:
        repo = PostgresRepository(Settings.from_env())
        if args.command == "migrate":
            repo.migrate()
            print("Database migrations applied.")
        elif args.command == "create-account":
            account, token = repo.create_account()
            print(f"Account: {account}\nPrivate candidate token (shown once): {token}")
        else:
            if args.file == "-":
                updated, jobs = load_snapshot(sys.stdin.buffer)
            else:
                with open(args.file, "rb") as stream:
                    updated, jobs = load_snapshot(stream)
            repo.replace_feed(updated, jobs)
            print(f"Imported {len(jobs)} current listings.")
    except FeedError as exc:
        print(f"Feed rejected: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print("Operation failed. Check database connectivity, configuration and file path.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
