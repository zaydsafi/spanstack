"""CLI hook: check JSON catalog completeness.

    python -m spanstack_i18n check locales/ [--reference en]

Loads ``<locale>.json`` files from the directory, prints a per-locale
report (missing/extra keys, missing plural forms, placeholder
mismatches) and exits 1 if any catalog is incomplete, else 0.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from spanstack_i18n.core import Translator, check_catalog_completeness


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m spanstack_i18n")
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("check", help="check JSON catalog completeness")
    check.add_argument("directory", help="directory of <locale>.json catalogs")
    check.add_argument("--reference", default="en", help="reference locale (default: en)")
    args = parser.parse_args(argv)

    translator = Translator.from_directory(args.directory)
    catalogs = translator.catalogs
    try:
        report = check_catalog_completeness(catalogs, args.reference)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    complete = True
    for locale in sorted(report):
        entry = report[locale]
        status = "complete" if entry["complete"] else "INCOMPLETE"
        complete = complete and entry["complete"]
        print(f"{locale}: {status} (coverage {entry['coverage']:.0%})")
        for key in entry["missing"]:
            print(f"  missing: {key}")
        for key in entry["extra"]:
            print(f"  extra: {key}")
        for key, forms in entry["missing_plural_forms"].items():
            print(f"  missing plural forms: {key} ({', '.join(forms)})")
        for key, mismatch in entry["placeholder_mismatches"].items():
            print(
                f"  placeholders: {key} expected {mismatch['expected']}, got {mismatch['actual']}"
            )
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
