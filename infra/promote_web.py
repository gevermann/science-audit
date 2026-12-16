"""Stage the trigger's immutable image, check it, then move production traffic."""

import json
import os
import re
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen

SERVICE = "academicreview"


def gcloud(*args):
    return subprocess.check_output(
        ["gcloud", *args, "--project", os.environ["GCP_PROJECT"], "--quiet"], text=True
    ).strip()


def run(*args):
    return gcloud("run", *args, "--region", os.environ["GCP_REGION"])


def require_latest():
    # Scanner-only pushes do not supersede the most recent web build.
    if not os.environ.get("TRIGGER_ID"):
        raise RuntimeError("Missing web trigger ID")
    latest = gcloud(
        "builds", "list", "--region=global", "--limit=1",
        "--filter=trigger_id=" + os.environ["TRIGGER_ID"],
        "--format=value(id)",
    )
    if not latest:
        raise RuntimeError("Could not verify the latest web build")
    if latest != os.environ["BUILD_ID"]:
        raise SystemExit(f"Superseded by web build {latest}")


def check_site(url):
    def fetch(path, body=None):
        request = Request(url + path)
        if body is not None:
            request.data = json.dumps(body).encode()
            request.add_header("Content-Type", "application/json")
        with urlopen(request, timeout=30) as response:
            if response.geturl() != url + path:
                raise RuntimeError(f"Unexpected redirect from {path}")
            return response.read()

    home = fetch("/")
    bundle = re.search(rb'src="(/assets/index-[\w-]+\.js)"', home)
    if b'og:site_name" content="Audit Science"' not in home or not bundle:
        raise RuntimeError("Homepage or entry script missing")
    if not fetch(bundle[1].decode()) or b"<svg" not in fetch("/favicon.svg"):
        raise RuntimeError("Homepage assets missing")
    stats = json.loads(fetch("/rpc/stats.overview", {}))
    if stats["total_papers"] <= 0 or min(stats["confirmed_high"], stats["confirmed_critical"]) < 0:
        raise RuntimeError("Invalid audit totals")
    rows = json.loads(fetch("/rpc/findings.list", {
        "sort": "impact", "page_size": 50, "exclude_legacy_cell_lines": True,
    }))["items"]
    if not rows or len({row["paper_id"] for row in rows}) != len(rows):
        raise RuntimeError("Empty or duplicate ranked findings")


def main():
    project = os.environ["GCP_PROJECT"]
    region = os.environ["GCP_REGION"]
    sha = os.environ["COMMIT_SHA"]
    if os.environ["BRANCH_NAME"] != "main" or not re.fullmatch("[0-9a-f]{40}", sha):
        raise SystemExit("Only a main branch build can release")
    image = Path("release-image").read_text().strip()
    repository = f"{region}-docker.pkg.dev/{project}/audit-science-web/site"
    if not re.fullmatch(re.escape(repository) + r"@sha256:[a-f0-9]{64}", image):
        raise SystemExit("Invalid release image digest")
    require_latest()
    tag = "check-" + os.environ["BUILD_ID"][:12]
    staged = json.loads(run(
        "deploy", SERVICE, "--image", image, "--no-traffic", "--tag", tag,
        "--service-account", f"audit-science-web@{project}.iam.gserviceaccount.com",
        "--format=json(status.traffic)",
    ))
    candidate, = (t for t in staged["status"]["traffic"] if t.get("tag") == tag)
    revision = candidate["revisionName"]
    print(f"Checking {revision} for {sha}", flush=True)
    try:
        check_site(candidate["url"])
        newest = run("services", "describe", SERVICE, "--format=value(status.latestReadyRevisionName)")
        if newest != revision:
            raise SystemExit(f"Superseded by {newest}")
        require_latest()
    except BaseException:
        run("services", "update-traffic", SERVICE, "--remove-tags", tag)
        raise
    run("services", "update-traffic", SERVICE, "--to-revisions", revision + "=100", "--remove-tags", tag)
    print(f"Released {sha} as {revision}")


if __name__ == "__main__":
    main()
