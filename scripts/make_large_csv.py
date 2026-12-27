"""Multiplies a credit and a payment file by copying every loan under a new loan number.

python -m scripts.make_large_csv credits.csv payments.csv out_dir --copies 10
"""

import argparse
import csv
from pathlib import Path


def multiply(source: Path, target: Path, copies: int) -> int:
    rows = 0
    with target.open("w", newline="") as out:
        for copy in range(copies):  # the source is read once per copy, nothing is held in memory
            with source.open(newline="") as file:
                reader = csv.reader(file, delimiter=";")
                writer = csv.writer(out, delimiter=";")
                header = next(reader)
                loan = header.index("loan_account_number")
                if copy == 0:
                    writer.writerow(header)
                for row in reader:
                    row[loan] += f"-{copy}"
                    writer.writerow(row)
                    rows += 1
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("credits", type=Path)
    parser.add_argument("payments", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--copies", type=int, default=10)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name in ("credits", "payments"):
        target = args.out_dir / f"large_{name}.csv"
        rows = multiply(getattr(args, name), target, args.copies)
        print(f"{target}: {rows} rows, {target.stat().st_size / 1e6:.0f} MB")
