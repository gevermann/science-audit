"""CLI utility for subagents and humans to read/write audit.db cleanly."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.db import (
    add_finding,
    add_review,
    fetch_dashboard_state,
    init_db,
    log_run_finish,
    log_run_start,
    update_paper_status,
)


def cmd_init(_: argparse.Namespace) -> None:
    init_db()
    print("OK: database initialized")


def cmd_status(args: argparse.Namespace) -> None:
    update_paper_status(args.paper_id, args.status, args.notes)
    print(f"OK: {args.paper_id} -> {args.status}")


def cmd_add_finding(args: argparse.Namespace) -> None:
    payload = json.loads(Path(args.json_file).read_text()) if args.json_file else json.loads(sys.stdin.read())
    fid = add_finding(
        paper_id=payload["paper_id"],
        auditor_agent=payload.get("auditor_agent", "paper-auditor"),
        category=payload["category"],
        title=payload["title"],
        summary=payload["summary"],
        initial_severity=payload["initial_severity"],
        initial_confidence=float(payload["initial_confidence"]),
        evidence=payload.get("evidence", {}),
        verification_script=payload.get("verification_script", ""),
        verification_output=payload.get("verification_output", ""),
    )
    print(json.dumps({"finding_id": fid}))


def cmd_add_review(args: argparse.Namespace) -> None:
    payload = json.loads(Path(args.json_file).read_text()) if args.json_file else json.loads(sys.stdin.read())
    rid = add_review(
        finding_id=int(payload["finding_id"]),
        reviewer_agent=payload.get("reviewer_agent", "adversarial-reviewer"),
        verdict=payload["verdict"],
        final_severity=payload["final_severity"],
        final_confidence=float(payload["final_confidence"]),
        conclusion_impact=payload["conclusion_impact"],
        steelman_defense=payload["steelman_defense"],
        rebuttal_and_verification=payload["rebuttal_and_verification"],
        rationale=payload["rationale"],
    )
    print(json.dumps({"review_id": rid}))


def cmd_run_start(args: argparse.Namespace) -> None:
    rid = log_run_start(args.paper_id, args.role, args.name)
    print(json.dumps({"run_id": rid}))


def cmd_run_finish(args: argparse.Namespace) -> None:
    log_run_finish(int(args.run_id), args.status, args.summary or "")
    print(f"OK: run {args.run_id} -> {args.status}")


def cmd_list(args: argparse.Namespace) -> None:
    state = fetch_dashboard_state()
    if args.what == "papers":
        print(json.dumps(state["papers"], indent=2))
    elif args.what == "findings":
        findings = state["findings"]
        if args.paper_id:
            findings = [f for f in findings if f["paper_id"] == args.paper_id]
        if args.pending:
            findings = [f for f in findings if f["effective_verdict"] == "pending_review"]
        print(json.dumps(findings, indent=2))
    else:
        print(json.dumps(state["summary"], indent=2))


def main() -> None:
    p = argparse.ArgumentParser(description="Academic Research Audit DB CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    s_init = sub.add_parser("init")
    s_init.set_defaults(func=cmd_init)

    s_stat = sub.add_parser("set-status")
    s_stat.add_argument("paper_id")
    s_stat.add_argument("status")
    s_stat.add_argument("--notes", default=None)
    s_stat.set_defaults(func=cmd_status)

    s_find = sub.add_parser("add-finding")
    s_find.add_argument("--json-file", help="Path to JSON payload (else reads stdin)")
    s_find.set_defaults(func=cmd_add_finding)

    s_rev = sub.add_parser("add-review")
    s_rev.add_argument("--json-file", help="Path to JSON payload (else reads stdin)")
    s_rev.set_defaults(func=cmd_add_review)

    s_rs = sub.add_parser("run-start")
    s_rs.add_argument("paper_id")
    s_rs.add_argument("role")
    s_rs.add_argument("name")
    s_rs.set_defaults(func=cmd_run_start)

    s_rf = sub.add_parser("run-finish")
    s_rf.add_argument("run_id")
    s_rf.add_argument("status")
    s_rf.add_argument("--summary", default="")
    s_rf.set_defaults(func=cmd_run_finish)

    s_list = sub.add_parser("list")
    s_list.add_argument("what", choices=["summary", "papers", "findings"])
    s_list.add_argument("--paper-id", default=None)
    s_list.add_argument("--pending", action="store_true")
    s_list.set_defaults(func=cmd_list)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
