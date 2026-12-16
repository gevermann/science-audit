"""High-precision JATS checks using the local sweep scanners' numerical kernels."""

import itertools
import json
import logging
import math
import re
from collections import Counter
from fractions import Fraction
from pathlib import Path

import requests
from lxml import etree
from scipy import stats as scipy_stats
from tools.scanners import ctgov_outcome_switch_scanner as switch
from tools.scanners import ctgov_results_vs_publication_diff_scanner as registry
from tools.scanners import grim_bhatia_davis_order_stats_scanner as grim
from tools.scanners import regression_categorical_table_closure_scanner as effects
from tools.scanners import statcheck_continuous_pooled_closure_scanner as stats
from tools.scanners import stats_regression_closure_scanner as regression
from tools.scanners import survival_km_ledger_closure_scanner as km

LOG = logging.getLogger(__name__)


def _summaries(headers, row, note):
    """Accept a row-specific N or a single explicit arm size in the column."""
    if headers.count("n") == headers.count("mean") == 1:
        n = row[headers.index("n")]
        if re.fullmatch(r"[1-9]\d{0,6}", n):
            sd = row[headers.index("sd")] if headers.count("sd") == 1 else None
            yield int(n), row[headers.index("mean")], sd, headers.index("mean")
        return
    for j, header in enumerate(headers[1:], 1):
        sizes = grim.N.findall(header)
        if len(sizes) != 1 or len(sizes[0]) > 7:
            continue
        kind = grim.summary_kind(row[0] + " " + header, note)
        if kind == "mean":
            yield int(sizes[0]), row[j], None, j
        elif (
            kind == "sd"
            and "%" not in row[j]
            and (pair := grim.PAIR.fullmatch(row[j]))
            and not pair[4]
        ):
            yield int(sizes[0]), pair[1], pair[2] or pair[3], j


def _wide(token):
    # Allow a full last printed unit, including truncation and both rounding ties.
    lo, hi = grim.interval(token)
    return Fraction(token) - (hi - lo), Fraction(token) + (hi - lo)


def _integer_failure(mean, sd, n, low, high):
    proof = grim.grim(mean, sd, n, low, high)
    if not proof:
        return
    # Require the contradiction to survive widening. For integer data, sum of
    # squares and sum have identical parity, for either variance convention.
    a, b = _wide(mean)
    for m in proof["tested_n"]:
        for total in range(math.ceil(a * m), math.floor(b * m) + 1):
            if not sd or proof["reason"] == "GRIM":
                return
            left, right = _wide(sd)
            offset = Fraction(total**2, m)
            for divisor in (m - 1, m):
                start = math.ceil(offset + divisor * max(0, left) ** 2)
                if start + (total - start) % 2 <= offset + divisor * right**2:
                    return
    return proof["reason"].lower()


def _grim(table, headers, rows, methods):
    headers = list(map(grim.norm, headers))
    note = grim.norm(table["ctx"])
    ctx = " ".join([note, *headers])
    if any(
        rx.search(ctx) for rx in (grim.EXCLUDE, grim.MISSING, grim.AMBIG, grim.MEDIAN)
    ):
        return
    for i, data in enumerate(rows, (table["head"] or 1) + 1):
        row = list(map(grim.norm, data))
        label = row[0]
        if any(
            rx.search(label) for rx in (grim.EXCLUDE, grim.MISSING, grim.AMBIG, grim.N)
        ):
            continue
        domain = grim.scale(label, note + " " + methods, None)
        if not domain or re.search(
            r"\b(?:per|average|rate|daily|weekly|monthly)\b|/", label
        ):
            continue
        scale, low, high = domain
        for n, mean, sd, col in _summaries(headers, row, note):
            if n < 2 or not all(
                re.fullmatch(r"\d{1,5}(?:\.\d{1,6})?", v)
                for v in (mean, sd)
                if v is not None
            ):
                continue
            evidence = {
                "row": i,
                "column": col + 1,
                "label": label[:100],
                "n": n,
                "mean": mean,
                "sd": sd,
                "scale": scale,
            }
            if high is not None and (proof := grim.bounded(mean, sd, n, low, high)):
                if proof["reason"] == "mean":
                    a, b = _wide(mean)
                    if a <= high and b >= low:
                        continue
                else:
                    a, b = _wide(mean)
                    x = max(a, min(b, Fraction(low + high, 2)))
                    if max(0, _wide(sd)[0]) ** 2 <= Fraction(n, n - 1) * (x - low) * (
                        high - x
                    ):
                        continue
                yield "bhatia_davis", dict(evidence, **proof)
            elif (
                scale in grim.INTEGER
                and n <= 99
                and 0 <= float(mean) <= 1000
                and re.fullmatch(r"\d+\.\d{2,}", mean)
                and (not sd or float(sd) <= 1000)
                and not grim.MISSING.search(methods)
            ) and (rule := _integer_failure(mean, sd, n, low, high)):
                yield rule, evidence


