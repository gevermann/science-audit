"""Exploratory RCT triage. Run with python -m tools.scanners.rct_carlisle_scanner.
Stouffer assumes independence, often false for baseline measurements. Registry
comparisons are with the current record, not proof of a historical change.
"""

import argparse
import hashlib
import json
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import requests
from lxml import etree
from scipy.special import ndtr, ndtri

from tools import db
from tools.ingest import PMC_S3_BASE

OUT = db.ROOT_DIR / "data/sweeps/clinical_scanners"
CACHED = OUT.parent / "registry_xray/nct"
SCANNER = "rct_carlisle"
NCT = re.compile(r"\bNCT\d{8}\b", re.IGNORECASE)
ALPHA = 1e-5


def high_cited(limit):
    folder = OUT / "high_cited"
    folder.mkdir(exist_ok=True, parents=True)
    manifest = folder / "papers.json"
    if not manifest.exists():
        query = 'OPEN_ACCESS:y AND PUB_TYPE:"Randomized Controlled Trial" AND ABSTRACT:NCT0* AND CITED:[500 TO *]'
        r = requests.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": query, "format": "json", "pageSize": 150},
            timeout=90,
        )
        r.raise_for_status()
        rows = sorted(
            (x for x in r.json()["resultList"]["result"] if x.get("pmcid")),
            key=lambda x: int(x["citedByCount"]),
            reverse=True,
        )
        manifest.write_text(json.dumps(rows, indent=2))

    def cache(row):
        pmc = row["pmcid"]
        path = folder / (pmc + ".xml")
        if not path.exists():
            r = requests.get(PMC_S3_BASE, params={"list-type": 2, "prefix": pmc + "."}, timeout=25)
            r.raise_for_status()
            keys = [
                k.text
                for k in etree.fromstring(r.content).findall(".//{*}Key")
                if re.fullmatch(rf"({pmc}\.\d+)/\1\.xml", k.text)
            ]
            if not keys:
                return None
            key = max(keys, key=lambda k: int(k.split(".")[1].split("/")[0]))
            r = requests.get(PMC_S3_BASE + "/" + key, timeout=30)
            r.raise_for_status()
            path.write_bytes(r.content)
        return path, int(row["citedByCount"])

    with ThreadPoolExecutor(5) as pool:
        return [p for p in pool.map(cache, json.loads(manifest.read_text())[:limit]) if p]


def text(node):
    return " ".join(" ".join(node.itertext()).replace("−", "-").split()) if node is not None else ""


def registry(nct):
    folder = OUT / "registry"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (nct + ".json")
    if not path.exists():
        r = requests.get(
            "https://clinicaltrials.gov/api/v2/studies/" + nct,
            params={
                "fields": "NCTId,PrimaryOutcomeMeasure,PrimaryOutcomeTimeFrame,EnrollmentInfo,OverallStatus,LastUpdatePostDate"
            },
            timeout=25,
        )
        r.raise_for_status()
        payload = r.json()["protocolSection"]
        if payload["identificationModule"]["nctId"] != nct:
            raise ValueError("unexpected registry ID")
        path.write_text(json.dumps(payload, indent=2))
    return json.loads(path.read_text())


def registration(abstract):
    ids = sorted(set(NCT.findall(abstract.upper())))
    return ids[0] if len(ids) == 1 else None


def normalized_tokens(value):
    value = re.sub(r"\b(?:death|deaths|fatality)\b", "mortality", value.lower())
    value = re.sub(r"\b(?:os)\b", "overall survival", value)
    return set(re.findall(r"[a-z]{3,}", value)) - {
        "the",
        "with",
        "primary",
        "time",
        "measure",
        "change",
        "from",
        "baseline",
        "assessed",
        "participants",
        "patients",
        "incidence",
        "rate",
        "number",
        "percentage",
        "weeks",
        "months",
        "days",
        "study",
        "was",
        "and",
        "for",
        "outcome",
        "proportion",
        "defined",
        "end",
        "point",
        "after",
        "were",
        "events",
        "years",
        "clinical",
        "treatment",
        "any",
        "all",
        "mean",
        "score",
    }


