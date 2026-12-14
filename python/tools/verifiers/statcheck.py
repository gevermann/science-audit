"""Deterministic statistical consistency checker (statcheck + CI/p-value alignment)."""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from scipy import stats

# Matches common inline statistical reporting: t(df)=x, p=y ; F(df1, df2)=x, p=y ; chi2(df)=x, p=y ; r(df)=x, p=y ; z=x, p=y
NUM = r"[-−+]?\d*\.?\d+"
P_CMP = r"(?:[=<>≤≥]|&lt;|&gt;)"
P_VAL = r"(?:0?\.\d+|1\.0+|\d+(?:\.\d+)?\s*[×x]\s*10\s*[\^−-]\s*\d+|[0-9.]+e[-−+]?\d+)"

PATTERNS = [
    (
        "t",
        re.compile(
            rf"\bt\s*\(\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*({NUM})\s*[,;]\s*p\s*({P_CMP})\s*({P_VAL})",
            re.IGNORECASE,
        ),
    ),
    (
        "F",
        re.compile(
            rf"\bF\s*\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*({NUM})\s*[,;]\s*p\s*({P_CMP})\s*({P_VAL})",
            re.IGNORECASE,
        ),
    ),
    (
        "r",
        re.compile(
            rf"\br\s*\(\s*(\d+)\s*\)\s*=\s*({NUM})\s*[,;]\s*p\s*({P_CMP})\s*({P_VAL})",
            re.IGNORECASE,
        ),
    ),
    (
        "chi2",
        re.compile(
            rf"(?:χ2|chi2|chi-square|X2|χ\s*2)\s*\(\s*(\d+)(?:\s*,\s*[Nn]\s*=\s*\d+)?\s*\)\s*=\s*({NUM})\s*[,;]\s*p\s*({P_CMP})\s*({P_VAL})",
            re.IGNORECASE,
        ),
    ),
    (
        "z",
        re.compile(
            rf"\b[zZ]\s*=\s*({NUM})\s*[,;]\s*p\s*({P_CMP})\s*({P_VAL})",
            re.IGNORECASE,
        ),
    ),
]


def _parse_num(s: str) -> float:
    s = s.replace("−", "-").replace(" ", "")
    m = re.match(r"^([0-9.]+)[×x]10[\^]?(-?\d+)$", s, re.I)
    if m:
        return float(m.group(1)) * (10.0 ** int(m.group(2)))
    return float(s)


def _check_p_match(
    computed_p: float,
    reported_cmp: str,
    reported_p: float,
    reported_p_raw: str,
    one_tailed_p: float | None = None,
) -> dict[str, Any]:
    # Determine rounding tolerance from decimal places in reported p-value
    m_dec = re.search(r"\.(\d+)", reported_p_raw)
    decimals = len(m_dec.group(1)) if m_dec else 3
    tol = max(0.5 * (10.0 ** (-decimals)) + 1e-4, 0.002)

    cmp_norm = reported_cmp.replace("≤", "<=").replace("≥", ">=").replace("&lt;", "<").replace("&gt;", ">")

    is_consistent = False
    if cmp_norm == "=":
        is_consistent = abs(computed_p - reported_p) <= tol
    elif cmp_norm in ("<", "<="):
        is_consistent = computed_p <= reported_p + tol
    elif cmp_norm in (">", ">="):
        is_consistent = computed_p >= reported_p - tol

    one_tailed_consistent = False
    if one_tailed_p is not None:
        if cmp_norm == "=":
            one_tailed_consistent = abs(one_tailed_p - reported_p) <= tol
        elif cmp_norm in ("<", "<="):
            one_tailed_consistent = one_tailed_p <= reported_p + tol
        elif cmp_norm in (">", ">="):
            one_tailed_consistent = one_tailed_p >= reported_p - tol

    # Decision error at alpha = 0.05
    rep_sig = (reported_p < 0.05) or (cmp_norm in ("<", "<=") and reported_p <= 0.05)
    comp_sig = computed_p < 0.05
    decision_error = (not is_consistent) and (rep_sig != comp_sig)

    return {
        "consistent_two_tailed": is_consistent,
        "consistent_one_tailed": one_tailed_consistent,
        "decision_error_at_05": decision_error,
        "abs_diff": round(abs(computed_p - reported_p), 6),
    }