VARIANCE_F_RX = re.compile(
    r"\b(?:variance[- ]?test|f[- ]?test(?:s)?\s+(?:for|of)\s+(?:equal|homogen)|"
    r"equality\s+of\s+variance|homogeneity\s+of\s+variance|levene|bartlett|"
    r"two[- ]?(?:tailed|sided)\s+f[- ]?test|f[- ]?test\s+to\s+compare\s+variance)\b",
    re.IGNORECASE,
)


def _is_consistent_two_tailed_f(hit, context_text: str) -> bool:
    if str(hit.get("test", "")).upper() != "F" or not VARIANCE_F_RX.search(
        context_text
    ):
        return False
    df = hit.get("df")
    if not isinstance(df, (list, tuple)) or len(df) != 2:
        return False
    m = re.search(r"=\s*([0-9]+(?:\.[0-9]+)?)", hit.get("match", ""))
    if not m:
        return False
    f_tok = m.group(1)
    try:
        f_val, d1, d2 = float(f_tok), float(df[0]), float(df[1])
    except ValueError:
        return False
    if d1 <= 0 or d2 <= 0 or f_val <= 0:
        return False
    dec = len(f_tok.partition(".")[2]) if "." in f_tok else 0
    half = 0.5 * (10.0**-dec)
    two_vals = [
        min(
            1.0,
            2.0
            * min(
                float(scipy_stats.f.cdf(x, d1, d2)), float(scipy_stats.f.sf(x, d1, d2))
            ),
        )
        for x in (max(1e-12, f_val - half), f_val, f_val + half)
    ]
    two_lo, two_hi = min(two_vals), max(two_vals)
    printed = hit.get("printed")
    if isinstance(printed, (list, tuple)) and len(printed) == 2:
        p_lo, p_hi = float(printed[0]), float(printed[1])
        return not (two_hi < p_lo - 1e-6 or two_lo > p_hi + 1e-6)
    pm = re.search(r"([<≤>≥=]?)\s*([0-9.eE+-]+)", str(printed or ""))
    if not pm:
        return False
    op, bound = pm.group(1), float(pm.group(2))
    if op in ("<", "≤"):
        return two_lo <= bound * 1.05
    if op in (">", "≥"):
        return two_hi >= bound * 0.95
    return abs(two_vals[1] - bound) <= max(0.01, 0.1 * bound)


def _statcheck(results, methods="", paragraph_text=""):
    for hit in results:
        if hit["rule"] == "P1":
            if _is_consistent_two_tailed_f(
                hit, paragraph_text + " " + hit.get("context", "")
            ):
                continue
            yield (
                "statcheck_p",
                {
                    k: hit[k]
                    for k in (
                        "match",
                        "test",
                        "df",
                        "printed",
                        "two",
                        "center",
                        "row",
                        "cols",
                    )
                    if k in hit
                },
            )
        elif hit["rule"] == "P2":
            # A rank test or model-based comparison need not agree with a t-test.
            ctx = hit["context"] + " " + methods
            if not re.search(r"\bt[- ]tests?\b", ctx, re.IGNORECASE) or re.search(
                regression.NONPARAM + r"|\bpaired\b|ancova|cluster|repeated measures",
                ctx,
                re.IGNORECASE,
            ):
                continue
            yield (
                "continuous_p",
                {
                    k: hit[k]
                    for k in ("row", "cols", "ns", "groups", "printed", "bounds")
                },
            )


def _pearson(headers, rows, note):
    hits = []

    def check(rule, bad, j, **proof):
        if bad and rule == "S4_p":
            hits.append(("pearson_p", dict(body_row=j, **proof)))

    regression.corr_table(
        list(map(regression.norm, headers)),
        [list(map(regression.norm, row)) for row in rows],
        regression.norm(note + " " + " ".join(headers)),
        check,
    )
    return hits


