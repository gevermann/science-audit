"""Read-only registry-first triage. Run with requests and defusedxml installed.

Example: python scripts/clinical_trial_registry_audit.py --nct NCT01179048 --dry-run
JSON goes to stdout. Discrepancies require manual review of populations and estimands.
"""

import argparse
import json
import re
import time
from decimal import Decimal
from urllib.parse import urlparse

import requests
from defusedxml import ElementTree as ET

API = "https://clinicaltrials.gov/api/v2/studies"
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
JOURNALS = {
    "NEJM": "N Engl J Med",
    "Lancet": "Lancet",
    "JAMA": "JAMA",
    "BMJ": "BMJ",
    "Ann Intern Med": "Ann Intern Med",
    "Circulation": "Circulation",
    "JCO": "J Clin Oncol",
}
SECONDARY = re.compile(
    r"\b(?:post[- ]hoc|secondary analys[ie]s|subgroup|sub[- ]?stud(?:y|ies)|"
    r"pooled analysis|meta.analysis|systematic review|protocol|design and rationale|"
    r"ancillary|exploratory analysis|subanalysis|cost.effectiveness|erratum|correction)\b",
    re.IGNORECASE,
)
PRIMARY = re.compile(
    r"\bprimary (?:efficacy |safety |composite |clinical )*(?:outcome|end ?point|event)s?\b",
    re.IGNORECASE,
)
NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
EFFECT = re.compile(
    rf"\b(hazard ratio|risk ratio|relative risk|odds ratio|HR|RR|OR)\b"
    rf"(?: in [^,;()]{{1,65}}| for [^,;()]{{1,65}})?(?: was| of)?[\s,:=]*({NUMBER})"
    rf"[\s,;(\[]+(95(?:\.\d+)?)\s*%\s*(?:confidence interval(?:\s*[\[(]CI[\])])?|CI)"
    rf"[\s,:=]*({NUMBER})\s*(?:to|[-–—,])\s*({NUMBER})",
    re.IGNORECASE,
)
COUNT = r"(\d{1,3}(?:,\d{3})+|\d+)"
PEOPLE = r"(?:patients|participants|subjects|individuals|adults|women|men)"
FLOW = {
    "STARTED": re.compile(
        rf"\b{COUNT} {PEOPLE} (?:were (?:randomi[sz]ed|randomly assigned)|underwent randomi[sz]ation)|\b(?:randomly assigned|randomi[sz]ed) {COUNT} {PEOPLE}",
        re.IGNORECASE,
    ),
    "COMPLETED": re.compile(
        rf"\b{COUNT} {PEOPLE} completed (?:the )?(?:study|trial)\b", re.IGNORECASE
    ),
}
EVENT = re.compile(rf"\b{COUNT}\s*(?:of|/)\s*{COUNT}\b")
KINDS = {
    "hazard ratio": "HR",
    "relative risk": "RR",
    "risk ratio": "RR",
    "odds ratio": "OR",
}


def kind(name):
    name = name.split("(")[0].strip().lower()
    return KINDS.get(name, name.upper())


def primary_publication(title, abstract, nct):
    ids = set(re.findall(r"\bNCT\d{8}\b", abstract.upper()))
    return bool(
        (not ids or ids == {nct})
        and not SECONDARY.search(title)
        and not re.search(
            r"\b(?:this|a|an|the) (?:prespecified |predefined )?(?:secondary analysis|post.hoc analysis|substudy|subgroup analysis|exploratory analysis)\b",
            abstract,
            re.IGNORECASE,
        )
        and PRIMARY.search(abstract)
        and re.search(r"\brandom(?:ly assigned|i[sz]\w+)", abstract, re.IGNORECASE)
    )


