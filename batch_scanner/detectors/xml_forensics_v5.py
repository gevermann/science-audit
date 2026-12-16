"""High-precision v5 JATS XML forensic detectors.

Motivated directly by Waves 27-35 flagship findings and adversarial reviews:
- table_formula_sign_flip: regression table beta vs prose risk-score equation sign reversal (#3659)
- regression_reciprocal_hr: HR/OR matches exp(-beta) while sibling rows match exp(+beta) (#3659)
- malformed_ci_token: dropped decimal leading-zero CI token (e.g. '085') or reversed split CI bounds (#3642)
- cross_model_digit_drop: out-of-CI estimate matching sibling model's identical CI after leading-digit drop (#3654)
- repeated_stat_collision: identical (test, df, stat) repeated in same paragraph with incompatible p-values (#3656)
- statcheck_caption_cluster: >=3 systemic F/t vs p-value mismatches in one paper (with variance-test FP guard) (#3653)
"""

import json
import logging
import math
import re
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from lxml import etree
from scipy import stats as scipy_stats
from tools.scanners import regression_categorical_table_closure_scanner as effects
from tools.scanners import statcheck_continuous_pooled_closure_scanner as stats_mod

LOG = logging.getLogger(__name__)

VARIANCE_TEST_RX = re.compile(
    r"\b(?:variance[- ]?test|f[- ]?test(?:s)?\s+(?:for|of)\s+(?:equal|homogen)|"
    r"equality\s+of\s+variance|homogeneity\s+of\s+variance|levene|bartlett|"
    r"two[- ]?(?:tailed|sided)\s+f[- ]?test|f[- ]?test\s+to\s+compare\s+variance)\b",
    re.IGNORECASE,
)
CORRECTION_RX = re.compile(
    r"\b(?:bonferroni|holm|fdr\b|benjamini|tukey|sidak|šidák|dunn\b|dunnett|"
    r"adjusted\s+p|corrected\s+p|p[- ]?values?\s+(?:were\s+)?(?:adjusted|corrected)|"
    r"greenhouse|huynh|permutation|bootstrap|mixed[- ]?effect|lmm\b|glmm\b|"
    r"post[- ]?hoc|multiple[- ]?comparison|welch|mann[- ]?whitney|kruskal)\b",
    re.IGNORECASE,
)
ADJUSTED_PAIR_RX = re.compile(
    r"\b(?:adjusted|corrected|unadjusted|raw\s+p|bonferroni|holm|fdr|one[- ]?tailed|two[- ]?tailed)\b",
    re.IGNORECASE,
)
FORMULA_HEAD_RX = re.compile(
    r"(?:risk\s*score|prognostic\s*(?:index|score)|score|signature|index|equation|formula)\s*=",
    re.IGNORECASE,
)
FORMULA_TERM_RX = re.compile(
    r"([+-])?\s*\(?\s*([+-]?\s*\d+\.\d{2,10})\s*\)?\s*[×*x·]\s*"
    r"(?:(?:expression|exp|level|value)\s*(?:of\s*)?\(?\s*)?"
    r"([A-Za-z][A-Za-z0-9_.-]{1,24})",
    re.IGNORECASE,
)
FORMULA_TERM_ALT_RX = re.compile(
    r"([+-])?\s*\(?\s*([+-]?\s*\d+\.\d{2,10})\s*[×*·]\s*([A-Za-z][A-Za-z0-9_.-]{1,24})\s*\)?",
    re.IGNORECASE,
)
LEADING_ZERO_TOKEN_RX = re.compile(r"^0\d{2,3}$")
DECIMAL_FLOAT_RX = re.compile(r"^\d+\.\d+$")

STAT_TEST_RX = re.compile(
    r"\b([Ft])\s*\(\s*(\d+(?:\.\d+)?)(?:\s*,\s*(\d+(?:\.\d+)?))?\s*\)\s*=\s*"
    r"([−–\-+]?\d+(?:\.\d+)?)\s*[,;:]\s*p\s*([=<>≤≥])\s*"
    r"((?:0?\.\d+)(?:[eE][−–\-+]?\d+)?|\d+(?:\.\d+)?\s*[×x]\s*10\s*[−–\-]?\d+)",
    re.IGNORECASE,
)


