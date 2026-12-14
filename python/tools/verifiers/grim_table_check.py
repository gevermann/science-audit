"""Deterministic GRIM test, table count/percentage arithmetic, and 95% CI vs p-value checks."""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from scipy import stats


def grim_check(mean: float, n: int, decimals: int = 2, items: int = 1) -> dict[str, Any]:
    """Check whether `mean` (rounded to `decimals`) is mathematically possible for `n` integer observations."""
    effective_n = n * items
    if effective_n <= 0 or effective_n > 10**decimals:
        return {"applicable": False, "possible": True, "reason": "N too large for decimal granularity"}
    granularity = 1.0 / effective_n
    # Check nearest integer sums
    est_sum = round(mean * effective_n)
    half_step = 0.5 * (10.0 ** (-decimals)) + 1e-9
    candidates = [est_sum - 1, est_sum, est_sum + 1]
    closest_mean = min((c / effective_n for c in candidates), key=lambda x: abs(x - mean))
    possible = any(abs((c / effective_n) - mean) <= half_step for c in candidates)
    return {
        "applicable": True,
        "possible": possible,
        "mean": mean,
        "n": n,
        "decimals": decimals,
        "closest_possible_mean": round(closest_mean, decimals + 2),
        "granularity": round(granularity, 5),
    }


def check_ci_p_consistency(
    estimate: float,
    ci_low: float,
    ci_high: float,
    reported_p: float | None = None,
    null_value: float = 0.0,
    log_scale: bool = False,
) -> dict[str, Any]:
    """Check whether estimate lies inside CI, CI symmetry, and implied Z/p matches reported p."""
    issues = []
    if not (ci_low <= estimate <= ci_high):
        issues.append(f"Estimate {estimate} outside CI [{ci_low}, {ci_high}]")
    if log_scale:
        if ci_low <= 0 or ci_high <= 0 or estimate <= 0:
            return {"valid": False, "issues": ["Non-positive value on ratio/log scale"]}
        est_t, lo_t, hi_t, null_t = math.log(estimate), math.log(ci_low), math.log(ci_high), math.log(null_value if null_value > 0 else 1.0)
    else:
        est_t, lo_t, hi_t, null_t = estimate, ci_low, ci_high, null_value

    half_lo = est_t - lo_t
    half_hi = hi_t - est_t
    asym = abs(half_lo - half_hi) / max(abs(half_lo + half_hi) / 2.0, 1e-9)
    se = (hi_t - lo_t) / (2.0 * 1.959964)
    implied_z = abs(est_t - null_t) / se if se > 0 else float("inf")
    implied_p = float(2.0 * stats.norm.sf(implied_z))

    ci_excludes_null = (ci_low > null_value) or (ci_high < null_value)
    if reported_p is not None:
        p_sig = reported_p < 0.05
        if ci_excludes_null != p_sig and abs(reported_p - 0.05) > 0.005:
            issues.append(
                f"CI [{ci_low}, {ci_high}] vs null={null_value} (excludes={ci_excludes_null}) conflicts with p={reported_p}"
            )
        if reported_p > 0.001 and abs(implied_p - reported_p) > max(0.03, 0.5 * reported_p):
            issues.append(f"Implied normal-approx p={implied_p:.4f} differs markedly from reported p={reported_p}")

    return {
        "valid": len(issues) == 0,
        "issues": issues,
        "asymmetry_ratio": round(asym, 4),
        "implied_se": round(se, 5),
        "implied_p": round(implied_p, 6),
    }


