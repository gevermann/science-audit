"""Deterministic forensic checks for raw tabular datasets (CSV, TSV, Excel, Stata .dta, SPSS .sav)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import openpyxl
import pandas as pd


EXCEL_ERROR_TOKENS = {"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!"}


def _audit_dataframe(df: pd.DataFrame, label: str) -> dict[str, Any]:
    n_rows, n_cols = df.shape
    if n_rows == 0 or n_cols == 0:
        return {"label": label, "shape": [n_rows, n_cols], "empty": True}

    dup_rows = int(df.duplicated().sum())
    dup_pct = round(100.0 * dup_rows / n_rows, 2) if n_rows else 0.0

    # Check exact duplicate non-trivial numeric columns
    num_df = df.select_dtypes(include=[np.number])
    dup_cols: list[list[str]] = []
    seen_hashes: dict[tuple[Any, ...], str] = {}
    for col in num_df.columns:
        series = num_df[col].dropna()
        if len(series) >= 10 and series.nunique() >= 5:
            sig = tuple(np.round(num_df[col].fillna(-999999.123).to_numpy(), 6)[:200])
            if sig in seen_hashes:
                dup_cols.append([seen_hashes[sig], str(col)])
            else:
                seen_hashes[sig] = str(col)

    # Check for suspicious repeated contiguous blocks (e.g. copy-pasted rows in middle of dataset)
    block_dups = 0
    if n_rows >= 20 and n_cols >= 3:
        row_hashes = pd.util.hash_pandas_object(df, index=False).to_numpy()
        # Count runs of >= 3 consecutive rows that appear more than once in the dataset
        block_seen: dict[tuple[int, ...], int] = {}
        for i in range(0, n_rows - 4):
            blk = tuple(int(x) for x in row_hashes[i : i + 5])
            if len(set(blk)) >= 3:  # non-constant block
                block_seen[blk] = block_seen.get(blk, 0) + 1
        block_dups = sum(1 for c in block_seen.values() if c > 1)

    numeric_summary: dict[str, Any] = {}
    for col in list(num_df.columns)[:25]:
        s = num_df[col].dropna()
        if len(s) > 0:
            numeric_summary[str(col)] = {
                "n": int(len(s)),
                "missing": int(num_df[col].isna().sum()),
                "mean": round(float(s.mean()), 4),
                "sd": round(float(s.std()), 4) if len(s) > 1 else 0.0,
                "min": round(float(s.min()), 4),
                "median": round(float(s.median()), 4),
                "max": round(float(s.max()), 4),
            }

    return {
        "label": label,
        "shape": [int(n_rows), int(n_cols)],
        "columns": [str(c) for c in df.columns[:40]],
        "exact_duplicate_rows": dup_rows,
        "exact_duplicate_rows_pct": dup_pct,
        "repeated_5row_blocks": block_dups,
        "duplicate_numeric_columns": dup_cols[:15],
        "numeric_summary": numeric_summary,
    }


def _scan_excel_formulas(path: Path) -> dict[str, Any]:
    wb_f = openpyxl.load_workbook(str(path), data_only=False, read_only=True)
    wb_v = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    errors: list[dict[str, Any]] = []
    formula_count = 0
    for sheet in wb_f.sheetnames[:15]:
        ws_f = wb_f[sheet]
        ws_v = wb_v[sheet]
        for r_idx, (row_f, row_v) in enumerate(zip(ws_f.iter_rows(values_only=True), ws_v.iter_rows(values_only=True)), start=1):
            if r_idx > 2000:
                break
            for c_idx, (vf, vv) in enumerate(zip(row_f, row_v), start=1):
                if isinstance(vf, str) and vf.startswith("="):
                    formula_count += 1
                if isinstance(vv, str) and vv.strip() in EXCEL_ERROR_TOKENS:
                    errors.append({"sheet": sheet, "row": r_idx, "col": c_idx, "formula": str(vf), "value": vv})
                elif isinstance(vf, str) and vf.strip() in EXCEL_ERROR_TOKENS:
                    errors.append({"sheet": sheet, "row": r_idx, "col": c_idx, "formula": str(vf), "value": str(vv)})
    wb_f.close()
    wb_v.close()
    return {"formula_count": formula_count, "excel_errors": errors[:30]}


def audit_file(path: Path) -> dict[str, Any]:
    ext = path.suffix.lower()
    report: dict[str, Any] = {"file": str(path), "ext": ext, "tables": []}
    try:
        if ext in (".csv", ".tsv", ".tab"):
            sep = "\t" if ext in (".tsv", ".tab") else ","
            try:
                df = pd.read_csv(path, sep=sep, low_memory=False)
            except Exception:
                df = pd.read_csv(path, sep=None, engine="python")
            report["tables"].append(_audit_dataframe(df, path.name))
        elif ext in (".xlsx", ".xlsm"):
            report["excel_formulas"] = _scan_excel_formulas(path)
            xls = pd.ExcelFile(path)
            for sheet in xls.sheet_names[:10]:
                df = xls.parse(sheet)
                report["tables"].append(_audit_dataframe(df, f"{path.name}::{sheet}"))
        elif ext == ".dta":
            import pyreadstat

            df, meta = pyreadstat.read_dta(str(path))
            report["dta_meta"] = {"rows": meta.number_rows, "cols": meta.number_columns}
            report["tables"].append(_audit_dataframe(df, path.name))
        elif ext == ".sav":
            import pyreadstat

            df, meta = pyreadstat.read_sav(str(path))
            report["sav_meta"] = {"rows": meta.number_rows, "cols": meta.number_columns}
            report["tables"].append(_audit_dataframe(df, path.name))
        else:
            report["skipped"] = f"Unsupported tabular extension {ext}"
    except Exception as e:
        report["error"] = f"{type(e).__name__}: {e}"
    return report


def audit_directory(dir_path: Path) -> dict[str, Any]:
    exts = {".csv", ".tsv", ".tab", ".xlsx", ".xlsm", ".dta", ".sav"}
    files = sorted([p for p in dir_path.rglob("*") if p.is_file() and p.suffix.lower() in exts])
    return {
        "directory": str(dir_path),
        "tabular_files_found": len(files),
        "reports": [audit_file(f) for f in files[:20]],
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: data_audit.py <file_or_directory>", file=sys.stderr)
        sys.exit(1)
    target = Path(sys.argv[1])
    out = audit_directory(target) if target.is_dir() else audit_file(target)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