def _norm_id(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _parse_float(tok: str) -> float | None:
    s = tok.strip().replace("−", "-").replace("–", "-").replace(" ", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)[×x]10([-+]?\d+)", s, re.IGNORECASE)
    if m:
        try:
            return float(m.group(1)) * (10.0 ** int(m.group(2)))
        except ValueError:
            return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _p_interval(op: str, tok: str) -> tuple[float, float] | None:
    v = _parse_float(tok)
    if v is None or v < 0 or v > 1:
        return None
    if op in ("<", "≤"):
        return (0.0, v)
    if op in (">", "≥"):
        return (v, 1.0)
    s = tok.strip()
    if "." in s and "e" not in s.lower() and "×" not in s and "x" not in s.lower():
        dec = len(s.partition(".")[2])
        half = 0.5 * (10.0**-dec)
        return (max(0.0, v - half), min(1.0, v + half))
    return (max(0.0, v * 0.95), min(1.0, v * 1.05))


def _exact_p(test: str, df1: float, df2: float | None, stat: float, *, two_tailed_f: bool = False) -> float | None:
    if test.upper() == "F":
        if df2 is None or df1 <= 0 or df2 <= 0 or stat < 0:
            return None
        sf = float(scipy_stats.f.sf(stat, df1, df2))
        if two_tailed_f:
            cdf = float(scipy_stats.f.cdf(stat, df1, df2))
            return min(1.0, 2.0 * min(sf, cdf))
        return sf
    if test.lower() == "t":
        if df1 <= 0:
            return None
        return float(2.0 * scipy_stats.t.sf(abs(stat), df1))
    return None


def _extract_table_betas(tables):
    """Extract (xpath, [(norm_name, raw_name, beta_str, beta_float, row_idx)]) per table."""
    out = []
    for table in tables:
        grid = table["rows"]
        head = table["head"] or 1
        if len(grid) <= head or table["merged"] or not grid[0]:
            continue
        headers = [" ".join(dict.fromkeys(c)).strip() for c in zip(*grid[:head])]
        rows = grid[head:]
        h = list(map(effects.norm, headers))
        if re.search(effects.SCALE, effects.norm(" ".join([table["ctx"], *headers]))):
            continue
        for cols in effects.groups(h):
            if "beta" not in cols or h[cols["beta"]] == "estimate":
                continue
            entries = []
            for i, row in enumerate(rows, head + 1):
                values = effects.parse_values(list(map(effects.norm, row)), cols)
                b_str = values.get("beta")
                if not b_str:
                    continue
                b_val = _parse_float(b_str)
                if b_val is None or abs(b_val) < 0.01:
                    continue
                raw_name = row[0].strip()
                nid = _norm_id(raw_name)
                if len(nid) >= 3:
                    entries.append((nid, raw_name[:60], b_str, b_val, i))
            if len(entries) >= 2:
                out.append((table["xpath"], entries))
    return out


def _extract_formula_terms(text: str):
    """Extract signed (norm_name, raw_name, coef_str, coef_float) from explicit score equations."""
    m = FORMULA_HEAD_RX.search(text)
    if not m:
        return []
    eq = text[m.end() : m.end() + 800]
    # Stop at the end of the sentence (period followed by space + uppercase word)
    end = re.search(r"\.\s+[A-Z]", eq)
    if end:
        eq = eq[: end.start()]
    eq = eq.replace("−", "-").replace("–", "-")
    found = {}
    for rx in (FORMULA_TERM_RX, FORMULA_TERM_ALT_RX):
        for tm in rx.finditer(eq):
            lead = (tm.group(1) or "").strip()
            num_raw = re.sub(r"\s+", "", tm.group(2))
            name = tm.group(3).strip(".,;)")
            if name.lower() in {"exp", "expression", "level", "value", "score", "risk"}:
                continue
            val = _parse_float(num_raw)
            if val is None or abs(val) < 0.01:
                continue
            if lead == "-" and not num_raw.startswith("-"):
                val = -val
                num_raw = "-" + num_raw.lstrip("+")
            nid = _norm_id(name)
            if len(nid) >= 3 and nid not in found:
                found[nid] = (nid, name[:60], num_raw, val)
    return list(found.values())


def _collect_all_paragraphs(root):
    """Collect all body/abstract/caption/formula text blocks (not only p-value paragraphs)."""
    tree = root.getroottree()
    out = []
    for node in root.xpath(
        ".//p[not(ancestor::back or ancestor::ref-list or ancestor::table)]"
        "|.//disp-formula[not(ancestor::back or ancestor::ref-list)]"
    ):
        text = " ".join(" ".join(node.itertext()).split())
        if text:
            out.append((tree.getpath(node), text, ""))
    return out


def _table_formula_sign_flips(tables, paras):
    table_betas = _extract_table_betas(tables)
    if not table_betas:
        return
    for xpath, text, _ in paras:
        terms = _extract_formula_terms(text)
        if len(terms) < 2:
            continue
        term_map = {t[0]: t for t in terms}
        for txp, entries in table_betas:
            matched_same_mag = []
            flipped = []
            for nid, raw_name, b_str, b_val, row_idx in entries:
                if nid not in term_map:
                    continue
                _, eq_name, eq_str, eq_val = term_map[nid]
                # Compare magnitudes using the coarser decimal precision of the two
                dec_b = len(b_str.partition(".")[2]) if "." in b_str else 0
                dec_e = len(eq_str.partition(".")[2]) if "." in eq_str else 0
                coarser = min(dec_b, dec_e)
                tol = max(1e-6, 0.55 * (10.0**-coarser))
                if abs(abs(b_val) - abs(eq_val)) <= tol:
                    matched_same_mag.append(raw_name)
                    if b_val * eq_val < 0:
                        flipped.append(
                            {
                                "predictor": raw_name,
                                "table_row": row_idx,
                                "table_beta": b_str,
                                "formula_coef": eq_str,
                            }
                        )
            if len(matched_same_mag) >= 2 and flipped:
                yield (
                    "table_formula_sign_flip",
                    {
                        "table_xpath": txp,
                        "formula_xpath": xpath,
                        "matched_predictors": len(matched_same_mag),
                        "flips": flipped,
                    },
                )


def _regression_v5_checks(table, headers, rows, methods):
    h = list(map(effects.norm, headers))
    ctx_base = effects.norm(" ".join([table["ctx"], *headers]))
    groups = list(effects.groups(h))

    # 1. Reciprocal HR/OR check: HR matches exp(-beta) while >=2 sibling rows match exp(+beta)
    for cols in groups:
        if (
            "beta" not in cols
            or "ratio" not in cols
            or h[cols["beta"]] == "estimate"
            or not re.search(r"\b(?:a?or|a?hr|odds ratio|hazard ratio)\b", h[cols["ratio"]])
            or re.search(effects.SCALE, ctx_base + " " + methods)
        ):
            continue
        consistent = 0
        reciprocals = []
        for i, row in enumerate(rows, (table["head"] or 1) + 1):
            values = effects.parse_values(list(map(effects.norm, row)), cols)
            b_str, r_str = values.get("beta"), values.get("ratio")
            if not b_str or not r_str:
                continue
            b_val = _parse_float(b_str)
            if b_val is None or abs(b_val) < 0.05 or abs(b_val) >= 50:
                continue
            b_bounds = effects.bounds(b_str)
            r_bounds = effects.bounds(r_str)
            pos_exp = effects.exponential(b_bounds)
            neg_exp = effects.exponential((-b_bounds[1], -b_bounds[0]))
            if not effects.disjoint(pos_exp, r_bounds):
                consistent += 1
            elif (
                not effects.disjoint(neg_exp, r_bounds)
                and max(pos_exp[0], r_bounds[0]) > min(pos_exp[1], r_bounds[1]) * Fraction(105, 100)
            ):
                reciprocals.append(
                    {
                        "row": i,
                        "term": row[0].strip()[:60],
                        "beta": b_str,
                        "ratio": r_str,
                        "expected_exp_beta": round(math.exp(b_val), 6),
                        "exp_neg_beta": round(math.exp(-b_val), 6),
                    }
                )
        if consistent >= 2 and reciprocals:
            for item in reciprocals:
                yield "regression_reciprocal_hr", dict(item, sibling_consistent_rows=consistent)

    # 2. Malformed CI tokens (dropped decimal like '085' or reversed split-column CI bounds)
    has_ratio_col = any(
        re.search(r"\b(?:a?or|a?hr|a?rr|odds ratio|hazard ratio|relative risk)\b", col_h)
        for col_h in h
    )
    if has_ratio_col:
        # Check individual CI / Lower / Upper columns for leading-zero dropped decimals
        ci_cols = [
            j
            for j, col_h in enumerate(h)
            if re.search(r"\b(?:ci|confidence|lower|upper|lci|uci|95%)\b", col_h)
        ]
        for j in ci_cols:
            col_tokens = [row[j].strip() for row in rows if j < len(row)]
            decimal_rows = sum(
                1 for tok in col_tokens if re.search(r"\b0\.\d{2,4}\b", tok)
            )
            if decimal_rows < 2:
                continue
            for i, tok in enumerate(col_tokens, (table["head"] or 1) + 1):
                for raw_part in re.split(r"[\s,;\-\u2013\u2014()\[\]]+", tok):
                    if LEADING_ZERO_TOKEN_RX.fullmatch(raw_part) and int(raw_part) > 0:
                        yield (
                            "malformed_ci_token",
                            {
                                "reason": "dropped_decimal",
                                "row": i,
                                "column": j + 1,
                                "header": headers[j][:60],
                                "raw_token": raw_part,
                                "cell": tok[:80],
                            },
                        )
        # Check split Lower / Upper CI columns for reversed bounds (lo > hi)
        for cols in groups:
            if "lo" in cols and "hi" in cols and cols["lo"] != cols["hi"]:
                lo_j, hi_j = cols["lo"], cols["hi"]
                for i, row in enumerate(rows, (table["head"] or 1) + 1):
                    lo_tok = row[lo_j].strip() if lo_j < len(row) else ""
                    hi_tok = row[hi_j].strip() if hi_j < len(row) else ""
                    lo_v, hi_v = _parse_float(lo_tok), _parse_float(hi_tok)
                    if (
                        lo_v is not None
                        and hi_v is not None
                        and lo_v > hi_v
                        and not LEADING_ZERO_TOKEN_RX.fullmatch(lo_tok)
                        and not LEADING_ZERO_TOKEN_RX.fullmatch(hi_tok)
                    ):
                        yield (
                            "malformed_ci_token",
                            {
                                "reason": "reversed_ci_bounds",
                                "row": i,
                                "lower_header": headers[lo_j][:60],
                                "upper_header": headers[hi_j][:60],
                                "lower": lo_tok,
                                "upper": hi_tok,
                            },
                        )

    # 3. Cross-model digit-drop check (same predictor row, identical CI across two models)
    ci_pair_rx = re.compile(
        r"([+-]?\d+(?:\.\d+)?)\s*(?:to|,|[-–—])\s*([+-]?\d+(?:\.\d+)?)",
        re.IGNORECASE,
    )
    ratio_ci_inline_rx = re.compile(
        r"^\s*([+-]?\d+(?:\.\d+)?)\s*[\[(]\s*([+-]?\d+(?:\.\d+)?)\s*(?:to|,|[-–—])\s*([+-]?\d+(?:\.\d+)?)\s*[\])]\s*$",
        re.IGNORECASE,
    )
    model_cols = []
    for g_idx, cols in enumerate(groups):
        if "ratio" in cols:
            model_cols.append(("group", g_idx, cols))
    if len(model_cols) < 2:
        # Fallback for prefixed multi-model headers like ["Model C OR", "Model C 95% CI", ...]
        model_cols = []
        ratio_hdr = re.compile(r"\b(?:a?or|a?hr|a?rr|odds ratio|hazard ratio|risk ratio|relative risk)\b", re.IGNORECASE)
        ci_hdr = re.compile(r"\b(?:ci|confidence|95%)\b", re.IGNORECASE)
        for j, col_h in enumerate(h):
            if not ratio_hdr.search(col_h):
                continue
            if j + 1 < len(h) and ci_hdr.search(h[j + 1]) and not ratio_hdr.search(h[j + 1]):
                model_cols.append(("pair", j, j + 1))
            elif ci_hdr.search(col_h):
                model_cols.append(("inline", j, j))

    if len(model_cols) >= 2:
        for i, row in enumerate(rows, (table["head"] or 1) + 1):
            norm_row = list(map(effects.norm, row))
            parsed = []
            for idx_m, spec in enumerate(model_cols):
                if spec[0] == "group":
                    vals = effects.parse_values(norm_row, spec[2])
                    if not all(k in vals for k in ("ratio", "lo", "hi")):
                        continue
                    r_s, lo_s, hi_s = vals["ratio"], vals["lo"], vals["hi"]
                elif spec[0] == "pair":
                    rj, cj = spec[1], spec[2]
                    if rj >= len(row) or cj >= len(row):
                        continue
                    r_s = row[rj].strip()
                    cm = ci_pair_rx.search(row[cj].strip())
                    if not cm:
                        continue
                    lo_s, hi_s = cm.group(1), cm.group(2)
                else:
                    rj = spec[1]
                    if rj >= len(row):
                        continue
                    im = ratio_ci_inline_rx.match(row[rj].strip())
                    if not im:
                        continue
                    r_s, lo_s, hi_s = im.group(1), im.group(2), im.group(3)
                r_v = _parse_float(r_s)
                lo_v = _parse_float(lo_s)
                hi_v = _parse_float(hi_s)
                if r_v is None or lo_v is None or hi_v is None or lo_v >= hi_v:
                    continue
                parsed.append((idx_m, r_s, lo_s, hi_s, r_v, lo_v, hi_v))
            if len(parsed) < 2:
                continue
            for g_a, r_a, lo_a, hi_a, rv_a, lov_a, hiv_a in parsed:
                if lov_a <= rv_a <= hiv_a:
                    continue
                for g_b, r_b, lo_b, hi_b, rv_b, lov_b, hiv_b in parsed:
                    if g_a == g_b or lo_a != lo_b or hi_a != hi_b:
                        continue
                    if not (lov_b <= rv_b <= hiv_b):
                        continue
                    # Check if replacing leading digit or dropping decimal turns r_b into r_a
                    r_a_clean = r_a.strip()
                    r_b_clean = r_b.strip()
                    digit_drop = (
                        ("." in r_a_clean and "." in r_b_clean and r_a_clean.startswith("0.") and r_b_clean.endswith(r_a_clean[1:]))
                        or r_a_clean.replace(".", "") == r_b_clean.replace(".", "")
                    )
                    if digit_drop:
                        yield (
                            "cross_model_digit_drop",
                            {
                                "row": i,
                                "term": row[0].strip()[:60],
                                "bad_ratio": r_a_clean,
                                "sibling_ratio": r_b_clean,
                                "shared_ci": [lo_a, hi_a],
                            },
                        )
                        break


def _statcheck_v5_paragraphs(paras, methods: str):
    """Detect repeated-statistic collisions and systemic caption/paragraph F/t-vs-p clusters."""
    cluster_items = []
    seen_cluster = set()

    for xpath, text, context in paras:
        full_ctx = f"{context} {text}"
        matches = list(STAT_TEST_RX.finditer(text))
        if not matches:
            continue

        # 1. Repeated-statistic collision within same paragraph/caption
        by_stat = defaultdict(list)
        for m in matches:
            test = m.group(1).upper()
            df1_s, df2_s = m.group(2), m.group(3)
            stat_s = m.group(4).replace("−", "-").replace("–", "-")
            p_op, p_s = m.group(5), m.group(6)
            stat_v = _parse_float(stat_s)
            df1_v = _parse_float(df1_s)
            df2_v = _parse_float(df2_s) if df2_s else None
            p_iv = _p_interval(p_op, p_s)
            if stat_v is None or df1_v is None or p_iv is None:
                continue
            if abs(stat_v) >= 0.05:
                key = (test, df1_s, df2_s or "", stat_s)
                by_stat[key].append((m.start(), m.end(), p_op, p_s, p_iv, m.group(0)))

            # 2. Collect systemic F/t vs p mismatches (with variance-test & correction guards)
            local = text[max(0, m.start() - 180) : min(len(text), m.end() + 180)]
            if CORRECTION_RX.search(local) or CORRECTION_RX.search(context):
                continue
            is_var_test = test == "F" and bool(VARIANCE_TEST_RX.search(local))
            calc_p = _exact_p(test, df1_v, df2_v, stat_v, two_tailed_f=is_var_test)
            if calc_p is None:
                continue
            p_lo, p_hi = p_iv
            if p_lo <= calc_p <= p_hi:
                continue
            # Also allow rounding of stat by 0.5 ULP
            dec = len(stat_s.partition(".")[2]) if "." in stat_s else 0
            delta = 0.5 * (10.0**-dec)
            p_alt1 = _exact_p(test, df1_v, df2_v, max(0.0, stat_v - delta) if test == "F" else stat_v - delta, two_tailed_f=is_var_test)
            p_alt2 = _exact_p(test, df1_v, df2_v, stat_v + delta, two_tailed_f=is_var_test)
            if p_alt1 is None or p_alt2 is None:
                continue
            c_lo, c_hi = min(calc_p, p_alt1, p_alt2), max(calc_p, p_alt1, p_alt2)
            if not (c_hi < p_lo or c_lo > p_hi):
                continue
            # Flag severe order-of-magnitude inflation (printed >= 100x exact, e.g. #3653)
            # OR clear significance reversal (<=0.01 vs >=0.10).
            severe_inflation = p_lo > 0 and c_hi > 0 and (p_lo / c_hi >= 100.0) and (p_lo - c_hi >= 0.002)
            clear_reversal = (c_hi <= 0.01 and p_lo >= 0.10) or (c_lo >= 0.10 and p_hi <= 0.01)
            if severe_inflation or clear_reversal:
                sig_key = (test, df1_s, df2_s or "", stat_s, p_op, p_s)
                if sig_key not in seen_cluster:
                    seen_cluster.add(sig_key)
                    cluster_items.append(
                        {
                            "xpath": xpath,
                            "match": m.group(0)[:80],
                            "exact_p": float(f"{calc_p:.3e}"),
                            "printed_p": f"{p_op} {p_s}",
                        }
                    )

        for key, occs in by_stat.items():
            if len(occs) < 2:
                continue
            # Compare pairwise occurrences in the same paragraph
            emitted = False
            for a_idx in range(len(occs)):
                for b_idx in range(a_idx + 1, len(occs)):
                    s1, e1, op1, ps1, iv1, raw1 = occs[a_idx]
                    s2, e2, op2, ps2, iv2, raw2 = occs[b_idx]
                    # Must be disjoint and separated by >= 0.02
                    if iv1[1] + 0.02 < iv2[0] or iv2[1] + 0.02 < iv1[0]:
                        between = text[min(e1, e2) : max(s1, s2)]
                        if ADJUSTED_PAIR_RX.search(between):
                            continue
                        yield (
                            "repeated_stat_collision",
                            {
                                "xpath": xpath,
                                "test": key[0],
                                "df": [key[1], key[2]] if key[2] else [key[1]],
                                "stat": key[3],
                                "first": raw1[:80],
                                "second": raw2[:80],
                            },
                        )
                        emitted = True
                        break
                if emitted:
                    break

    if len(cluster_items) >= 3 and not CORRECTION_RX.search(methods):
        yield (
            "statcheck_caption_cluster",
            {
                "count": len(cluster_items),
                "examples": cluster_items[:8],
            },
        )


def scan_xml(xml_path) -> list[dict]:
    path = Path(xml_path)
    raw = path.read_bytes()
    try:
        root = stats_mod.parse(raw)
    except etree.XMLSyntaxError:
        return []
    hits = []

    def run(detector, *args, location=None):
        try:
            for rule, evidence in detector(*args):
                if location and "xpath" not in evidence:
                    evidence["xpath"] = location
                json.dumps(evidence, allow_nan=False)
                hits.append(
                    {
                        "rule": rule,
                        "module": "xml_v5",
                        "asset": path.name,
                        "score": 0.96,
                        "evidence": evidence,
                    }
                )
        except Exception as exc:  # noqa: BLE001 -- isolate each detector and table
            LOG.warning(
                "Skipping v5 %s at %s (%s)",
                detector.__name__,
                location,
                type(exc).__name__,
            )

    for cell in root.xpath("//*[@rowspan or @colspan]"):
        if cell.get("rowspan", "1") != "1" or cell.get("colspan", "1") != "1":
            table = next(cell.iterancestors("{*}table"), None)
            if table is not None:
                table.clear()

    record = stats_mod.extract(root)
    methods = effects.norm(
        " ".join(
            stats_mod.plain(sec)
            for sec in root.iter("sec")
            if sec.get("sec-type") == "methods"
            or re.search(
                "methods|statistical analysis",
                stats_mod.plain(sec.find("title")),
                re.IGNORECASE,
            )
        )
    )

    all_paras = _collect_all_paragraphs(root)
    run(_table_formula_sign_flips, record["tables"], all_paras)
    run(_statcheck_v5_paragraphs, record["paras"], methods)
    for table in record["tables"]:
        grid = table["rows"]
        head = table["head"] or 1
        if len(grid) <= head or table["merged"] or not grid[0]:
            continue
        headers = [" ".join(dict.fromkeys(c)).strip() for c in zip(*grid[:head])]
        rows = grid[head:]
        run(_regression_v5_checks, table, headers, rows, methods, location=table["xpath"])

    return hits