def scan_text(text: str, location: str = "") -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for test_type, pat in PATTERNS:
        for m in pat.finditer(text):
            raw = m.group(0)
            ctx_start = max(0, m.start() - 80)
            ctx_end = min(len(text), m.end() + 80)
            context = text[ctx_start:ctx_end].strip()
            try:
                if test_type == "t":
                    df = _parse_num(m.group(1))
                    val = _parse_num(m.group(2))
                    cmp_s, p_raw = m.group(3), m.group(4)
                    rep_p = _parse_num(p_raw)
                    comp_p = float(2.0 * stats.t.sf(abs(val), df))
                    one_p = comp_p / 2.0
                    params = {"df": df, "stat": val}
                elif test_type == "F":
                    df1, df2 = _parse_num(m.group(1)), _parse_num(m.group(2))
                    val = _parse_num(m.group(3))
                    cmp_s, p_raw = m.group(4), m.group(5)
                    rep_p = _parse_num(p_raw)
                    if val < 0:
                        continue
                    comp_p = float(stats.f.sf(val, df1, df2))
                    one_p = None
                    params = {"df1": df1, "df2": df2, "stat": val}
                elif test_type == "r":
                    df = _parse_num(m.group(1))
                    val = _parse_num(m.group(2))
                    cmp_s, p_raw = m.group(3), m.group(4)
                    rep_p = _parse_num(p_raw)
                    if abs(val) >= 1.0 or df <= 0:
                        continue
                    t_val = val * math.sqrt(df / (1.0 - val * val))
                    comp_p = float(2.0 * stats.t.sf(abs(t_val), df))
                    one_p = comp_p / 2.0
                    params = {"df": df, "r": val}
                elif test_type == "chi2":
                    df = _parse_num(m.group(1))
                    val = _parse_num(m.group(2))
                    cmp_s, p_raw = m.group(3), m.group(4)
                    rep_p = _parse_num(p_raw)
                    if val < 0 or df <= 0:
                        continue
                    comp_p = float(stats.chi2.sf(val, df))
                    one_p = None
                    params = {"df": df, "stat": val}
                elif test_type == "z":
                    val = _parse_num(m.group(1))
                    cmp_s, p_raw = m.group(2), m.group(3)
                    rep_p = _parse_num(p_raw)
                    comp_p = float(2.0 * stats.norm.sf(abs(val)))
                    one_p = comp_p / 2.0
                    params = {"stat": val}
                else:
                    continue

                if rep_p < 0 or rep_p > 1:
                    continue

                verdict = _check_p_match(comp_p, cmp_s, rep_p, p_raw, one_p)
                results.append(
                    {
                        "location": location,
                        "test_type": test_type,
                        "raw": raw,
                        "context": context,
                        "params": params,
                        "reported_cmp": cmp_s,
                        "reported_p": rep_p,
                        "computed_p_two_tailed": round(comp_p, 6),
                        "computed_p_one_tailed": round(one_p, 6) if one_p is not None else None,
                        **verdict,
                    }
                )
            except Exception:
                continue
    return results


def audit_parsed_json(parsed_path: Path) -> dict[str, Any]:
    data = json.loads(parsed_path.read_text())
    all_hits: list[dict[str, Any]] = []
    if data.get("abstract"):
        all_hits.extend(scan_text(data["abstract"], "Abstract"))
    for sec in data.get("sections", []):
        all_hits.extend(scan_text(sec.get("text", ""), sec.get("title") or "Body"))
    for tbl in data.get("tables", []):
        blob = " | ".join([" ".join(r) for r in tbl.get("rows", [])]) + " " + tbl.get("footnote", "")
        all_hits.extend(scan_text(blob, tbl.get("label") or tbl.get("id") or "Table"))

    inconsistent = [h for h in all_hits if not h["consistent_two_tailed"]]
    decision_errors = [h for h in inconsistent if h["decision_error_at_05"]]
    return {
        "total_stats_checked": len(all_hits),
        "inconsistent_count": len(inconsistent),
        "decision_error_count": len(decision_errors),
        "inconsistent": inconsistent,
        "all_checked": all_hits,
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: statcheck.py <parsed.json or text file>", file=sys.stderr)
        sys.exit(1)
    p = Path(sys.argv[1])
    if p.suffix == ".json":
        res = audit_parsed_json(p)
    else:
        hits = scan_text(p.read_text(errors="ignore"), p.name)
        inc = [h for h in hits if not h["consistent_two_tailed"]]
        res = {
            "total_stats_checked": len(hits),
            "inconsistent_count": len(inc),
            "decision_error_count": sum(1 for h in inc if h["decision_error_at_05"]),
            "inconsistent": inc,
        }
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
