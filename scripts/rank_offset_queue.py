# /// script
# requires-python = ">=3.12"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""Rank unreviewed offset examples without changing triage state."""

import argparse
import csv
import re
import sys


def examples(e):
    return [e] + e.get("other_examples", [])


bad = re.compile(
    r"\b(?:d+ct|c[tq]|delta|diff(?:erence)?|baseline|norm\w*|adjust\w*|offset|residu\w*|center\w*|correct\w*|shift\w*|log\w*|fit\w*|pred\w*|time|axis|simulat\w*|model|control|mean|average|std|sem|sd|error|index|frequency|wavelength|potential|voltage|spectr\w*|m/z|ESI|ppm|plot|mass|transmittance|absorbance|avg|correlation|coverage|temperature|channel|ch[0-9]+|age|height|transition)\b",
    re.IGNORECASE,
)


def score(x):
    a, b = x["a"], x["b"]
    d = abs(x["delta"])
    q = x["q"]
    if (
        x["kind"] == "exact"
        or d < 5 * q
        or d >= 1e5
        or bad.search(" ".join([a[2], b[2]]))
    ):
        return 0
    return (
        2 * (a == b)
        + 2 * (x["kind"] == "decimal_tail")
        + int(a[0] != b[0])
        + int(x["rows_a"] != x["rows_b"])
        + int(x["n"] >= 20)
        + int(x["block_count"] >= 2)
        + int(q <= 1e-5)
        + int(d <= 1)
        + int(a[2] != b[2] and bool(a[2] and b[2]))
    )


def tier(x):
    if not score(x):
        return 0
    d = abs(x["delta"])
    simple = any(abs(d - round(d, k)) < 1e-10 for k in (2, 3, 4))
    return (
        score(x)
        + int(simple)
        + int(20 <= x["n"] <= 250)
        - int(x["n"] > 1000)
        - int(x["block_count"] > 12)
    )


def ranked(rows, minimum):
    for row in rows:
        hit = max(examples(row["evidence_json"]), key=tier)
        points = tier(hit)
        if points >= minimum:
            yield (
                points,
                row["id"],
                row["paper_id"],
                hit["a"],
                hit["rows_a"],
                hit["b"],
                hit["rows_b"],
                hit["n"],
                hit["delta"],
            )


def main():
    from audit_db import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-tier", type=int, choices=(7, 8), default=7)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("limit must be positive")
    with connect() as db:
        db.execute("SET TRANSACTION READ ONLY")
        rows = db.execute("""SELECT id,paper_id,evidence_json FROM scanner_hits
            WHERE scanner_name='batch_v8/offset_clone_splice' AND status='new'""")
        queue = sorted(ranked(rows, args.min_tier), key=lambda x: (-x[0], x[1]))
    writer = csv.writer(sys.stdout)
    writer.writerow(
        ["tier", "id", "paper", "from", "rows_a", "to", "rows_b", "n", "delta"]
    )
    writer.writerows(queue[: args.limit])


if __name__ == "__main__":
    main()