def reconcile(abstract, body, record):
    enrolled = record.get("designModule", {}).get("enrollmentInfo", {})
    outcomes = record.get("outcomesModule", {}).get("primaryOutcomes", [])
    status = record.get("statusModule", {})
    result = {"enrollment": enrolled, "registry_outcomes": outcomes, "status": status, "flags": []}
    if re.search(
        r"\b(?:subgroup|secondary analysis|post.hoc|interim|pilot phase|subset|pooled analysis|substudy|extension study)\b",
        abstract,
        re.IGNORECASE,
    ):
        return dict(**result, skip="partial or secondary report")
    if re.search(
        r"(?:primary (?:outcome|end ?point)|sample size|target enrol\w+).{0,70}\b(?:revised|changed|amended|reduced|increased)\b|"
        r"\b(?:revised|changed|amended|reduced|increased)\b.{0,50}(?:primary (?:outcome|end ?point)|sample size|target enrol\w+)",
        body + " " + abstract,
        re.IGNORECASE,
    ):
        return dict(**result, skip="possible disclosure")
    count = re.search(
        r"\b(?:randomly assigned |randomi[sz]ed )?(\d{1,3}(?:[, ]\d{3})+|\d+) (?:eligible )?(?:patients|participants|subjects|adults) "
        r"(?:(?:were |had been )(?:enrolled(?: and )?)?(?:randomi[sz]ed|randomly assigned)|underwent randomi[sz]ation)",
        abstract,
        re.IGNORECASE,
    )
    if not count:
        count = re.search(
            r"\b(?:randomly assigned|randomi[sz]ed) (\d{1,3}(?:[, ]\d{3})+|\d+) (?:patients|participants|subjects|adults)\b",
            abstract,
            re.IGNORECASE,
        )
    if count:
        n = int(re.sub(r"\D", "", count[1]))
        result.update(reported_n=n, sample_quote=count[0])
        actual = enrolled.get("count") or 0
        if (
            enrolled.get("type") == "ACTUAL"
            and actual
            and status.get("overallStatus") == "COMPLETED"
            and abs(n - actual) >= max(50, 0.30 * actual)
            and not re.search(
                r"\b(?:platform trial|ongoing|multiple phases|phase 1[/–-]2)\b", abstract, re.IGNORECASE
            )
        ):
            result["flags"].append("enrollment discrepancy")
    outcome = re.search(
        r"\bprimary (?:efficacy )?(?:outcome|end ?point)s?(?: measures?)?(?: (?:was|is|were|are)|\s*:) ((?:[^.;]|\.(?=\w)|\.(?<=i\.e\.)|\.(?<=e\.g\.)){4,240})",
        abstract,
        re.IGNORECASE,
    )
    if outcome and outcomes:
        result["reported_outcome"] = outcome[1]
        a = normalized_tokens(outcome[1])
        for abbrev in re.findall(r"\b[A-Z]{2,}s?\b", outcome[1]):
            definition = re.search(r"((?:[\w-]+\s+){2,8})\(" + abbrev + r"\)", abstract)
            if definition:
                a |= normalized_tokens(definition[1])
        b = normalized_tokens(" ".join(x.get("measure", "") for x in outcomes))
        if a and b and a.isdisjoint(b):
            result["flags"].append("possible primary outcome mismatch")
    return result


@dataclass(frozen=True)
class Arm:
    n: int
    mean: float
    sd: float
    mean_unit: float
    sd_unit: float


def unit(s):
    return 10.0 ** (-len(s.partition(".")[2]))


def plausible(label, arms):
    # Conservative screening floors for common adult measures in stated units.
    # Other measures cannot reliably distinguish SD from SEM using aggregates.
    for arm in arms:
        if arm.sd <= 0 or arm.n < 5 or arm.sd < arm.sd_unit / 2:
            return False
        for pattern, low, high in [
            (r"\bage\b(?!.*(?:months|days|weeks))", 1.5, 38),
            (r"\bbmi\b|body mass index", 0.7, 18),
            (r"\bweight\b.*kg", 2, 65),
            (r"\bheight\b.*cm", 2, 30),
            (r"\b(?:systolic|diastolic|sbp|dbp)\b", 3, 50),
        ]:
            if re.search(pattern, label, re.IGNORECASE) and not low <= arm.sd <= high:
                return False
    return True


