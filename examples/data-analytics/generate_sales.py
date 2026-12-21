"""Deterministic sales dataset generator (Milestone 9 example).

Writes sales.csv next to this script (or to the path given as argv[1]).
Pure standard library and a fixed seed: the committed sales.csv is
byte-identical on every run.
"""

from __future__ import annotations

import csv
import random
import sys
from pathlib import Path

REGIONS = ["North", "South", "East", "West"]
PRODUCTS = {
    "Keyboard": 49.0,
    "Mouse": 25.0,
    "Monitor": 199.0,
    "Desk": 349.0,
}
MONTHS = [f"2026-{month:02d}" for month in range(1, 7)]


def rows() -> list[dict[str, object]]:
    rng = random.Random(42)
    records: list[dict[str, object]] = []
    for month in MONTHS:
        for region in REGIONS:
            for product, price in PRODUCTS.items():
                units = rng.randint(3, 40)
                revenue = round(units * price, 2)
                cost = round(revenue * rng.uniform(0.55, 0.75), 2)
                records.append(
                    {
                        "month": month,
                        "region": region,
                        "product": product,
                        "units": units,
                        "unit_price": price,
                        "revenue": revenue,
                        "cost": cost,
                    }
                )
    return records


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    out = Path(argv[0]) if argv else Path(__file__).parent / "sales.csv"
    records = rows()
    with out.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    print(f"Wrote {len(records)} rows to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
