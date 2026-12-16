#!/usr/bin/env python3
"""Export Academic Review. Use --push --repo URL to publish to a Pages repository."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.db import DEFAULT_DB_PATH, db_session, fetch_dashboard_state, utc_now

DOMAIN = os.environ.get("PUBLIC_DOMAIN", "audit.science")
SITE = ROOT / "site"
DATA = ROOT / "data"
OUTPUTS = ("index.html", "assets/papers", "assets/sweeps", "data/state.json", "data/findings", "api/state", "CNAME", ".nojekyll")


def dashboard_state() -> dict[str, Any]:
    """Both publications expose the full log, beyond the DB helper's recent runs."""
    state = fetch_dashboard_state()
    if len(state["runs"]) >= 150:
        with db_session() as conn:
            state["runs"] = [dict(row) for row in conn.execute(
                "SELECT * FROM audit_runs ORDER BY id DESC"
            )]
    return state


def copy_overlay(value: str, destination: Path) -> str:
    if not value or not isinstance(value, str):
        return ""
    path = Path(value)
    if not path.is_absolute():
        path = DATA / value.removeprefix("./").removeprefix("data/").removeprefix("assets/")
    try:
        path = path.resolve(strict=True)
    except OSError:
        return ""
    if not path.is_file():
        return ""
    try:
        relative = path.relative_to(DATA.resolve())
    except ValueError:
        return ""
    if not relative.parts or relative.parts[0] not in {"papers", "sweeps"} or path.suffix.lower() not in {
        ".png", ".jpg", ".jpeg"
    }:
        return ""
    target = destination / "assets" / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        shutil.copyfile(path, target)
    return f"./assets/{relative.as_posix()}"


def public_state(value: Any, destination: Path) -> Any:
    """Keep the parsed fields and their SQLite JSON mirrors consistent."""
    if isinstance(value, list):
        return [public_state(item, destination) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in {"overlay_path", "overlay"} and isinstance(item, str) and item:
                result[key] = copy_overlay(item, destination)
            elif key.endswith("_json") and key[:-5] in value:
                # Omit redundant JSON-string mirrors (parsed objects are already exported).
                continue
            else:
                result[key] = public_state(item, destination)
        return result
    if isinstance(value, str):
        return value.replace(f"{ROOT}/", "")
    return value


def export() -> None:
    if not DEFAULT_DB_PATH.is_file():
        raise FileNotFoundError(DEFAULT_DB_PATH)
    state = dashboard_state()
    state["exported_at"] = utc_now()
    # Finish validation and all copies before replacing the previous snapshot.
    with TemporaryDirectory(dir=ROOT) as temp:
        stage = Path(temp)
        (stage / "assets/papers").mkdir(parents=True)
        (stage / "assets/sweeps").mkdir()
        (stage / "data").mkdir()
        (stage / "data/findings").mkdir()
        # The shared HTML probes this URL first. A tiny marker avoids a browser
        # console 404 on static hosts without duplicating the dashboard JSON.
        (stage / "api").mkdir()
        (stage / "api/state").write_text('{"snapshot":true}\n', encoding="ascii")
        snapshot = public_state(state, stage)
        # Split heavy per-finding payloads (evidence, verification scripts/outputs, review history)
        # into lazy-loaded data/findings/<id>.json files so state.json stays small and fast.
        for finding in snapshot.get("findings", []):
            fid = finding.get("id")
            if fid is None:
                continue
            detail = {
                "id": fid,
                "evidence": finding.pop("evidence", None),
                "verification_script": finding.pop("verification_script", None),
                "verification_output": finding.pop("verification_output", None),
                "reviews": finding.pop("reviews", None),
            }
            (stage / f"data/findings/{fid}.json").write_text(
                json.dumps(detail, ensure_ascii=False, allow_nan=False), encoding="utf-8"
            )
            finding["detail_path"] = f"./data/findings/{fid}.json"
        (stage / "data/state.json").write_text(
            json.dumps(snapshot, ensure_ascii=False, allow_nan=False), encoding="utf-8"
        )
        shutil.copyfile(ROOT / "web/index.html", stage / "index.html")
        (stage / "CNAME").write_text(DOMAIN + "\n", encoding="ascii")
        (stage / ".nojekyll").touch()
        if SITE.is_symlink():
            raise ValueError(f"Refusing to export through a symlink: {SITE}")
        SITE.mkdir(exist_ok=True)
        for name in OUTPUTS:
            target = SITE / name
            if target.is_symlink() or target.parent.is_symlink():
                raise ValueError(f"Refusing to replace symlink {target}")
            target.parent.mkdir(exist_ok=True)
            if target.is_dir():
                shutil.rmtree(target)
            (stage / name).replace(target)
    hits = len(state["scanner_hits"])
    print(f"Exported {len(state['findings'])} findings, {hits} scanner hit{'s' if hits != 1 else ''}, "
          f"{len(state['detector_benchmarks'])} benchmarks and {len(state['detector_ideas'])} detector ideas to {SITE}")


def push(repo: str, branch: str | None) -> None:
    """Publish only the generated paths, leaving unrelated repository files alone."""
    with TemporaryDirectory() as temp:
        checkout = Path(temp) / "pages"
        options = ["--branch", branch] if branch else []
        subprocess.run(["git", "clone", "--depth=1", *options, "--", repo, checkout], check=True)

        def git(*args: str) -> None:
            subprocess.run(["git", "-C", str(checkout), *args], check=True)

        git("rm", "-rf", "--ignore-unmatch", "--", *OUTPUTS)
        for name in OUTPUTS:
            source = SITE / name
            if (checkout / name).parent.is_symlink():
                raise ValueError(f"Refusing to publish through a symlink: {name}")
            (checkout / name).parent.mkdir(exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, checkout / name)
            else:
                shutil.copyfile(source, checkout / name)
        git("add", "-f", "--", *OUTPUTS)
        git("commit", "-m", f"Publish Academic Review snapshot {utc_now()}")
        git("push", "origin", "HEAD")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Export only (default)")
    mode.add_argument("--push", action="store_true", help="Commit and push after export")
    parser.add_argument("--repo", default=os.getenv("AUDIT_PAGES_REPO"),
                        help="Pages repository URL (or set AUDIT_PAGES_REPO)")
    parser.add_argument("--branch", help="Existing Pages branch (default: repository HEAD)")
    args = parser.parse_args()
    if args.push and not args.repo:
        parser.error("--push requires --repo or AUDIT_PAGES_REPO")
    export()
    if args.push:
        push(args.repo, args.branch)


if __name__ == "__main__":
    main()