def excluded(methods):
    return bool(
        re.search(
            r"\b(?:stratifi\w*|minimi[sz]ation|matched trials?|matched[- ](?:pair|group|random)\w*|"
            r"(?:pair|frequency|age|sex|propensity.score)[- ]match\w*|"
            r"(?:cluster[- ]random\w+|cross[- ‐–]?over|post[ -]?hoc|secondary analysis)|"
            r"match(?:ed|ing)\b.{0,45}(?:random|allocat)|(?:random|allocat)\w*.{0,45}\bmatch(?:ed|ing))",
            methods,
            re.IGNORECASE,
        )
    )


def grid(table):
    spans = {}
    for tr in table.xpath(".//tr"):
        cells = {}
        cursor = 0
        for i, (value, remaining) in list(spans.items()):
            cells[i] = value
            if remaining == 1:
                del spans[i]
            else:
                spans[i] = (value, remaining - 1)
        for cell in tr.xpath("./th|./td"):
            while cursor in cells:
                cursor += 1
            value = text(cell)
            for _ in range(min(int(cell.get("colspan", 1)), 100)):
                cells[cursor] = value
                remaining = int(cell.get("rowspan", 1)) - 1
                if remaining:
                    spans[cursor] = value, remaining
                cursor += 1
        if cells:
            yield [cells.get(i, "") for i in range(max(cells) + 1)]


def covariates(root):
    tables = root.xpath("//table-wrap[table or alternatives/table]")
    if not tables:
        return {}
    wrap = tables[0]
    label = text(wrap.find("label"))
    if (label and not re.search(r"\b1\b", label)) or not re.search(
        r"baseline|demographic|characteristics|study population",
        text(wrap.find("caption")),
        re.IGNORECASE,
    ):
        return {}
    if re.search(
        r"stratified|follow.up|matched|cross.sectional", text(wrap.find("caption")), re.IGNORECASE
    ):
        return {}
    description = text(wrap)
    if re.search(
        r"\b(?:SEM|S\.?E\.?M\.?|standard error|mean\s*[±(]\s*SE)\b", description, re.IGNORECASE
    ):
        return {}
    rows = list(grid(wrap))
    if any(len(row.xpath("./th[number(@colspan)>1]")) >= 2 for row in wrap.xpath(".//thead/tr")):
        return {}
    header = defaultdict(str)
    sizes = {}
    for row in rows[:5]:
        if any("±" in v or re.search(r"\d\s*\(\d", v) for v in row[1:]):
            break
        for i, value in enumerate(row[1:], 1):
            header[i] += " " + value
            match = re.search(r"\bn\s*(?:=|:)?\s*(\d[\d,]*)", value, re.IGNORECASE)
            if match:
                sizes[i] = int(match[1].replace(",", ""))
            elif row[0].lower() in ("n", "no.", "number of participants") and value.isdigit():
                sizes[i] = int(value)
        if len(sizes) >= 2:
            break
    sizes = {
        i: n
        for i, n in sizes.items()
        if not re.search(
            r"\b(total|overall|all|pooled|combined|subgroup|completers)\b", header[i], re.IGNORECASE
        )
    }
    if not 2 <= len(sizes) <= 12 or any(
        re.search(r"\bcohort\b", header[i], re.IGNORECASE) for i in sizes
    ):
        return {}
    # Table 1 can compare risk strata or clinics inside an RCT. Require
    # positive evidence for intervention columns or named study arms.
    labels = " ".join(header[i] for i in sizes)
    if not (
        re.search(
            r"\b(?:arms?|groups?|placebo|control|sham|usual care|intervention|experimental|treatment|randomi[sz]ed)\b",
            labels + " " + text(wrap.find("caption")),
            re.IGNORECASE,
        )
        or all(re.search(r"\b[A-Z]{2,}\b", header[i]) for i in sizes)
    ):
        return {}
    if any(
        re.fullmatch(r"(?:treatment|intervention|randomi[sz]ation) (?:arm|group)", row[0], re.IGNORECASE)
        for row in rows
    ):
        return {}
    results = {}
    seen = set()
    for row in rows:
        name = row[0]
        if (
            not name
            or max(sizes) >= len(row)
            or re.search(
                r"\b(?:median|IQR|range|CI|follow.up|change|post.intervention|day [1-9]\d*|week [1-9]\d*|intraoperative|surgery time|duration of surgery|after surgery|postoperative)\b",
                name,
                re.IGNORECASE,
            )
        ):
            continue
        arms = []
        for i, n in sizes.items():
            match = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(±|\()\s*(\d+(?:\.\d+)?)(\)?)", row[i])
            if not match or (
                match[2] == "("
                and (
                    not match[4]
                    or not re.search(r"\bSD\b|standard deviation", description, re.IGNORECASE)
                    or re.search(r"%|\b(?:no|number|n)\b", name, re.IGNORECASE)
                    or (not re.search(r"mean|\bSD\b", name, re.IGNORECASE) and "." not in match[3])
                    or not ("." in match[1] or re.search(r"mean|\bSD\b", name, re.IGNORECASE))
                )
            ):
                break
            arms.append(Arm(n, float(match[1]), float(match[3]), unit(match[1]), unit(match[3])))
        if len(arms) == len(sizes) and plausible(name, arms) and tuple(arms) not in seen:
            results.setdefault(name, arms)
            seen.add(tuple(arms))
    return results