def flow_totals(results):
    flow = results.get("participantFlowModule", {})
    periods = flow.get("periods", [])
    if len(periods) != 1:
        return {}
    groups = {g["id"] for g in flow.get("groups", [])}
    totals = {}
    for milestone in periods[0].get("milestones", []):
        rows = milestone.get("achievements", [])
        ids = {a.get("groupId") for a in rows}
        if (
            milestone.get("type") not in FLOW
            or not rows
            or len(ids) != len(rows)
            or (groups and groups != ids)
        ):
            continue
        if all(str(a.get("numSubjects")).isdigit() for a in rows):
            totals[milestone["type"]] = sum(int(a["numSubjects"]) for a in rows)
    return totals


def rounded_equal(a, b):
    """Printed intervals overlap, allowing for precision on either side."""
    x, y = Decimal(a), Decimal(b)
    return abs(x - y) < sum(Decimal(10) ** v.as_tuple().exponent for v in (x, y)) / 2


def event_values(outcome):
    """Use only uniquely identifying arm denominators and a single count or percent per arm."""
    denoms = outcome.get("denoms", [])
    classes = outcome.get("classes", [])
    if (
        len(denoms) != 1
        or len(classes) != 1
        or len(classes[0].get("categories", [])) != 1
    ):
        return {}
    unit = outcome.get("unitOfMeasure", "").lower()
    if not re.fullmatch(
        r"(?:(?:number|percentage|percent|%) of )?(?:participants|patients|subjects|events)|%|percent|percentage",
        unit,
    ):
        return {}
    counts = denoms[0].get("counts", [])
    values = {}
    for item in classes[0]["categories"][0].get("measurements", []):
        for c in counts:
            if c["groupId"] == item["groupId"] and str(c.get("value")).isdigit():
                n = int(c["value"])
                if (
                    n
                    and sum(str(d.get("value")) == str(n) for d in counts) == 1
                    and re.fullmatch(NUMBER, str(item.get("value")))
                ):
                    values[n] = (
                        item["value"],
                        "%" in unit or "percent" in unit,
                        c["groupId"],
                    )
    return values


def reconcile(study, text):
    results = study.get("resultsSection", {})
    totals = flow_totals(results)
    checks = []
    text = " ".join(text.replace("·", ".").split())
    for key, pattern in FLOW.items():
        counts = {int((m[1] or m[2]).replace(",", "")) for m in pattern.finditer(text)}
        if key in totals and len(counts) == 1:
            count = counts.pop()
            checks.append(
                {
                    "metric": key,
                    "posted": totals[key],
                    "published": count,
                    "match": count == totals[key],
                }
            )
    measures = [
        o
        for o in results.get("outcomeMeasuresModule", {}).get("outcomeMeasures", [])
        if o.get("type") == "PRIMARY"
    ]
    if len(measures) != 1:
        return checks
    outcome = measures[0]
    events = event_values(outcome)
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if not PRIMARY.search(sentence) or re.search(
            r"\b(?:secondary|subgroup|post.hoc|sensitivity analysis)\b",
            sentence,
            re.IGNORECASE,
        ):
            continue
        context = {"outcome": outcome.get("title"), "quote": sentence[:700]}
        for m in EVENT.finditer(sentence):
            k, n = (int(v.replace(",", "")) for v in m.groups())
            if n in events and k <= n:
                posted, pct, group = events[n]
                match = (
                    abs(Decimal(posted) - Decimal(100 * k) / n)
                    <= Decimal(10) ** Decimal(posted).as_tuple().exponent / 2
                    if pct
                    else Decimal(posted) == k
                )
                checks.append(
                    dict(
                        metric="events",
                        group=group,
                        denominator=n,
                        posted=posted,
                        percent=pct,
                        published=k,
                        match=match,
                        **context,
                    )
                )
        effects = list(EFFECT.finditer(sentence))
        if len(effects) != 1:
            continue
        label, estimate, level, lo, hi = effects[0].groups()
        candidates = set()
        for a in outcome.get("analyses", []):
            if (
                kind(a.get("paramType", "")) != kind(label)
                or a.get("ciNumSides", "TWO_SIDED") != "TWO_SIDED"
            ):
                continue
            values = tuple(
                str(a.get(k)) for k in ("paramValue", "ciLowerLimit", "ciUpperLimit")
            )
            if (
                all(re.fullmatch(NUMBER, v) for v in values)
                and re.fullmatch(NUMBER, str(a.get("ciPctValue")))
                and Decimal(a["ciPctValue"]) == Decimal(level)
            ):
                candidates.add(values)
        if len(candidates) == 1:
            for metric, x, y in zip(
                (kind(label), "ci_lower", "ci_upper"),
                candidates.pop(),
                (estimate, lo, hi),
            ):
                checks.append(
                    dict(
                        metric=metric,
                        level=level,
                        posted=x,
                        published=y,
                        match=rounded_equal(x, y),
                        **context,
                    )
                )
    return checks


