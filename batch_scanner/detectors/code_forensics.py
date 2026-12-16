"""Static review leads only. Never execute package code or extract archive members.
scan_archive accepts a directory, single script, or ZIP. Notebook lines count code
cells concatenated with newlines. Dependencies are literal paths, not resolved macros.
"""

import hashlib
import json
import re
import zipfile
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

EXTENSIONS = {".do", ".r", ".rmd", ".py", ".ipynb", ".m"}
MODEL = re.compile(
    r"\b(reg(?:ress)?|reghdfe|areg|ivreg2|xtreg|rdrobust|fixest|feols|lm|ols|wls)\b",
    re.IGNORECASE,
)
TARGET = re.compile(r"(?:table|tab|figure|fig|result|output)[ _.-]*\w*", re.IGNORECASE)
SEED = re.compile(
    r"\b(?:set\.seed|(?:np|numpy)\.random\.seed|set seed|rng)\b", re.IGNORECASE
)
DRAW = re.compile(
    r"\b(?:rnorm|runif|runiform|rnormal|sample|randn?|(?:np|numpy)\.random\.(?!seed)\w+)\s*\(",
    re.IGNORECASE,
)
SIM = re.compile(
    r"\b(?:simulat\w*|bootstrap\w*|monte[ _-]?carlo|permutation\w*)\b", re.IGNORECASE
)
CALLS = {
    "scripts": r"do|run|source|execfile",
    "inputs": r"use|merge|append|import (?:delimited|excel)|read[._]\w+|readRDS|load|readtable|csvread|open",
    "outputs": r"save(?:as|fig)?|export (?:delimited|excel)|esttab|outreg2|putexcel|write[._]?\w*|to_\w+|ggsave|writetable|csvwrite|saveRDS",
}
LITERAL = re.compile(r"""["']([^"'\n]+\.[a-zA-Z0-9]{1,8})["']""")


def statements(text, ext):
    """Join continuations and preserve physical start/end lines."""
    pending = ""
    depth = 0
    fenced = ext != ".rmd"
    block = False
    for i, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if ext == ".rmd" and s.startswith("```"):
            fenced = bool(re.match(r"```\s*\{[rR]\b", s))
            continue
        if not fenced or not s:
            continue
        if ext == ".do":
            if s.startswith("/*"):
                block = True
            if block:
                block = "*/" not in s
                yield i, i, s, True
                continue
            marker = r"\*|//"
        else:
            marker = "%" if ext == ".m" else "#"
        if re.match(marker, s):
            yield i, i, s, True
            continue
        if not pending:
            start = i
        continuation = s.endswith(("///", "...", "\\"))
        if continuation:
            s = re.sub(r"(?:///|\.\.\.|\\)$", "", s)
        inline = {".do": "//", ".m": "%"}.get(ext, "#")
        s = re.split(r"\s+" + inline, s, maxsplit=1)[0]
        pending += " " + s
        masked = re.sub(r"""("[^"]*"|'[^']*')""", "", s)
        depth += masked.count("(") - masked.count(")")
        if not continuation and depth <= 0:
            yield start, i, pending.strip(), False
            pending = ""
            depth = 0


def specification(s, ext):
    m = next(
        (
            match
            for match in MODEL.finditer(s)
            if ext == ".do" or s[match.end() :].lstrip().startswith("(")
        ),
        None,
    )
    if not m:
        return
    method = m[1].lower()
    tail = s[m.end() :].strip()
    if ext == ".do":
        if not re.fullmatch(
            r"(?:(?:qui(?:etly)?|cap(?:ture)?|noisily|eststo(?: \w+)?\s*:)\s*)*",
            s[: m.start()],
            re.IGNORECASE,
        ):
            return
        body, _, options = tail.partition(",")
        body = re.split(r"\s+(?:if|in)\s+", body, maxsplit=1)[0]
    else:
        if not tail.startswith("("):
            return
        body = tail[1:].split(",")[0].split(")")[0].split("|")[0]
        if method in ("ols", "wls", "rdrobust") and "~" not in body and "," in tail:
            body += " " + tail.split(",")[1].split(")")[0]
        options = tail
    terms = re.findall(r"[\w.$]+", body)
    if len(terms) < 2:
        return
    cluster = re.search(
        r"\b(?:cl(?:u(?:s(?:t(?:e(?:r)?)?)?)?)?|clustered)\s*(?:\(|=|\s)\s*~?([\w.]+)?",
        options,
        re.IGNORECASE,
    )
    robust = re.search(r"\b(?:robust|HC[0-5]?|hetero)\b", options, re.IGNORECASE)
    if ext == ".do":
        robust = robust or re.search(
            r"(?:^|\s|\()(?:r|ro|rob|robu|robus)(?=\s|$|\))", options, re.IGNORECASE
        )
    clustered = cluster or re.search(
        r"""cov_type\s*=\s*['"]cluster|vcov\s*=\s*~""", options, re.IGNORECASE
    )
    bandwidth = re.search(
        r"\b(?:h|bw|bandwidth)\s*(?:\(|=)\s*([^,)]+)", options, re.IGNORECASE
    )
    absorb = re.search(r"\b(?:absorb|a)\(([^)]+)\)", options, re.IGNORECASE)
    fixed = (
        absorb[1]
        if absorb
        else "fe"
        if re.search(r"\bfe\b", options, re.IGNORECASE)
        else None
    )
    if method == "feols" and "|" in tail:
        fixed = tail.split("|")[1].split(",")[0].split(")")[0].strip()
    return {
        "method": method,
        "outcome": terms[0],
        "predictors": terms[1:],
        "se": "cluster" if clustered else "robust" if robust else "unspecified",
        "cluster": cluster[1] if cluster else None,
        "bandwidth": bandwidth[1].strip() if bandwidth else None,
        "fixed_effects": fixed,
    }