def scan_tables_in_parsed_json(parsed_path: Path) -> dict[str, Any]:
    """Scan JATS XML tables for count/percentage arithmetic mismatches and CI/p-value anomalies."""
    data = json.loads(parsed_path.read_text())
    pct_pat = re.compile(r"(?<!\d)(\d{1,6})\s*\(\s*(\d{1,3}(?:\.\d+)?)\s*%?\s*\)")
    ci_pat = re.compile(
        r"(-?\d+\.\d+)\s*\(\s*(-?\d+\.\d+)\s*(?:to|–|-|,)\s*(-?\d+\.\d+)\s*\)"
    )
    n_hdr_pat = re.compile(r"[nN]\s*=\s*(\d[\d,]*)")

    table_findings: list[dict[str, Any]] = []

    for tbl in data.get("tables", []):
        tlabel = tbl.get("label") or tbl.get("id") or "Table"
        headers = tbl.get("headers", [])
        rows = tbl.get("rows", [])

        # Extract column N values from headers if present
        col_ns: dict[int, int] = {}
        for hrow in headers:
            for cidx, cell in enumerate(hrow):
                m = n_hdr_pat.search(cell)
                if m:
                    n_val = int(m.group(1).replace(",", ""))
                    if n_val > 0:
                        col_ns[cidx] = n_val

        # Also check first row of body if headers lacked N
        if not col_ns and rows:
            for cidx, cell in enumerate(rows[0]):
                m = n_hdr_pat.search(cell)
                if m:
                    n_val = int(m.group(1).replace(",", ""))
                    if n_val > 0:
                        col_ns[cidx] = n_val

        # Check count (pct%) cells against column N
        for ridx, row in enumerate(rows):
            row_label = row[0] if row else f"row_{ridx}"
            for cidx, cell in enumerate(row):
                if cidx in col_ns:
                    n_col = col_ns[cidx]
                    m = pct_pat.fullmatch(cell.strip())
                    if m:
                        count = int(m.group(1))
                        rep_pct = float(m.group(2))
                        if count <= n_col and rep_pct <= 100.0:
                            calc_pct = 100.0 * count / n_col
                            # Allow generous rounding tolerance (0.6% for 0-dec, 0.15% for 1-dec, etc.)
                            dec = len(m.group(2).split(".")[1]) if "." in m.group(2) else 0
                            tol = 0.6 if dec == 0 else (0.15 if dec == 1 else 0.06)
                            if abs(calc_pct - rep_pct) > tol and abs(calc_pct - rep_pct) > 0.5:
                                table_findings.append(
                                    {
                                        "type": "count_pct_mismatch",
                                        "table": tlabel,
                                        "row": row_label,
                                        "col_index": cidx,
                                        "cell": cell.strip(),
                                        "header_n": n_col,
                                        "count": count,
                                        "reported_pct": rep_pct,
                                        "expected_pct": round(calc_pct, 2),
                                        "diff_pct_points": round(abs(calc_pct - rep_pct), 2),
                                        "implied_n": round(100.0 * count / rep_pct, 1) if rep_pct > 0 else None,
                                    }
                                )

                # Check estimate (ci_low - ci_high) bounds
                m_ci = ci_pat.search(cell)
                if m_ci:
                    est, lo, hi = float(m_ci.group(1)), float(m_ci.group(2)), float(m_ci.group(3))
                    if lo > hi or not (lo - 1e-6 <= est <= hi + 1e-6):
                        table_findings.append(
                            {
                                "type": "estimate_outside_ci",
                                "table": tlabel,
                                "row": row_label,
                                "col_index": cidx,
                                "cell": cell.strip(),
                                "estimate": est,
                                "ci_low": lo,
                                "ci_high": hi,
                            }
                        )

    return {
        "tables_scanned": len(data.get("tables", [])),
        "anomaly_count": len(table_findings),
        "anomalies": table_findings,
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: grim_table_check.py <parsed.json> | grim <mean> <n> [decimals]", file=sys.stderr)
        sys.exit(1)
    if sys.argv[1] == "grim":
        mean = float(sys.argv[2])
        n = int(sys.argv[3])
        dec = int(sys.argv[4]) if len(sys.argv) > 4 else 2
        print(json.dumps(grim_check(mean, n, dec), indent=2))
    else:
        print(json.dumps(scan_tables_in_parsed_json(Path(sys.argv[1])), indent=2))


if __name__ == "__main__":
    main()