def get(url, **params):
    response = requests.get(url, params=params, timeout=30)
    response.raise_for_status()
    return response


def studies(nct, limit, journal=None, max_scan=20):
    params = {
        "filter.overallStatus": "COMPLETED",
        "query.term": "AREA[Phase](PHASE2 OR PHASE3 OR PHASE4) AND AREA[HasResults]true",
        "pageSize": min(limit, 50),
    }
    if nct:
        params["filter.ids"] = nct
    elif journal:
        # Citation hits include background references. Verify result papers in PubMed.
        params["query.term"] += f' AND AREA[ReferenceCitation]"{journal}"'
        params["pageSize"] = 50
    pages = 0
    while True:
        page = get(API, **params).json()
        for study in page["studies"]:
            yield study
            if not journal or nct:
                limit -= 1
                if not limit:
                    return
        pages += 1
        if not page.get("nextPageToken") or (journal and pages >= max_scan):
            return
        params["pageToken"] = page["nextPageToken"]


def fetch(db, ids):
    time.sleep(0.35)  # NCBI anonymous E-utilities rate limit
    return ET.fromstring(get(EFETCH, db=db, id=",".join(ids), retmode="xml").content)


def plain(nodes):
    return " ".join("".join(node.itertext()) for node in nodes)


def publications(study, journals, errors):
    protocol = study["protocolSection"]
    nct = protocol["identificationModule"]["nctId"]
    refs = protocol.get("referencesModule", {}).get("references", [])
    ids = sorted(
        {
            r["pmid"]
            for r in refs
            if r.get("pmid") and r.get("type") in ("RESULT", "DERIVED")
        }
    )
    for start in range(0, len(ids), 100):
        try:
            records = fetch("pubmed", ids[start : start + 100])
        except (requests.RequestException, ET.ParseError, ValueError) as exc:
            errors.append(str(exc))
            continue
        for paper in records.findall("PubmedArticle"):
            journal = paper.findtext(".//ISOAbbreviation")
            if journal not in journals:
                continue
            pmid = paper.findtext("./MedlineCitation/PMID")
            title = plain(paper.findall(".//ArticleTitle"))
            abstract = plain(paper.findall(".//AbstractText"))
            primary = primary_publication(title, abstract, nct)
            item = {
                "pmid": pmid,
                "title": title,
                "journal": journal,
                "primary": primary,
                "checks": [],
            }
            if primary:
                sources = {"pubmed": abstract}
                pmc = paper.findtext(".//ArticleId[@IdType='pmc']")
                if pmc:
                    item["pmc"] = pmc
                    try:
                        xml = fetch("pmc", [pmc.removeprefix("PMC")])
                        sources["pmc"] = plain(xml.findall(".//body//p"))
                    except (
                        requests.RequestException,
                        ET.ParseError,
                        ValueError,
                    ) as exc:
                        errors.append(f"{pmc} {exc}")
                for source, text in sources.items():
                    item["checks"].extend(
                        dict(check, source=source) for check in reconcile(study, text)
                    )
            yield item


