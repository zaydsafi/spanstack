"""CLI: ``python -m spanstack_backup backup|restore|list|verify|prune``.

Password comes from ``--password`` or ``$SPANSTACK_BACKUP_PASSWORD``
(prefer the env var; argv is visible in process listings).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence

from .core import (
    BackupError,
    create_backup,
    list_backups,
    prune_backups,
    restore_backup,
    verify_backup,
)
from .crypto import DecryptionError


def _password(args: argparse.Namespace) -> str | None:
    return args.password or os.environ.get("SPANSTACK_BACKUP_PASSWORD") or None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spanstack-backup")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("backup", help="create a backup")
    p.add_argument("sources", nargs="+")
    p.add_argument("--dest", required=True)
    p.add_argument("--sqlite", action="append", default=[])
    p.add_argument("--name")
    p.add_argument("--password")

    p = sub.add_parser("restore", help="verify and restore a backup")
    p.add_argument("archive")
    p.add_argument("--dest", required=True)
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--password")

    p = sub.add_parser("list", help="list backups in a directory")
    p.add_argument("dest")

    p = sub.add_parser("verify", help="verify archive + entry checksums")
    p.add_argument("archive")
    p.add_argument("--password")

    p = sub.add_parser("prune", help="apply retention rotation")
    p.add_argument("dest")
    p.add_argument("--keep-n", type=int)
    p.add_argument("--keep-days", type=float)

    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            info = create_backup(
                args.sources,
                args.dest,
                sqlite_sources=args.sqlite,
                password=_password(args),
                name=args.name,
            )
            print(json.dumps(info.to_dict(), indent=2))
        elif args.command == "restore":
            restored = restore_backup(
                args.archive, args.dest, password=_password(args), overwrite=args.overwrite
            )
            print(json.dumps({"restored": [str(p) for p in restored]}, indent=2))
        elif args.command == "list":
            print(json.dumps([i.to_dict() for i in list_backups(args.dest)], indent=2))
        elif args.command == "verify":
            info = verify_backup(args.archive, password=_password(args))
            print(json.dumps({"ok": True, "name": info.name, "entries": len(info.entries)}))
        elif args.command == "prune":
            pruned = prune_backups(args.dest, keep_n=args.keep_n, keep_days=args.keep_days)
            print(json.dumps({"pruned": pruned}))
    except (BackupError, DecryptionError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