def _regression(table, headers, rows, methods):
    h = list(map(effects.norm, headers))
    for cols in effects.groups(h):
        if "ratio" not in cols or not re.search(
            r"\b(?:a?or|a?hr|odds ratio|hazard ratio)\b", h[cols["ratio"]]
        ):
            continue
        # Single-cell effect intervals already belong to the v3 Rust scanner.
        if cols.get("ci") == cols["ratio"] and "beta" not in cols:
            continue
        if "beta" in cols and h[cols["beta"]] == "estimate":
            continue
        for i, row in enumerate(rows, (table["head"] or 1) + 1):
            values = effects.parse_values(list(map(effects.norm, row)), cols)
            ctx = effects.norm(" ".join([table["ctx"], *headers, row[0]]))
            if "ratio" not in values or re.search(effects.SCALE, ctx + " " + methods):
                continue
            failures = []

            def check(rule, bad, failures=failures, **proof):
                if bad and rule in ("R1a", "R1c.range"):
                    failures.append((rule, proof))

            effects.regression_check(values, ctx, check)
            for code, proof in failures:
                if code == "R1a":
                    a, b = proof["exp_beta"], proof["ratio"]
                    # Require an additional 5% separation of rounding intervals.
                    if max(a[0], b[0]) <= min(a[1], b[1]) * Fraction(105, 100):
                        continue
                yield (
                    ("regression_exp_beta" if code == "R1a" else "regression_ratio_ci"),
                    dict(
                        row=i,
                        measure=h[cols["ratio"]][:60],
                        **{
                            k: v
                            for k, v in values.items()
                            if k in ("ratio", "beta", "lo", "hi")
                        },
                        **{
                            k + "_bounds": list(map(float, v)) for k, v in proof.items()
                        },
                    ),
                )


def _survival(table, headers, rows, methods):
    context = " ".join([table["ctx"], *headers, *(r[0] for r in rows)])
    if km.BAD.search(context + " " + methods) or re.search(
        r"recurrent|re-entry|multiple events|late entry", context, re.IGNORECASE
    ):
        return
    risk = r"(?:(?:no\.?|number|n|patients|subjects) )?at[- ]risk"
    time = rf"(?:time(?: [\[(]?{km.UNIT}[\])]?)?|{km.UNIT})"
    for grid in ([headers, *rows], list(zip(headers, *rows))):
        labels = [r[0].strip().lower() for r in grid]
        if not re.fullmatch(time, labels[0]) or any(
            re.search(r"\b(?:arm|group|cohort|stratum|treatment|subgroup)\b", label)
            for label in labels[1:]
        ):
            continue
        ticks = grid[0][1:]
        if not ticks or not all(re.fullmatch(r"\d{1,6}(?:\.\d+)?", v) for v in ticks):
            continue
        times = list(map(float, ticks))
        if any(a >= b for a, b in itertools.pairwise(times)):
            continue
        indices = [i for i, label in enumerate(labels) if re.fullmatch(risk, label)]
        if len(indices) != 1:
            continue
        counts = grid[indices[0]][1:]
        if not all(re.fullmatch(r"\d{1,9}", s) for s in counts):
            continue
        ns = list(map(int, counts))
        for _, i, a, b in km.km2(ns, closed=True):
            yield "km_risk_increase", {"times": ticks[i : i + 2], "at_risk": [a, b]}
        for j, label in enumerate(labels):
            if not re.fullmatch(
                r"(?:cumulative |interval |number of )?(?:events|deaths)", label
            ):
                continue
            for i, value in enumerate(grid[j][1:]):
                if not re.fullmatch(r"\d{1,9}", value):
                    continue
                # The tick can denote either end of the interval. Cumulative
                # counts can exceed today's survivors, but never baseline N.
                if label.startswith("interval ") and i:
                    n = max(ns[i - 1], ns[i])
                elif times[0] == 0:
                    n = ns[0]
                else:
                    continue
                if km.event_check([(n, int(value), None)]):
                    yield (
                        "km_events_exceed_risk",
                        {
                            "time": ticks[i],
                            "at_risk": n,
                            "events": int(value),
                            "label": label,
                        },
                    )