def dependencies(s):
    for kind, pattern in CALLS.items():
        for match in re.finditer(r"\b(?:" + pattern + r")\b", s, re.IGNORECASE):
            rest = s[match.end() :]
            if not re.match(r"\s|\(", rest):
                continue
            quoted = LITERAL.search(rest)
            if quoted:
                yield kind, quoted[1]
            else:
                bare = re.search(
                    r"(?:^\s+|\busing\s+)([\w./$-]+\.[a-zA-Z0-9]+)\b", rest
                )
                if bare:
                    yield kind, bare[1]


def scan_files(files):
    """Map relative filenames to bytes or text and return JSON-serializable leads."""
    manifest = []
    specs = []
    leads = []
    related = {}
    for name, raw in sorted(files.items()):
        ext = Path(name).suffix.lower()
        if ext not in EXTENSIONS:
            continue
        data = raw.encode() if isinstance(raw, str) else raw
        text = data.decode("utf-8-sig", errors="replace")
        base = {"path": name, "sha256": hashlib.sha256(data).hexdigest()}
        info = dict(
            **base,
            scripts=[],
            inputs=[],
            outputs=[],
            targets=[],
            master=bool(
                re.search(
                    r"^(?:master|main|run[_-]?all)\b", Path(name).stem, re.IGNORECASE
                )
            ),
        )
        manifest.append(info)
        if ext == ".ipynb":
            try:
                text = "\n".join(
                    "".join(c["source"])
                    for c in json.loads(text)["cells"]
                    if c["cell_type"] == "code"
                )
            except (ValueError, KeyError, TypeError):
                info["error"] = "invalid notebook"
                continue
        seed = draw = None
        tainted = {}
        comments = []
        check_heading = None
        documented = bool(SIM.search(Path(name).stem.replace("_", " ")))
        recent = []
        start_specs = len(specs)
        target = name if TARGET.search(Path(name).stem) else None
        lines = text.splitlines()
        for first, last, s, comment in statements(text, ext):
            evidence = dict(
                **base,
                line=first,
                end_line=last,
                context="\n".join(lines[max(0, first - 2) : last + 1])[:1000],
            )
            if comment:
                recent.append((first, s))
                if re.search(r"placebo|robustness|sensitivity", s, re.IGNORECASE):
                    check_heading = evidence
                if check_heading and MODEL.search(s):
                    comments.append(evidence)
                    check_heading = None
                if TARGET.search(s):
                    target = s
                continue
            check_heading = None
            deps = list(dependencies(s))
            if ext == ".do" and re.match(r"(?:use|clear|import)\b", s, re.IGNORECASE):
                tainted.clear()
            for kind, path in deps:
                if path not in info[kind]:
                    info[kind].append(path)
                if kind == "outputs" and TARGET.search(path):
                    info["targets"].append(path)
                    target = path
                    if len(specs) > start_specs:
                        specs[-1]["target"] = path
            spec = specification(s, ext)
            if spec:
                spec.update(evidence, target=target)
                specs.append(spec)
                key = (spec["method"], spec["outcome"], spec["predictors"][0])
                previous = related.get(key)
                if previous:
                    changes = []
                    if previous["bandwidth"] != spec["bandwidth"]:
                        changes.append("bandwidth")
                    if (
                        previous["se"] != spec["se"]
                        or previous["cluster"] != spec["cluster"]
                    ):
                        changes.append("standard_errors")
                    if changes:
                        leads.append(
                            dict(
                                kind="specification_drift",
                                changes=changes,
                                previous=previous,
                                current=spec,
                                **evidence,
                            )
                        )
                related[key] = spec
            if re.match(r"duplicates\s+drop\b.*,.*\bforce\b", s, re.IGNORECASE):
                leads.append(dict(kind="forced_duplicate_drop", **evidence))
            if re.match(r"(?:drop|keep)\s+(?:if|in)\b", s, re.IGNORECASE) or re.search(
                r"\b(?:filter|subset)\(.*(?:!=|%in%|[<>]=?)", s
            ):
                leads.append(dict(kind="sample_selection", **evidence))
            if SEED.search(s):
                seed = evidence
                draw = None
                tainted.clear()
                described = documented or any(
                    SIM.search(c) for n, c in recent if first - n <= 4
                )
            if seed:
                assignment = re.match(
                    r"(?:gen(?:erate)?|replace)?\s*([\w.]+)\s*(?:<-|=(?!=))\s*(.*)", s
                )
                if DRAW.search(s):
                    draw = evidence
                if assignment:
                    lhs, rhs = assignment.groups()
                    source = next(
                        (tainted[n] for n in re.findall(r"\w+", rhs) if n in tainted),
                        None,
                    )
                    if DRAW.search(rhs):
                        tainted[lhs] = evidence
                    elif source:
                        tainted[lhs] = source
                    else:
                        tainted.pop(lhs, None)
                export = next(
                    (
                        p
                        for k, p in deps
                        if k == "outputs" and p.lower().endswith((".csv", ".xlsx"))
                    ),
                    None,
                )
                if (
                    draw
                    and export
                    and not described
                    and (TARGET.search(export) or target)
                ):
                    names = re.findall(r"\w+", LITERAL.sub("", s))
                    if ext == ".do" and re.match(
                        r"export (?:delimited|excel)\s+using", s, re.IGNORECASE
                    ):
                        names = list(tainted)
                    origin = next((tainted[n] for n in names if n in tainted), None)
                    if origin:
                        leads.append(
                            dict(
                                kind="seeded_export",
                                seed=seed,
                                draw=origin,
                                output=export,
                                **evidence,
                            )
                        )
            if re.search(
                r"\bputexcel\s+[A-Z]+\d+\s*=\s*[-+.\d]|\b(?:results?|tables?|estimates?|coefficients?|pvalues?)\w*\s*(?:\.i?loc)?\s*(?:\[.*?\]|\(.*?\)|\$\w+)\s*(?:<-|=)\s*[-+.\d]|\breplace\s+(?:coef|pval|estimate|result|se)\w*\s*=\s*[-+.\d]+\s+(?:if|in)\b",
                s,
                re.IGNORECASE,
            ):
                leads.append(dict(kind="manual_override", **evidence))
        info["master"] |= bool(info["scripts"])
        if len(specs) > start_specs:
            for evidence in comments:
                leads.append(
                    dict(
                        kind="commented_check", reported=specs[start_specs], **evidence
                    )
                )
    return {"manifest": manifest, "specifications": specs, "leads": leads}