def monte_carlo(arms, rng, draws):
    """Parametric null for the one-way ANOVA F ratio with printed precision.
    Simulate normal arm means and independent chi-square sample variances.
    Share one latent mean across arms, jittering its phase on the rounding grid.
    Use mid-p for discrete ties and a half-count correction at the endpoints.
    """
    n, mean, sd, dm, ds = (
        np.array(v) for v in zip(*[(a.n, a.mean, a.sd, a.mean_unit, a.sd_unit) for a in arms])
    )
    center = np.average(mean, weights=n)
    sigma = np.sqrt(np.average(sd**2, weights=n - 1))

    def ratio(m, s):
        grand = np.average(m, weights=n, axis=-1)
        between = ((m - np.expand_dims(grand, -1)) ** 2 * n).sum(axis=-1)
        within = (s**2 * (n - 1)).sum(axis=-1)
        return between / np.maximum(within, 1e-20)

    obs = ratio(mean, sd)
    shape = (draws, len(n))
    latent = center + rng.uniform(-0.5, 0.5, (draws, 1)) * dm.max()
    means = latent + rng.standard_normal(shape) * sigma / np.sqrt(n)
    devs = sigma * np.sqrt(rng.chisquare(n - 1, shape) / (n - 1))
    null = ratio(np.rint(means / dm) * dm, np.rint(devs / ds) * ds)
    tied = np.isclose(null, obs, atol=1e-14, rtol=1e-10)
    return float((((null > obs) & ~tied).sum() + 0.5 * tied.sum() + 0.5) / (draws + 1))


def combined(zs):
    z = float(sum(zs) / np.sqrt(len(zs)))
    p = float(2 * ndtr(-abs(z)))
    return {
        "z": z,
        "two_sided_p": p,
        "direction": "overbalanced" if z > 0 else "imbalanced",
        "flag": p < ALPHA,
    }


def inspect(path, draws):
    root = etree.parse(path, etree.XMLParser(resolve_entities=False))
    meta = root.find(".//article-meta")
    abstract = " ".join(text(a) for a in meta.findall("abstract"))
    title = text(meta.find("title-group/article-title"))
    authors = []
    for person in meta.xpath('.//contrib[@contrib-type="author"]/name'):
        name = " ".join(text(person.find(k)) for k in ["given-names", "surname"]).strip()
        if name:
            authors.append(name)
    nct = registration(abstract) if NCT.search(abstract) else registration(text(root.find("body")))
    paper = {"pmcid": path.stem, "title": title, "nct": nct, "authors": authors, "rows": []}
    body = " ".join(text(p) for p in root.xpath("//body//sec/p"))
    methods = " ".join(
        text(s)
        for s in root.xpath("//body//sec")
        if re.search(r"method|random|allocat|design|matching", text(s.find("title")), re.IGNORECASE)
    )
    if excluded(title + " " + abstract + " " + methods):
        paper["skip"] = "restricted allocation or design"
    elif not re.search(r"\brandom(?:i[sz]|ly)", title + " " + abstract + " " + methods, re.IGNORECASE):
        paper["skip"] = "randomization not established"
    else:
        rng = np.random.default_rng(int(hashlib.sha256(path.stem.encode()).hexdigest()[:16], 16))
        for name, arms in covariates(root).items():
            p = monte_carlo(arms, rng, draws)
            paper["rows"].append({"covariate": name, "arms": [vars(a) for a in arms], "p": p})
        if len(paper["rows"]) >= 3:
            paper["balance"] = combined([ndtri(row["p"]) for row in paper["rows"]])
        else:
            paper["skip"] = "fewer than three usable covariates"
    return paper, abstract, body