NCT = re.compile(r"\bNCT\d{8}\b", re.IGNORECASE)
TRIAL_ID = re.compile(
    r"\b(?:NCT\s*\d{8}|ISRCTN\s*\d{8}|\d{4}-\d{6}-\d{2})\b", re.IGNORECASE
)
REGISTRATION = re.compile(
    r"\b(?:trial registration|study registration|registration (?:number|url|id)|trial identifier|clinical trial information|"
    r"registered (?:at|with|on|under|in|as)|clinicaltrials\.gov|"
    r"unique identifier|isrctn|eudract)\b",
    re.IGNORECASE,
)
SECONDARY = re.compile(
    r"\b(?:post[- ]hoc|secondary analys[ie]s|subgroup analys[ie]s|sub[- ]?study|"
    r"pooled analysis|meta.analysis|systematic review|study protocol|trial protocol|"
    r"rationale and design|ancillary study|economic evaluation|subanalysis)\b",
    re.IGNORECASE,
)


def _background(node):
    return any(
        re.search(
            r"discussion|background|introduction|literature review",
            stats.plain(sec.find("title")),
            re.IGNORECASE,
        )
        for sec in node.iterancestors("sec")
    )


def _own_trial(root):
    if root.get("article-type", "research-article") not in (
        "research-article",
        "article",
    ):
        return
    title = stats.plain(root.find(".//article-title"))
    if SECONDARY.search(title):
        return
    candidates = set()
    for node in root.xpath(
        ".//front//clinical-trial-number|.//abstract[not(.//p or ancestor::ref-list)]|"
        ".//funding-statement|.//p[not(ancestor::back or "
        "ancestor::ref-list or ancestor::table or ancestor::disp-quote)]"
    ):
        if _background(node):
            continue
        text = " ".join(" ".join(node.itertext()).split())
        in_abstract = node.tag == "abstract" or any(
            True for _ in node.iterancestors("abstract")
        )
        if in_abstract and re.search(
            r"\b(?:this (?:is|was)|we (?:performed|conducted)|in this) (?:a )?"
            r"(?:secondary analysis|post.hoc analysis|substudy|subgroup analysis)\b",
            text,
            re.IGNORECASE,
        ):
            return
        for match in TRIAL_ID.finditer(text):
            token = re.sub(r"\s", "", match[0]).upper()
            prefix = re.split(r"[!?;]|\.\s+(?=[A-Z])", text[: match.start()])[-1][-180:]
            if re.search(
                r"\b(?:prior|previous|earlier|another|original|other|cited|previously reported) "
                r"(?:\w+ ){0,2}(?:study|trial)s?\b",
                prefix,
                re.IGNORECASE,
            ) or SECONDARY.search(prefix):
                continue
            if token[0].isdigit() and "eudract" not in prefix.lower():
                continue
            section = node.getparent()
            heading = stats.plain(section.find("title")) if section is not None else ""
            if (
                node.tag == "clinical-trial-number"
                or REGISTRATION.search(prefix)
                or (token.startswith("ISRCTN") and in_abstract)
                or REGISTRATION.search(heading)
                or heading.strip().lower() == "registration"
                or re.fullmatch(
                    r"\s*(?:trial )?registration[:. ]*", prefix, re.IGNORECASE
                )
            ):
                candidates.add(token)
    if len(candidates) == 1:
        return candidates.pop()