def fda_link(study, application):
    """Search FDA review PDFs for the sponsor's protocol number. A URL alone is no match."""
    import pymupdf

    protocol = (
        study["protocolSection"]["identificationModule"]
        .get("orgStudyIdInfo", {})
        .get("id", "")
    )
    result = get(
        "https://api.fda.gov/drug/drugsfda.json",
        search=f'application_number:"{application}"',
    ).json()["results"][0]
    reviews = []
    tokens = re.findall(r"[a-zA-Z0-9]+", protocol)
    pattern = (
        re.compile(r"\b" + r"[\s-]*".join(tokens) + r"\b", re.IGNORECASE)
        if len("".join(tokens)) >= 6
        else None
    )
    for submission in result.get("submissions", []):
        for doc in submission.get("application_docs", []):
            url = doc.get("url", "").replace("http://", "https://")
            if (
                "review" not in doc.get("type", "").lower()
                or urlparse(url).hostname != "www.accessdata.fda.gov"
            ):
                continue
            review = {"url": url, "match_page": None}
            reviews.append(review)
            if pattern and url.lower().endswith(".pdf"):
                try:
                    with pymupdf.open(stream=get(url).content, filetype="pdf") as pdf:
                        review["match_page"] = next(
                            (
                                page.number + 1
                                for page in pdf
                                if pattern.search(page.get_text())
                            ),
                            None,
                        )
                except (requests.RequestException, RuntimeError, ValueError) as exc:
                    review["error"] = str(exc)
    return {
        "application": application,
        "sponsor": result.get("sponsor_name"),
        "protocol": protocol,
        "reviews": reviews,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nct", type=str.upper)
    parser.add_argument(
        "--journal",
        type=str.lower,
        choices=sorted(j.lower() for j in set(JOURNALS) | set(JOURNALS.values())),
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum studies (matching studies with --journal)",
    )
    parser.add_argument(
        "--max-scan", type=int, default=20, help="Maximum CT.gov pages with --journal"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only network audit (also the default)",
    )
    parser.add_argument(
        "--fda", type=str.upper, help="NDA or BLA number for a single --nct"
    )
    args = parser.parse_args()
    if (
        args.max_scan < 1
        or args.limit < 1
        or (args.nct and not re.fullmatch(r"NCT\d{8}", args.nct))
    ):
        parser.error("Expected positive limit and max-scan and a valid NCT identifier")
    if args.fda and (not args.nct or not re.fullmatch(r"(?:NDA|BLA)\d{6}", args.fda)):
        parser.error("--fda requires --nct and an application like NDA022341")
    journals = {
        v
        for k, v in JOURNALS.items()
        if not args.journal or args.journal in (k.lower(), v.lower())
    }
    report = {"studies": [], "errors": [], "inspected": 0}
    try:
        journal = next(iter(journals)) if args.journal else None
        for study in studies(args.nct, args.limit, journal, args.max_scan):
            report["inspected"] += 1
            errors = []
            papers = list(publications(study, journals, errors))
            if journal and not args.nct and not papers:
                nct = study["protocolSection"]["identificationModule"]["nctId"]
                report["errors"].extend(f"{nct} {error}" for error in errors)
                continue
            if papers or args.nct or errors:
                item = {
                    "nct": study["protocolSection"]["identificationModule"]["nctId"],
                    "publications": papers,
                    "errors": errors,
                }
                report["studies"].append(item)
                if args.fda:
                    item["fda"] = fda_link(study, args.fda)
                if len(report["studies"]) >= args.limit:
                    break
    except (requests.RequestException, ValueError) as exc:
        report["errors"].append(str(exc))
    print(json.dumps(report, indent=2))
    return int(bool(report["errors"] or any(s["errors"] for s in report["studies"])))


if __name__ == "__main__":
    raise SystemExit(main())
