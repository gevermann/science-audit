"""Run all deterministic verifiers on an ingested paper directory and save deterministic_report.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from tools.verifiers.data_audit import audit_directory
from tools.verifiers.grim_table_check import scan_tables_in_parsed_json
from tools.verifiers.image_forensics import scan_figures
from tools.verifiers.statcheck import audit_parsed_json


def run_all(paper_dir: Path) -> dict[str, Any]:
    report: dict[str, Any] = {"paper_dir": str(paper_dir)}
    parsed = paper_dir / "parsed.json"
    if parsed.exists():
        report["statcheck"] = audit_parsed_json(parsed)
        report["table_checks"] = scan_tables_in_parsed_json(parsed)
    else:
        report["statcheck"] = {"skipped": "No parsed.json (non-PMC paper)"}
        report["table_checks"] = {"skipped": "No parsed.json (non-PMC paper)"}

    report["data_audit"] = audit_directory(paper_dir)

    fig_dir = paper_dir / "figures"
    if fig_dir.exists():
        report["image_forensics"] = scan_figures(fig_dir)
    else:
        report["image_forensics"] = {"skipped": "No figures directory"}

    out_path = paper_dir / "deterministic_report.json"
    out_path.write_text(json.dumps(report, indent=2))
    return report


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: run_all.py <data/papers/PAPER_ID>", file=sys.stderr)
        sys.exit(1)
    pdir = Path(sys.argv[1])
    rep = run_all(pdir)
    summary = {
        "paper_dir": str(pdir),
        "statcheck_checked": rep.get("statcheck", {}).get("total_stats_checked", 0),
        "statcheck_inconsistent": rep.get("statcheck", {}).get("inconsistent_count", 0),
        "statcheck_decision_errors": rep.get("statcheck", {}).get("decision_error_count", 0),
        "table_anomalies": rep.get("table_checks", {}).get("anomaly_count", 0),
        "tabular_files": rep.get("data_audit", {}).get("tabular_files_found", 0),
        "image_matches": rep.get("image_forensics", {}).get("match_count", 0),
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