def _ctgov(root, timeout):
    nct = _own_trial(root)
    if not nct or not NCT.fullmatch(nct):
        return
    report = "\n".join(
        " ".join(" ".join(p.itertext()).split())
        for p in root.xpath(
            ".//abstract[not(.//p)]|.//p[not(ancestor::back or ancestor::ref-list or ancestor::table or ancestor::disp-quote)]"
        )
        if not _background(p)
    )
    if re.search(
        r"amend(?:ed|ment)|changed (?:the )?primary|non.inferior|co.primary",
        report,
        re.IGNORECASE,
    ):
        return
    try:
        response = requests.get(
            registry.API + "studies/" + nct, timeout=timeout, allow_redirects=False
        )
        if response.status_code != 200:
            return
        study = response.json()
    except (requests.RequestException, ValueError):
        return
    protocol = study["protocolSection"]
    if protocol["identificationModule"]["nctId"] != nct:
        return
    design = protocol.get("designModule", {})
    if design.get("designInfo", {}).get("allocation") != "RANDOMIZED":
        return
    results = study.get("resultsSection", {})
    measures = results.get("outcomeMeasuresModule", {}).get("outcomeMeasures", [])
    primary = switch.primary_results(study)
    if len(primary) == 1:
        for hit in registry.outcomes(report, measures, report):
            quote = hit["quote"]
            if hit["code"] == "CT1-p":
                posted = hit["analysis"]["pValue"]
                a = switch.p_interval(posted)
                b = switch.p_interval("".join(hit["published"]))
                if (
                    a
                    and b
                    and (a[1] <= 0.05 < b[0] or b[1] <= 0.05 < a[0])
                    and switch.concepts(hit["measure"]) == switch.concepts(quote)
                    and registry.windows(
                        hit["measure"] + " " + (hit["timeFrame"] or "")
                    )
                    == registry.windows(quote)
                ):
                    yield (
                        "ctgov_primary_p",
                        {
                            "nct": nct,
                            "measure": hit["measure"][:180],
                            "posted": posted,
                            "published": "".join(hit["published"]),
                            "quote": quote[:400],
                        },
                    )
            elif hit["code"] == "CT1-role" and len(hit["secondary"]) == 1:
                # A mismatch of wording alone is insufficient. Require explicit
                # promotion of a posted secondary outcome in a different domain.
                original = switch.concepts(primary[0]["title"])
                stated = switch.concepts(quote)
                if (
                    original
                    and stated
                    and original.isdisjoint(stated)
                    and stated == switch.concepts(hit["secondary"][0])
                ):
                    yield (
                        "ctgov_primary_switch",
                        {
                            "nct": nct,
                            "primary": primary[0]["title"][:180],
                            "secondary": hit["secondary"][0][:180],
                            "quote": quote[:400],
                        },
                    )
    if protocol.get("statusModule", {}).get("overallStatus") == "COMPLETED":
        for hit in registry.enrollment(
            report, results.get("participantFlowModule", {}), design
        ):
            if hit["code"] == "CT3-total":
                yield (
                    "ctgov_enrollment",
                    {
                        "nct": nct,
                        "published": hit["total"],
                        "started": sum(hit["started"].values()),
                        "quote": hit["quote"][:400],
                    },
                )


def scan_xml(xml_path, *, enable_ctgov=True, ctgov_timeout=8.0) -> list[dict]:
    path = Path(xml_path)
    raw = path.read_bytes()
    try:
        root = stats.parse(raw)
    except etree.XMLSyntaxError:
        return []
    hits = []

    def run(detector, *args, location=None):
        try:
            for rule, evidence in detector(*args):
                if location:
                    evidence["xpath"] = location
                # Avoid propagating a non-finite result into the paper transaction.
                json.dumps(evidence, allow_nan=False)
                hits.append(
                    {
                        "rule": rule,
                        "module": "xml_v4",
                        "asset": path.name,
                        "score": 0.95,
                        "evidence": evidence,
                    }
                )
        except Exception as exc:  # noqa: BLE001 -- isolate each detector and table
            LOG.warning(
                "Skipping %s at %s (%s)",
                detector.__name__,
                location,
                type(exc).__name__,
            )

    # Never expand a merged body statistic into unrelated comparisons. Exclude
    # spans before grid expansion, including pathological dimensions.
    for cell in root.xpath("//*[@rowspan or @colspan]"):
        if cell.get("rowspan", "1") != "1" or cell.get("colspan", "1") != "1":
            table = next(cell.iterancestors("{*}table"), None)
            if table is not None:
                table.clear()
    record = stats.extract(root)
    methods = grim.norm(
        " ".join(
            stats.plain(sec)
            for sec in root.iter("sec")
            if sec.get("sec-type") == "methods"
            or re.search(
                "methods|statistical analysis",
                stats.plain(sec.find("title")),
                re.IGNORECASE,
            )
        )
    )
    for xpath, text, context in record["paras"]:
        run(_statcheck, stats.statcheck(text, context), methods, text, location=xpath)
    for table in record["tables"]:
        grid = table["rows"]
        head = table["head"] or 1
        if len(grid) <= head or table["merged"] or not grid[0]:
            continue
        headers = [" ".join(dict.fromkeys(c)).strip() for c in zip(*grid[:head])]
        rows = grid[head:]
        loc = table["xpath"]
        run(_grim, table, headers, rows, methods, location=loc)
        run(_statcheck, stats.screen_table(table, Counter()), methods, location=loc)
        run(_pearson, headers, rows, table["ctx"], location=loc)
        run(_regression, table, headers, rows, methods, location=loc)
        run(_survival, table, headers, rows, methods, location=loc)
    if enable_ctgov and b"NCT" in raw.upper():
        run(_ctgov, root, ctgov_timeout)
    return hits
