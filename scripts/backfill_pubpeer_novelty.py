"""Refresh Crossref metadata and PubPeer public discussions for the headline feed."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from time import sleep
from urllib.parse import quote

import requests
from audit_db import CONFIRMED, connect
from psycopg.types.json import Jsonb

PUBPEER = "https://pubpeer.com/v3/publications?devkey=ScienceAudit"
CROSSREF = "https://api.crossref.org/works/"
HEADERS = {"User-Agent": "ScienceAudit/2.0 (https://science.mbuffett.com)"}
# Known discussion used as a positive control for each batch.
CONTROL = "10.1038/s41419-019-1320-z"


def request(url, **kwargs):
    for attempt in range(4):
        delay = 2**attempt
        try:
            response = requests.request(
                "POST" if kwargs else "GET", url, headers=HEADERS, timeout=(8, 25), **kwargs
            )
            if response.ok:
                return response.json()
            if response.status_code < 500 and response.status_code != 429:
                break
            delay = max(delay, int(response.headers.get("Retry-After", "0")))
        except (requests.RequestException, ValueError):
            pass
        if attempt < 3:
            sleep(delay)
    return {}


def discussions(dois):
    data = request(PUBPEER, json={"dois": list(dict.fromkeys([*dois, CONTROL]))})
    if data.get("status") != "good" or not isinstance(data.get("feedbacks"), list):
        return {}
    matches = {}
    for item in data["feedbacks"]:
        doi = item.get("id", "").lower()
        count, url = item.get("total_comments"), item.get("url", "")
        if not doi or not isinstance(count, int) or count < 0:
            return {}
        if count and not url.startswith("https://pubpeer.com/publications/"):
            return {}
        matches[doi] = (count > 0, url if count else None, count)
    if not matches.get(CONTROL, (False,))[0]:
        return {}
    return {doi: matches.get(doi, (False, None, 0)) for doi in dois}


def crossref(doi):
    sleep(0.55)
    work = request(CROSSREF + quote(doi, safe="/")).get("message", {})
    if work.get("DOI", "").lower() != doi or not isinstance(work.get("is-referenced-by-count"), int):
        return None
    # "update-to" on a notice points OUT to the original. On an original,
    # Crossref exposes those same edges in reverse via "updated-by".
    details = {k: work[k] for k in ("updated-by", "update-to", "relation") if work.get(k)}
    types = {x["type"].lower().replace("-", "_") for x in work.get("updated-by", []) if "type" in x}
    for key, entries in work.get("relation", {}).items():
        if entries and key in (
            "is-retracted-by",
            "has-retraction",
            "is-corrected-by",
            "has-correction",
            "has-expression-of-concern",
        ):
            types.add(
                "retraction"
                if "retract" in key
                else "correction"
                if "correct" in key
                else "expression_of_concern"
            )
    details["crossref_checked_at"] = datetime.now(UTC).isoformat()
    return (
        work["is-referenced-by-count"],
        "retraction" in types or "withdrawal" in types,
        bool(types & {"erratum", "correction", "corrigendum", "partial_retraction"}),
        "expression_of_concern" in types,
        Jsonb(details),
    )


def backfill(missing_citations=False):
    with connect() as pg, ThreadPoolExecutor(max_workers=2) as workers:
        rows = pg.execute(
            f"""SELECT pmcid,lower(trim(doi)) AS doi FROM papers
              WHERE pmcid IN (SELECT paper_id FROM findings WHERE {CONFIRMED})
              AND doi IS NOT NULL AND (NOT %s OR citations=0) ORDER BY pmcid""",
            (missing_citations,),
        ).fetchall()
        pg.commit()
        for start in range(0, len(rows), 25):
            batch = rows[start : start + 25]
            dois = [r["doi"] for r in batch]
            peer = {} if missing_citations else discussions(dois)
            if not missing_citations and not peer:
                print("PubPeer unavailable for batch", start, flush=True)
            changes = []
            for row, info in zip(batch, workers.map(crossref, dois)):
                if info is None:
                    print("Crossref unavailable", row["pmcid"], flush=True)
                    continue
                changes.append((*info, row["pmcid"]))
            with pg.cursor() as cur:
                cur.executemany(
                    """UPDATE papers SET citations=%s,is_retracted=%s,has_correction=%s,
                    has_expression_of_concern=%s,notice_details=%s,updated_at=now() WHERE pmcid=%s""",
                    changes,
                )
                # Preserve prior verified data on failure. New rows remain unknown.
                cur.executemany(
                    """UPDATE papers SET is_on_pubpeer=%s,pubpeer_url=%s,pubpeer_comment_count=%s,
                    pubpeer_checked_at=now(),updated_at=now() WHERE pmcid=%s""",
                    [(*peer[r["doi"]], r["pmcid"]) for r in batch if r["doi"] in peer],
                )
            pg.commit()
            print("Checked", start + len(batch), "of", len(rows), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--missing-citations", action="store_true")
    backfill(parser.parse_args().missing_citations)