def portfolios(papers):
    groups = defaultdict(dict)
    for p in papers:
        if p.get("balance") and p.get("nct"):
            for author in p["authors"]:
                groups[author].setdefault(p["nct"], p["balance"]["z"])
    return {
        author: dict(trials=list(group), **combined(list(group.values())))
        for author, group in groups.items()
        if len(group) > 1
    }


def sample(limit):
    # Enrich for assessable tables before looking at any p-values.
    selected = []
    for f in sorted(CACHED.glob("*.xml")):
        root = etree.parse(f, etree.XMLParser(resolve_entities=False))
        if len(covariates(root)) >= 3:
            selected.append((f, None))
            if len(selected) == limit:
                break
    return selected


def sweep(paths, draws, log, label):
    if not paths or draws < 1:
        raise ValueError("Need at least one XML and a positive draw count")
    start = time.monotonic()
    data = [inspect(path, draws) for path, _ in paths]
    papers = [p for p, _, _ in data]
    for p, (_, cites) in zip(papers, paths):
        p["citations"] = cites
    lookup = time.monotonic()
    ids = sorted({p["nct"] for p in papers if p["nct"]})

    def query(nct):
        try:
            return registry(nct)
        except requests.RequestException as exc:
            return {"error": str(exc)}

    with ThreadPoolExecutor(3) as pool:
        records = dict(zip(ids, pool.map(query, ids)))
    for p, abstract, body in data:
        if p["nct"]:
            rec = records[p["nct"]]
            p["registry"] = rec if "error" in rec else reconcile(abstract, body, rec)
    authors = portfolios(papers)
    flagged = [
        p["pmcid"]
        for p in papers
        if p.get("balance", {}).get("flag") or p.get("registry", {}).get("flags")
    ]
    flagged_authors = [name for name, group in authors.items() if group["flag"]]
    elapsed = time.monotonic() - start
    stats = {
        "sample": label,
        "papers": len(papers),
        "draws": draws,
        "rows": sum(len(p["rows"]) for p in papers),
        "tests": sum("balance" in p for p in papers),
        "portfolios": len(authors),
        "nct_ids": len(ids),
        "registry_errors": sum("error" in r for r in records.values()),
        "registered_reports": sum("registry" in p for p in papers),
        "sample_sizes": sum("reported_n" in p.get("registry", {}) for p in papers),
        "primary_outcomes": sum("reported_outcome" in p.get("registry", {}) for p in papers),
        "flagged": flagged,
        "flagged_authors": flagged_authors,
        "seconds": elapsed,
        "baseline_sec": lookup - start,
        "ms_per_paper": 1000 * elapsed / len(papers),
    }
    if log:
        items = stats["rows"] + stats["registered_reports"]
        raw = len(flagged) + len(flagged_authors)
        run = db.log_sweep_run(
            SCANNER, label, len(papers), items, raw, duration_sec=elapsed, metrics=stats
        )
        stats["sweep_id"] = run
        stats["benchmark_id"] = db.add_detector_benchmark(
            SCANNER,
            "smoke",
            len(papers),
            items,
            elapsed,
            raw_hits=raw,
            notes=f"{label} sweep {run}, includes registry lookup, excludes selection",
        )
    print(json.dumps(stats, indent=2))
    (OUT / f"{label}.json").write_text(
        json.dumps({"stats": stats, "papers": papers, "portfolios": authors}, indent=2)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="*")
    parser.add_argument("--cached", type=int, default=50)
    parser.add_argument("--high-cited", type=int, default=0)
    parser.add_argument("--draws", type=int, default=100000)
    parser.add_argument("--log", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.files:
        sweep([(f, None) for f in args.files], args.draws, args.log, "rct_files")
    elif args.cached:
        sweep(sample(args.cached), args.draws, args.log, "rct_cached")
    if args.high_cited:
        sweep(high_cited(args.high_cited), args.draws, args.log, "rct_high_cited")


if __name__ == "__main__":
    main()
