# /// script
# requires-python = ">=3.12"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""Ensure GCE Spot scanner VMs stay active until the free PMC OA / NIHMS queue drains.

Designed to be invoked periodically by a systemd user timer (every 10-15 min):
  1. Checks pending counts for pmc_oa and nih_author_manuscript in Cloud SQL.
  2. Requeues stale claims older than 75 minutes if no Spot VM owns them.
  3. Lists active GCE Spot VMs matching `science-audit-spot-oa-*`.
  4. Launches replacement Spot VMs (via infra/launch_spot_scanner.sh) across
     us-central1 zones up to --target-vms while pending > 0.
  5. When pending == 0, exits cleanly without launching anything.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit_db import connect

ZONES = ("us-central1-a", "us-central1-b", "us-central1-c", "us-central1-f")
VM_PREFIX = "science-audit-spot-oa-"


def queue_status() -> dict[str, int]:
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    count(*) FILTER (WHERE corpus_source='pmc_oa' AND scan_status='pending') AS pmc_oa_pending,
                    count(*) FILTER (WHERE corpus_source='nih_author_manuscript' AND scan_status='pending') AS nihms_pending,
                    count(*) FILTER (WHERE corpus_source IN ('pmc_oa','nih_author_manuscript') AND scan_status='claimed') AS oa_claimed,
                    count(*) FILTER (WHERE corpus_source='pmc_oa' AND journal='PLoS One' AND scan_status='pending') AS plos_one_pending,
                    count(*) FILTER (WHERE corpus_source='pmc_oa' AND journal='PLoS One' AND scan_status IN ('scanned_clean','flagged')) AS plos_one_done
                FROM grade_s_candidates
                """
            )
            return dict(cur.fetchone())


def requeue_stale_oa_claims(stale_minutes: int = 75) -> int:
    with connect() as conn:
        with conn.transaction():
            res = conn.execute(
                """
                UPDATE grade_s_candidates
                SET scan_status='pending', claimed_at=NULL, batch_job_id=NULL, updated_at=now()
                WHERE corpus_source IN ('pmc_oa', 'nih_author_manuscript', 'blast_radius_pmc')
                  AND scan_status='claimed'
                  AND claimed_at < now() - make_interval(mins => %s)
                """,
                (stale_minutes,),
            )
            return res.rowcount


def list_active_spot_vms(project: str) -> list[dict]:
    out = subprocess.check_output(
        [
            "gcloud",
            "compute",
            "instances",
            "list",
            "--project",
            project,
            f"--filter=name~'^{VM_PREFIX}' AND status:(PROVISIONING,STAGING,RUNNING)",
            "--format=json(name,zone,status,machineType)",
        ],
        text=True,
    )
    return json.loads(out or "[]")


def launch_vm(
    *,
    project: str,
    vm_name: str,
    zone: str,
    machine_type: str,
    workers: int,
    corpus_filter: str,
    max_hours: int,
    max_papers: int,
) -> bool:
    env = os.environ.copy()
    env.update(
        {
            "GCP_PROJECT": project,
            "SPOT_ZONE": zone,
            "SPOT_VM_NAME": vm_name,
            "SPOT_MACHINE_TYPE": machine_type,
            "SPOT_WORKERS": str(workers),
            "BATCH_SCAN_MODE": "normal",
            "BATCH_CORPUS_FILTER": corpus_filter,
            "BATCH_MAX_PAPERS": str(max_papers),
            "BATCH_CLAIM_SIZE": "25",
            "SPOT_MAX_HOURS": str(max_hours),
            "PUBLISHER_MIN_INTERVAL_SEC": "0",
        }
    )
    proc = subprocess.run(
        ["bash", str(ROOT / "infra/launch_spot_scanner.sh")],
        env=env,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        print(f"LAUNCHED {vm_name} in {zone} ({machine_type}, {workers}w, filter={corpus_filter})", flush=True)
        return True
    print(f"FAILED {vm_name} in {zone}: {proc.stderr.strip()[:400]}", flush=True)
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="mbuffett-personal")
    parser.add_argument("--target-vms", type=int, default=3)
    parser.add_argument("--machine-type", default="n2-highcpu-64")
    parser.add_argument("--workers", type=int, default=52)
    parser.add_argument("--max-hours", type=int, default=8)
    parser.add_argument("--max-papers", type=int, default=200000)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    requeued = requeue_stale_oa_claims(75)
    status = queue_status()
    active = list_active_spot_vms(args.project)
    active_zones = {vm["zone"].rsplit("/", 1)[-1] for vm in active}
    pending_total = status["pmc_oa_pending"] + status["nihms_pending"]

    print(
        json.dumps(
            {
                "ts": datetime.now(timezone.utc).isoformat(),
                "requeued_stale": requeued,
                "active_vms": [vm["name"] for vm in active],
                **status,
            }
        ),
        flush=True,
    )

    if pending_total <= 0:
        print("OA queue empty; no Spot VMs needed.", flush=True)
        return

    # Scale desired VMs down cleanly when only a small tail remains.
    desired = min(args.target_vms, max(1, (pending_total + 4999) // 5000))
    need = desired - len(active)
    if need <= 0:
        print(f"Already at target Spot fleet ({len(active)}/{desired}).", flush=True)
        return

    corpus_filter = "pmc_oa" if status["pmc_oa_pending"] > 0 else "nih_author_manuscript"
    ordered_zones = [z for z in ZONES if z not in active_zones] + [z for z in ZONES if z in active_zones]
    stamp = datetime.now(timezone.utc).strftime("%m%d%H%M")

    launched = 0
    for idx in range(need):
        vm_name = f"{VM_PREFIX}{stamp}-{idx + 1}"
        if args.dry_run:
            print(f"[dry-run] would launch {vm_name} ({args.machine_type}, {args.workers}w, filter={corpus_filter})", flush=True)
            launched += 1
            continue
        ok = False
        for zone in ordered_zones:
            if launch_vm(
                project=args.project,
                vm_name=vm_name,
                zone=zone,
                machine_type=args.machine_type,
                workers=args.workers,
                corpus_filter=corpus_filter,
                max_hours=args.max_hours,
                max_papers=args.max_papers,
            ):
                ordered_zones = [z for z in ordered_zones if z != zone] + [zone]
                launched += 1
                ok = True
                time.sleep(2)
                break
        if not ok:
            print(f"Could not provision {vm_name} in any zone; will retry next cycle.", flush=True)
            break

    print(f"Cycle complete: launched {launched}/{need} Spot VMs.", flush=True)


if __name__ == "__main__":
    main()