def scan_archive(path):
    path = Path(path)
    if path.is_dir():
        return scan_files(
            {
                p.relative_to(path).as_posix(): p.read_bytes()
                for p in path.rglob("*")
                if p.is_file() and not p.is_symlink() and p.suffix.lower() in EXTENSIONS
            }
        )
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            members = [
                m
                for m in archive.infolist()
                if Path(m.filename).suffix.lower() in EXTENSIONS
            ]
            if sum(m.file_size for m in members) > 128 * 1024**2:
                raise ValueError("Script payload exceeds 128 MiB")
            return scan_files({m.filename: archive.read(m) for m in members})
    return scan_files({path.name: path.read_bytes()})


def check_repository(repository, ref="HEAD", session=None):
    """Check a public GitHub owner/repo. A missing ref does not imply a dead repo."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repository):
        raise ValueError("Expected owner/repo")
    if session is None:
        session = requests.Session()
        session.mount(
            "https://",
            HTTPAdapter(
                max_retries=Retry(
                    total=2,
                    backoff_factor=0.5,
                    status_forcelist=[429, 500, 502, 503, 504],
                )
            ),
        )
    result = {
        "repository": repository,
        "ref": ref,
        "status": "unknown",
        "commit_sha": None,
    }
    url = f"https://api.github.com/repos/{repository}"
    try:
        for endpoint in (url, url + "/commits/" + requests.utils.quote(ref, safe="")):
            response = session.get(endpoint, timeout=15)
            if response.status_code == 404:
                result["status"] = (
                    "missing_or_private" if endpoint == url else "missing_ref"
                )
                return result
            response.raise_for_status()
        sha = response.json()["sha"]
        if re.fullmatch("[0-9a-f]{40}", sha):
            result.update(status="available", commit_sha=sha)
    except (requests.RequestException, ValueError, KeyError, TypeError):
        pass
    return result
