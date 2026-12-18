#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["psycopg[binary]>=3.2", "numpy>=1.26", "openpyxl>=3.1"]
# ///
"""0-token deterministic FP pre-filter and survivor ranker for scanner_hits.

Read-only by default (--dry-run). Pass --apply to mark matched FP hits as
status='dismissed' while preserving all existing evidence_json keys.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

TARGET_SCANNERS = (
    "batch_v3/additive_offset",
    "batch_v5/affine_replicate_formula",
    "batch_v9/shared_formula_offset",
    "batch_v10/any_position_midpoint_and_sd_mean",
    "batch_v10/fractional_tail_null_scored",
    "batch_v9/cross_sheet_fractional_tail",
    "batch_v6/partial_column_affine",
)

OFFSET_SCANNERS = {
    "batch_v3/additive_offset",
    "batch_v5/affine_replicate_formula",
    "batch_v9/shared_formula_offset",
}
TAIL_SCANNERS = {
    "batch_v10/fractional_tail_null_scored",
    "batch_v9/cross_sheet_fractional_tail",
}

# ---------------------------------------------------------------------------
# Compiled regexes for zero-loss metadata-based FP rules
# ---------------------------------------------------------------------------

# 1. Offset / affine formula X-axis headers
RX_XAXIS = re.compile(
    r"(?:^|[^a-z0-9])(?:"
    r"potential|e\s*\(\s*v\s*\)|e_?we|e_?cell|e\s+vs\.?\s*(?:rhe|she|sce|ag/?agcl)|v\s+vs\.?\s*(?:rhe|she|sce|ag/?agcl)|v\s+versus\s*(?:rhe|she|sce|ag/?agcl)|voltage|v\s*\(\s*v\s*\)|"
    r"raman\s*shift|wavenumber|wavelength|lambda|2\s*-?\s*theta|2θ|"
    r"magnetic\s*field|h\s*\(\s*(?:oe|t|koe|mt)\s*\)|b\s*\(\s*(?:t|mt|g)\s*\)|"
    r"r\s*\(\s*[åa]\s*\)|"
    r"time\d*|rt|ret(?:ention)?[\s_]*time|timestamp|elapsed|seconds?|msec|ms|minutes?|hours?|days?|"
    r"xmin|xmax|ymin|ymax|x[\s_-]?min|x[\s_-]?max|x[\s_-]?axis|y[\s_-]?axis|"
    r"m\s*/\s*z|mz|mass[\s_-]*to[\s_-]*charge|precursor[\s_-]*m/?z|"
    r"frequency|freq|hz|khz|mhz|energy(?:\s*[/\(]\s*e?v\s*\)?)?|binding\s*energy|"
    r"scan\s*rate|step|frame|slice|bin(?:s|\s*center|\s*edge)?|"
    r"depth\s*\(|distance\s*\(|coord(?:inate)?s?|latitude|longitude"
    r")(?=$|[^a-z0-9])",
    re.IGNORECASE,
)

RX_POS_BOUND = re.compile(
    r"(?:^|[^a-z0-9])(?:pos(?:ition)?|start|end|stop|bp|locus|coord(?:inate)?|site|residue|aa[\s_-]?pos|index|rank|order|txstart|txend|cdsstart|cdsend|df|dof)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_INTERVAL_PAIR = (
    re.compile(r"(?:^|[^a-z0-9])(?:start|xmin|x_?min|lower\s*bound|lwr\.?ci|low\s*ci|min(?:i)?\w*)(?:$|[^a-z0-9])", re.I),
    re.compile(r"(?:^|[^a-z0-9])(?:end|xmax|x_?max|upper\s*bound|upr\.?ci|upp\s*ci|max(?:i)?\w*)(?:$|[^a-z0-9])", re.I),
)

# Standard lab / statistical normalizations for offset rules
RX_DDCT = re.compile(
    r"(?:^|[^a-z0-9])(?:ddct|d+c[tq]|delta[\s_-]*delta[\s_-]*c[tq]|[Δ△]{2}\s*c[tqт]|2\^-?ddct)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_DCT = re.compile(
    r"(?:^|[^a-z0-9])(?:dct|delta[\s_-]*c[tq]|[Δ△]\s*c[tqт])(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_CT_RAW = re.compile(r"(?:^|[^a-z0-9])(?:c[tq]|cт)(?=$|[^a-z0-9])", re.IGNORECASE)
RX_BLANK = re.compile(
    r"(?:^|[^a-z0-9])(?:blank|blk|bkg|bg|nobg|un-?back|background|baseline|bg[\s_-]*corr\w*|blank[\s_-]*corr\w*|corr(?:ected)?[\s_-]*(?:abs\w*|od|fluor\w*|lum\w*|int\w*|val\w*|read\w*)|net[\s_-]*(?:abs\w*|od|fluor\w*|int\w*|signal|count\w*)|subtracted|signal[\s_-]*-[\s_-]*control)(?=$|[^a-z0-9])|-background",
    re.IGNORECASE,
)
RX_ZSCORE = re.compile(
    r"(?:^|[^a-z0-9])(?:z[\s_-]?score|zscore|z[\s_-]?norm|z[\s_-]?trans|z[\s_-]?val|standardi[sz]ed|mean[\s_-]*cent(?:er|re)d|cent(?:er|re)d|grand[\s_-]*mean[\s_-]*cent\w*)(?=$|[^a-z0-9])|(?:^|[^a-z0-9])z_[a-z0-9]",
    re.IGNORECASE,
)
RX_ANGLE = re.compile(
    r"(?:^|[^a-z0-9])(?:angle|deg(?:ree)?s?|azimuth|bearing|heading|phase|orientation|dihedral|torsion|phi|psi|theta|omega|yaw|pitch|roll)(?=$|[^a-z0-9])|°",
    re.IGNORECASE,
)
RX_YEAR_LAG = re.compile(
    r"(?:^|[^a-z0-9])(?:year|yr|lag|t[\s_-]*1|prev(?:ious)?[\s_-]*year|prior[\s_-]*year|period)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_MASCOT_MZ = re.compile(
    r"(?:^|[^a-z0-9])(?:m\s*/\s*z|mz|mh\+|mascot|pepmass|precursor|monoisotopic|calc[\s_-]*mass|obs[\s_-]*mass|exp[\s_-]*mass|mr\(?calc\)?|mr\(?expt\)?|neutral[\s_-]*mass)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_TEMP = re.compile(
    r"(?:^|[^a-z0-9])(?:temp(?:erature)?|celsius|fahrenheit|kelvin|deg[\s_-]?[cfk])(?=$|[^a-z0-9])|°\s*[cfk]",
    re.IGNORECASE,
)
RX_TARE = re.compile(
    r"(?:^|[^a-z0-9])(?:tare|net[\s_-]*w(?:ei)?g(?:ht|t)|gross[\s_-]*w(?:ei)?g(?:ht|t)|dry[\s_-]*w(?:ei)?g(?:ht|t)|wet[\s_-]*w(?:ei)?g(?:ht|t)|container[\s_-]*w(?:ei)?g(?:ht|t)|pan[\s_-]*w(?:ei)?g(?:ht|t)|boat[\s_-]*w(?:ei)?g(?:ht|t))(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_LJP = re.compile(
    r"(?:^|[^a-z0-9])(?:ljp|liquid[\s_-]*junction|junction[\s_-]*pot\w*|rhe|she|sce|ag/?agcl|nhe|fc/?fc\+|ir[\s_-]*corr\w*|v[\s_-]*corr\w*)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_AGE = re.compile(r"(?:^|[^a-z0-9])(?:age|ages|years?)(?=$|[^a-z0-9])", re.IGNORECASE)
RX_SHIFTED_PLOT = re.compile(
    r"(?:^|[^a-z0-9])(?:shift(?:ed)?[\s_-]*(?:int(?:ensity)?|spec\w*|curv\w*|y|data|val\w*)|waterfall|stacked|vertical[\s_-]*offset|y[\s_-]*offset|offset[\s_-]*(?:int(?:ensity)?|spec\w*|curv\w*))(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_LOG_UNIT = re.compile(r"(?:^|[^a-z0-9])(?:log10|log)\b", re.IGNORECASE)
RX_COMPLEMENT_PAIR = (
    (re.compile(r"(?:^|[^a-z0-9])mob(?:ile)?[\s_-]*fr", re.I), re.compile(r"(?:^|[^a-z0-9])immob(?:ile)?[\s_-]*fr", re.I)),
    (re.compile(r"(?:^|[^a-z0-9])forward(?:$|[^a-z0-9])", re.I), re.compile(r"(?:^|[^a-z0-9])reverse(?:$|[^a-z0-9])", re.I)),
    (re.compile(r"(?:^|[^a-z0-9])(?:female|f)(?:$|[^a-z0-9])", re.I), re.compile(r"(?:^|[^a-z0-9])(?:male|m)(?:$|[^a-z0-9])", re.I)),
    (re.compile(r"(?:^|[^a-z0-9])(?:alive|live|viable|survival)(?:$|[^a-z0-9])", re.I), re.compile(r"(?:^|[^a-z0-9])(?:dead|death|mortality)(?:$|[^a-z0-9])", re.I)),
    (re.compile(r"(?:^|[^a-z0-9])(?:pos(?:itive)?|yes|true|pass|present|open|bound|methylated|wild)(?:$|[^a-z0-9])", re.I),
     re.compile(r"(?:^|[^a-z0-9])(?:neg(?:ative)?|no|false|fail|absent|closed|unbound|unmethylated|mut)(?:$|[^a-z0-9])", re.I)),
)
RX_CORR_P_R = (
    re.compile(r"(?:^|[^a-z0-9])(?:r|rho|corr(?:elation)?|pearson|spearman)(?:$|[^a-z0-9])", re.I),
    re.compile(r"(?:^|[^a-z0-9])(?:p|p[\s_-]*val(?:ue)?|pval|sig)(?:$|[^a-z0-9])", re.I),
)
RX_BETA_EXP = (
    re.compile(r"(?:^|[^a-z0-9])(?:beta|b|coef(?:ficient)?|log[\s_-]*(?:or|hr|rr|irr)|ln[\s_-]*(?:or|hr|rr)|estimate)(?:$|[^a-z0-9])", re.I),
    re.compile(r"(?:^|[^a-z0-9])(?:or|hr|rr|irr|odds[\s_-]*ratio|hazard[\s_-]*ratio|exp[\s_-]*b(?:eta)?|exp\(?beta\)?)(?:$|[^a-z0-9])", re.I),
)

# 2. Midpoint FP headers
RX_MIDPOINT_CI = re.compile(
    r"(?:^|[^a-z0-9])(?:"
    r"ci|c\.i\.|95%\s*ci|90%\s*ci|99%\s*ci|ci[\s_-]*(?:low|lo|high|hi|l|u|min|max|95|90|lower|upper)|"
    r"(?:low|lo|lower|upp|up|upper|inf|sup|95)[\s_-]*ci\d*|cil|ciu|95low|95up|95hi|95lo|"
    r"lcl|ucl|lci\d*|uci\d*|lowci|uppci|lowerci|upperci|uloa|lloa|"
    r"ic0?25|ic975|ebgm0?5|ebgm95|conf\.?\s*int(?:erval)?|"
    r"95%\s*cil|95%\s*ciu|ci\s*inferior|ci\s*superior|inferior\s*95%|superior\s*95%"
    r")(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_MIDPOINT_SUMMARY = re.compile(
    r"(?:^|[^a-z0-9])(?:mean|basemean|meanbias|avg|avgr|average|min(?:imum)?|max(?:imum)?|mzmin|mzmax|mzmed|0-12)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_SEQ_MATRIX = re.compile(
    r"(?:^|[^a-z0-9])(?:p[\s_-]*dist(?:ance)?|pairwise|seq(?:uence)?[\s_-]*(?:id|ident|sim)|identity[\s_-]*matrix|distance[\s_-]*matrix|blast[\s_-]*id|ani|aai|hamming|kimura|k2p|jukes)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_BILINEAR_MAP = re.compile(
    r"(?:^|[^a-z0-9])(?:bilinear|upsampl\w*|interpolat\w*|psf|gaussian[\s_-]*fit|spatial[\s_-]*map|2d[\s_-]*map|heatmap[\s_-]*grid)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)

# 3. Fractional-tail FP headers
RX_TAIL_DERIVED = re.compile(
    r"(?:^|[^a-z0-9])(?:"
    r"delta|yield[\s_-]*gap|error|err|dev(?:iation)?|change|diff(?:erence)?|residual|interference|"
    r"gain|loss|margin|discrepancy|bias|shift|chg|[Δ△][a-z0-9\s_-]*"
    r")(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_TAIL_AXIS = re.compile(
    r"(?:^|[^a-z0-9])(?:"
    r"time\d*|rt|ret(?:ention)?[\s_]*time|age|date|year|yr|timestamp|sec(?:ond)?s?|msec|ms|min(?:ute)?s?|hour|hr|"
    r"wavelength|wavenumber|raman\s*shift|m\s*/\s*z|mz|potential|voltage|v\s+vs\.?\s*(?:rhe|she|sce|ag/?agcl)|v\s+versus\s*(?:rhe|she|sce|ag/?agcl)|"
    r"magnetic\s*field|binding\s*energy|position|coord|depth|distance|2\s*-?\s*theta"
    r")(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_TAIL_FDR = re.compile(
    r"(?:^|[^a-z0-9])(?:fdr|q[\s_-]*val(?:ue)?|padj|p[\s_-]*adj|adj[\s_-]*p|bh[\s_-]*p|bonferroni|lfdr)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_TAIL_IBAQ = re.compile(
    r"(?:^|[^a-z0-9])(?:ibaq|lfq[\s_-]*intensity|maxquant)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)

# 4. Partial-column affine FP headers
RX_AFFINE_ZSCORE = re.compile(
    r"(?:^|[^a-z0-9])(?:z[\s_-]*score|zscore|standardi[sz]ed|z[\s_-]*val|z[\s_-]*norm|cent(?:er|re)d)(?=$|[^a-z0-9])|(?:^|[^a-z0-9])z_[a-z0-9]",
    re.IGNORECASE,
)
RX_AFFINE_NORM = re.compile(
    r"(?:^|[^a-z0-9])(?:norm(?:ali[sz]ed)?|unnormali[sz]ed|raw|cpm|tpm|fpkm|rpkm|rpm|pctref|scoreref|pct[\s_-]*ref|score[\s_-]*ref|fold[\s_-]*change|foldchange|log2?fc|scaled|rel(?:ative)?[\s_-]*\w+|blank|bkg|background)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_AFFINE_ASSAY_OUT = re.compile(
    r"(?:^|[^a-z0-9])(?:conc(?:entration)?|mmol|umol|µmol|nmol|pmol|molecules?|response\s*\(%\)|viability|inhibition|cytotoxicity|cellnum|cell[\s_-]*num(?:ber)?|activity|titer|titre|amount|mass|yield|percent|pct)(?=$|[^a-z0-9])|%",
    re.IGNORECASE,
)
RX_AFFINE_ASSAY_IN = re.compile(
    r"(?:^|[^a-z0-9])(?:abs(?:orbance)?|od\d*|htrf|rlu|rfu|fluor(?:escence)?|lum(?:inescence)?|counts?(?:/s)?|signal|intensity|raw[\s_-]*read|cps|au|mfi|readout)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_AFFINE_EST_MEAS = (
    re.compile(r"(?:^|[^a-z0-9])(?:est(?:imated)?|pred(?:icted)?|fit(?:ted)?|sim(?:ulated)?|model(?:ed|led)?|calc(?:ulated)?|theor(?:etical)?|expected)(?=$|[^a-z0-9])", re.I),
    re.compile(r"(?:^|[^a-z0-9])(?:meas(?:ured)?|obs(?:erved)?|actual|exp(?:erimental)?|true|empirical)(?=$|[^a-z0-9])", re.I),
)
RX_AFFINE_TRIAXIAL = re.compile(
    r"(?:^|[^a-z0-9])(?:sigma[\s_-]*3|σ3|deviator|triaxial|mean[\s_-]*effective[\s_-]*stress|p'|q\s*\(\s*k?pa\s*\)|p\s*\(\s*k?pa\s*\))(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
RX_AFFINE_CYTOSCAPE = re.compile(
    r"(?:^|[^a-z0-9])(?:radiality|averageshortestpathlength|closenesscentrality|neighborhoodconnectivity)(?=$|[^a-z0-9])",
    re.IGNORECASE,
)

RX_FORMULA_CONST = re.compile(
    r"^=(?:COL\(-?\d+\)|[A-Z]{1,3}\d{1,7})([+-])((?:\d+\.?\d*|\.\d+)(?:E[+-]?\d+)?)$",
    re.IGNORECASE,
)
RX_FORMULA_COMPLEMENT = re.compile(
    r"^=(?:1|100)-(?:COL\(-?\d+\)|[A-Z]{1,3}\d{1,7})$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Helpers for parsing evidence_json uniformly across v3..v10 schemas
# ---------------------------------------------------------------------------

def _ref_parts(ref: Any) -> tuple[str, str]:
    """Extract (sheet_name, header_text) from any v3..v10 ref list."""
    if not isinstance(ref, (list, tuple)) or not ref:
        return "", ""
    sheet = str(ref[0] or "")
    header = str(ref[-1] or "") if len(ref) >= 3 else ""
    return sheet, header


def _examples(ev: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(ev, dict):
        return []
    out = [ev]
    for ex in ev.get("other_examples") or []:
        if isinstance(ex, dict):
            out.append(ex)
    return out


def _extract_offset_delta(ex: dict[str, Any]) -> float | None:
    if "delta" in ex and ex["delta"] is not None:
        try:
            return float(ex["delta"])
        except (TypeError, ValueError):
            pass
    offs = ex.get("offsets")
    if isinstance(offs, list) and offs:
        first = offs[0]
        if isinstance(first, (list, tuple)) and first:
            try:
                return float(first[0])
            except (TypeError, ValueError):
                pass
        elif isinstance(first, (int, float)):
            return float(first)
    for key in ("pattern", "formula"):
        val = ex.get(key)
        if isinstance(val, str):
            s = val.replace(" ", "").replace("$", "")
            m = RX_FORMULA_CONST.match(s)
            if m:
                c = float(m.group(2))
                return c if m.group(1) == "+" else -c
    return None


def _is_z_prefix_pair(ha: str, hb: str) -> bool:
    """Detect e.g. 'met sp' vs 'Zmet sp' or 'score' vs 'z_score'."""
    a, b = ha.strip().lower(), hb.strip().lower()
    if not a or not b:
        return False
    for x, y in ((a, b), (b, a)):
        if len(x) >= 3 and (y == f"z{x}" or y == f"z_{x}" or y == f"z-{x}" or y == f"z {x}"):
            return True
    return False


def _is_complementary_headers(ha: str, hb: str) -> bool:
    if not ha or not hb:
        return False
    for rx1, rx2 in RX_COMPLEMENT_PAIR:
        if (rx1.search(ha) and rx2.search(hb)) or (rx2.search(ha) and rx1.search(hb)):
            return True
    return False


# ---------------------------------------------------------------------------
# Metadata-only FP classifiers (return reason string or None)
# ---------------------------------------------------------------------------

def classify_offset_example(scanner_name: str, ex: dict[str, Any]) -> str | None:
    """Zero-loss FP rules for additive_offset / affine_replicate_formula / shared_formula_offset."""
    a_ref = ex.get("a") or ex.get("column")
    b_ref = ex.get("b")
    sheet_a, ha = _ref_parts(a_ref)
    sheet_b, hb = _ref_parts(b_ref)
    both_hdr = f"{ha} | {hb}".strip(" |")
    formula = str(ex.get("pattern") or ex.get("formula") or "").replace(" ", "").replace("$", "")
    delta = _extract_offset_delta(ex)
    n = ex.get("n") or ex.get("count")

    # 1. Explicit complementary formula (=1-X or =100-X)
    if formula and RX_FORMULA_COMPLEMENT.match(formula):
        return "offset:complement_formula"

    # 2. X-axis headers (Potential, E (V), Raman, Magnetic field, R (Å), Time, RT, xmin/xmax, wavelength, m/z)
    if ha and RX_XAXIS.search(ha) and (not hb or RX_XAXIS.search(hb) or ha.lower() == hb.lower()):
        return "offset:xaxis_header"
    if hb and RX_XAXIS.search(hb) and not ha:
        return "offset:xaxis_header"

    # 3. Position / Start / End ±1 or fixed-width interval (start -> end, lower bound -> upper bound)
    if delta is not None and abs(abs(delta) - 1.0) <= 1e-6:
        if RX_POS_BOUND.search(both_hdr):
            return "offset:position_plus_minus_1"
    if ha and hb and (
        (RX_INTERVAL_PAIR[0].search(ha) and RX_INTERVAL_PAIR[1].search(hb))
        or (RX_INTERVAL_PAIR[1].search(ha) and RX_INTERVAL_PAIR[0].search(hb))
    ):
        return "offset:interval_bounds"
    if delta is not None and abs(delta) in (1.0, 2.0, 3.0, 6.0, 9.0):
        if ha and hb and RX_LOG_UNIT.search(ha) and RX_LOG_UNIT.search(hb):
            return "offset:log10_unit_conversion"

    # 4. qPCR ddCt / dCt calibrator subtraction (forward direction ONLY: never raw Ct = ddCt + c!)
    if scanner_name == "batch_v5/affine_replicate_formula":
        if ha and RX_DDCT.search(ha):
            return "offset:qpcr_ddct"
        if ha and RX_DCT.search(ha) and delta is not None and delta < 0:
            return "offset:qpcr_dct_sub"
    else:
        # a -> b is forward qPCR normalization if b is ddCt, or (a is raw Ct and b is dCt with negative offset)
        if hb and RX_DDCT.search(hb):
            return "offset:qpcr_ddct"
        if ha and RX_DDCT.search(ha) and hb and RX_DCT.search(hb):
            return "offset:qpcr_ddct"
        if ha and RX_CT_RAW.search(ha) and hb and RX_DCT.search(hb) and (delta is None or delta < 0):
            return "offset:qpcr_dct_sub"

    # 5. Blank / Background subtraction
    if RX_BLANK.search(both_hdr):
        return "offset:blank_background"

    # 6. Z-score / centered / standardized
    if RX_ZSCORE.search(both_hdr) or _is_z_prefix_pair(ha, hb):
        return "offset:zscore_centered"

    # 7. Complementary column pairs (mob_fr/immob_fr, Forward/Reverse, F/M, etc.)
    if _is_complementary_headers(ha, hb):
        return "offset:complementary_columns"

    # 8. +180° / ±360° angle wrap
    if delta is not None and (abs(abs(delta) - 180.0) <= 1e-4 or abs(abs(delta) - 360.0) <= 1e-4):
        if RX_ANGLE.search(both_hdr) or RX_ANGLE.search(f"{sheet_a} {sheet_b}"):
            return "offset:angle_wrap_180"

    # 9. year - 1 lag
    if delta is not None and abs(abs(delta) - 1.0) <= 1e-6:
        if RX_YEAR_LAG.search(both_hdr):
            return "offset:year_lag"

    # 10. Mascot m/z - 1.0073 proton mass shift
    if delta is not None and abs(abs(delta) - 1.007276) <= 0.0025:
        if RX_MASCOT_MZ.search(both_hdr) or RX_MASCOT_MZ.search(f"{sheet_a} {sheet_b}"):
            return "offset:mascot_proton_mz"

    # 11. Temperature °F/°C or °C/K (±273.15 or ±32)
    if delta is not None and (abs(abs(delta) - 273.15) <= 0.2 or abs(abs(delta) - 32.0) <= 1e-3):
        if RX_TEMP.search(both_hdr) or RX_TEMP.search(f"{sheet_a} {sheet_b}") or abs(abs(delta) - 273.15) <= 0.02:
            return "offset:temp_unit_conversion"

    # 12. Tare / net weight
    if RX_TARE.search(both_hdr):
        return "offset:tare_net_weight"

    # 13. LJP (liquid junction potential / reference electrode shift)
    if RX_LJP.search(both_hdr):
        return "offset:ljp_reference_electrode"

    # 14. Age + 0.5 / Age centering
    if RX_AGE.search(both_hdr) and delta is not None:
        if abs(abs(delta) - 0.5) <= 1e-6 or (
            scanner_name == "batch_v9/shared_formula_offset"
            and ha and hb and RX_AGE.search(ha) and RX_AGE.search(hb)
        ):
            return "offset:age_shift"

    # 15. Explicit shifted/stacked display column (e.g. "Shift intensity" with formula =B2+3000)
    if RX_SHIFTED_PLOT.search(hb or ha):
        return "offset:stacked_plot_shift"

    # 16. Mathematical identities: n = 4 (df = 2) p = 1 - |r|; |beta| < 0.005 exp(beta) ≈ 1 + beta
    if n == 4 and ha and hb:
        if (RX_CORR_P_R[0].search(ha) and RX_CORR_P_R[1].search(hb)) or (
            RX_CORR_P_R[1].search(ha) and RX_CORR_P_R[0].search(hb)
        ):
            return "offset:math_n4_p_1_minus_r"
    if delta is not None and abs(abs(delta) - 1.0) <= 0.005 and ha and hb:
        if (RX_BETA_EXP[0].search(ha) and RX_BETA_EXP[1].search(hb)) or (
            RX_BETA_EXP[1].search(ha) and RX_BETA_EXP[0].search(hb)
        ):
            return "offset:math_exp_beta_approx"

    return None


def classify_midpoint_example(ex: dict[str, Any]) -> str | None:
    """Zero-loss FP rules for batch_v10/any_position_midpoint_and_sd_mean."""
    # Never filter stdev_includes_own_mean via midpoint header rules!
    if ex.get("mode") == "stdev_includes_own_mean":
        return None
    sheet, header = _ref_parts(ex.get("a"))
    asset = str(ex.get("asset") or "")
    if header and RX_MIDPOINT_CI.search(header):
        return "midpoint:ci_bounds_header"
    if header and RX_MIDPOINT_SUMMARY.search(header):
        return "midpoint:mean_minmax_header"
    if RX_SEQ_MATRIX.search(f"{sheet} {header} {asset}"):
        return "midpoint:pairwise_distance_matrix"
    if RX_BILINEAR_MAP.search(f"{sheet} {header}"):
        return "midpoint:bilinear_or_psf_map"
    return None


def classify_tail_example(scanner_name: str, ex: dict[str, Any]) -> str | None:
    """Zero-loss FP rules for fractional_tail_null_scored & cross_sheet_fractional_tail."""
    sheet_a, ha = _ref_parts(ex.get("a"))
    sheet_b, hb = _ref_parts(ex.get("b"))
    both_hdr = f"{ha} | {hb}".strip(" |")

    # 1. Derived difference / error / change / interference headers
    if ha and RX_TAIL_DERIVED.search(ha):
        return "tail:derived_diff_error_header"
    if hb and RX_TAIL_DERIVED.search(hb):
        return "tail:derived_diff_error_header"

    # 2. Monotonic time / RT / age / axis headers
    if ha and RX_TAIL_AXIS.search(ha) and (not hb or RX_TAIL_AXIS.search(hb) or ha.lower() == hb.lower()):
        return "tail:monotonic_axis_header"
    if hb and RX_TAIL_AXIS.search(hb) and not ha:
        return "tail:monotonic_axis_header"

    # 3. FDR / adjusted p-value ceilings
    if RX_TAIL_FDR.search(both_hdr):
        return "tail:fdr_ceiling_header"

    # 4. MaxQuant iBAQ
    if RX_TAIL_IBAQ.search(both_hdr):
        return "tail:maxquant_ibaq"

    return None


def classify_partial_affine_example(ex: dict[str, Any]) -> str | None:
    """Zero-loss FP rules for batch_v6/partial_column_affine."""
    sheet_a, ha = _ref_parts(ex.get("a"))
    sheet_b, hb = _ref_parts(ex.get("b"))
    both_hdr = f"{ha} | {hb}".strip(" |")
    factor = ex.get("factor")
    delta = ex.get("delta")
    try:
        factor_f = float(factor) if factor is not None else None
        delta_f = float(delta) if delta is not None else None
    except (TypeError, ValueError):
        factor_f = delta_f = None

    # 1. Complementary identity:
    #    (a) factor ≈ -1 and delta ∈ {1, 100}
    #    (b) delta ≈ 1 (or Cytoscape Radiality delta ≈ 1 - factor) and factor < 0 and -1/factor ≈ integer N >= 2
    if factor_f is not None and delta_f is not None:
        if abs(factor_f + 1.0) <= 1e-3 and (abs(delta_f - 1.0) <= 1e-3 or abs(delta_f - 100.0) <= 1e-2):
            return "affine:complementary_identity"
        if factor_f < -1e-4:
            inv_n = -1.0 / factor_f
            nearest_n = round(inv_n)
            if nearest_n >= 2 and abs(inv_n - nearest_n) <= 2e-3:
                if abs(delta_f - 1.0) <= 2e-3:
                    return "affine:complementary_1_minus_x_over_n"
                if abs(delta_f - (1.0 - factor_f)) <= 2e-3 and RX_AFFINE_CYTOSCAPE.search(both_hdr):
                    return "affine:cytoscape_radiality_identity"
        # Temperature °F/°C conversion
        if (abs(factor_f - 1.8) <= 1e-3 and abs(delta_f - 32.0) <= 0.1) or (
            abs(factor_f - 5.0 / 9.0) <= 1e-3 and abs(delta_f + 160.0 / 9.0) <= 0.1
        ):
            return "affine:temp_f_c_conversion"
        # Triaxial p = sigma3 + q/3 (factor ≈ 1/3 or 3)
        if (abs(factor_f - 1.0 / 3.0) <= 2e-3 or abs(factor_f - 3.0) <= 1e-2) and (
            RX_AFFINE_TRIAXIAL.search(both_hdr) or RX_AFFINE_TRIAXIAL.search(f"{sheet_a} {sheet_b}")
        ):
            return "affine:triaxial_p_sigma3_q3"

    # 2. Z-score / standardization pairs
    if RX_AFFINE_ZSCORE.search(both_hdr) or _is_z_prefix_pair(ha, hb):
        return "affine:zscore_pair"

    # 3. Normalized / unnormalized / CPM / pctRef / scoreRef / fold_change / blank
    if RX_AFFINE_NORM.search(both_hdr):
        return "affine:derived_norm_metric"

    # 4. Assay calibration pairs (conc/mmol/molecules/Response (%) vs Abs/OD/HTRF/RLU)
    if ha and hb:
        if (RX_AFFINE_ASSAY_OUT.search(ha) and RX_AFFINE_ASSAY_IN.search(hb)) or (
            RX_AFFINE_ASSAY_IN.search(ha) and RX_AFFINE_ASSAY_OUT.search(hb)
        ):
            return "affine:assay_calibration_pair"

    # 5. Estimated / Predicted / Simulated vs Measured / Observed
    if ha and hb:
        if (RX_AFFINE_EST_MEAS[0].search(ha) and RX_AFFINE_EST_MEAS[1].search(hb)) or (
            RX_AFFINE_EST_MEAS[1].search(ha) and RX_AFFINE_EST_MEAS[0].search(hb)
        ):
            return "affine:estimated_vs_measured"
        if RX_AFFINE_EST_MEAS[0].search(ha) or RX_AFFINE_EST_MEAS[0].search(hb):
            # e.g. 'Simulated (One Loop)' vs 'f(Hz)' or 'Predicted' vs '1X'
            if re.search(r"simulat|model", f"{sheet_a} {sheet_b} {both_hdr}", re.I):
                return "affine:simulation_model_sheet"

    # 6. Complementary headers (e.g. Forward/Reverse, F/M)
    if _is_complementary_headers(ha, hb):
        return "affine:complementary_headers"

    return None


def classify_example_metadata(scanner_name: str, ex: dict[str, Any]) -> str | None:
    if scanner_name in OFFSET_SCANNERS:
        return classify_offset_example(scanner_name, ex)
    if scanner_name == "batch_v10/any_position_midpoint_and_sd_mean":
        return classify_midpoint_example(ex)
    if scanner_name in TAIL_SCANNERS:
        return classify_tail_example(scanner_name, ex)
    if scanner_name == "batch_v6/partial_column_affine":
        return classify_partial_affine_example(ex)
    return None


def classify_hit_metadata(scanner_name: str, ev: dict[str, Any]) -> tuple[bool, str | None, list[dict[str, Any]]]:
    """Evaluate all grouped examples in a scanner_hit.

    Returns (is_fp, primary_reason, surviving_examples).
    Zero-loss rule: a hit is marked FP ONLY if EVERY example in the hit is FP.
    """
    exs = _examples(ev)
    if not exs:
        return False, None, []
    reasons = []
    survivors = []
    for ex in exs:
        reason = classify_example_metadata(scanner_name, ex)
        if reason is None:
            survivors.append(ex)
        else:
            reasons.append(reason)
    if not survivors and reasons:
        top_reason = Counter(reasons).most_common(1)[0][0]
        return True, top_reason, []
    return False, None, survivors


# ---------------------------------------------------------------------------
# Optional value-based FP rules (--inspect-files mode)
# ---------------------------------------------------------------------------

def is_monotonic_or_triangle_wave(values: np.ndarray, tol: float = 1e-3) -> bool:
    """True for monotonic axes or cyclic-voltammetry triangle waves (|diff| = const)."""
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 6:
        return False
    d = np.diff(x)
    ad = np.abs(d)
    nz = ad > 0
    if nz.mean() < 0.8:
        return False
    step = float(np.median(ad[nz]))
    if step <= 0:
        return False
    # Monotonic constant or smooth axis
    if np.all(d >= -1e-12 * step) or np.all(d <= 1e-12 * step):
        if np.ptp(ad[nz]) <= max(1e-9, tol * step):
            return True
        if np.all(x > 0) or np.all(x < 0):
            g = np.diff(np.log(np.abs(x)))
            if np.ptp(g) <= max(1e-9, tol * float(np.mean(np.abs(g)))):
                return True
    # Triangle wave (cyclic voltammetry): |diff| ≈ const with few turnarounds
    const_mag = np.mean(np.abs(ad[nz] - step) <= max(1e-9, tol * step)) >= 0.9
    if const_mag:
        signs = np.sign(d[nz])
        flips = int(np.sum(signs[1:] != signs[:-1]))
        if flips <= max(8, len(x) // 10):
            return True
    return False


def is_float32_quantization_tail(values: np.ndarray, share: float = 0.8) -> bool:
    """True if >= share of values equal float(np.float32(round(x, d))) for d in 1..3."""
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 6:
        return False
    on = np.zeros(len(x), dtype=bool)
    for d in (1, 2, 3):
        q = np.round(x, d).astype(np.float32).astype(np.float64)
        on |= np.abs(x - q) <= 1e-12 * np.maximum(1.0, np.abs(x))
    # Only flag as float32 tail if raw values actually look high-decimal (not exact decimal)
    not_exact_dec = np.abs(x - np.round(x, 3)) > 1e-9
    return bool(on.mean() >= share and not_exact_dec.mean() >= 0.5)


def is_small_denominator_rational_grid(values: np.ndarray, max_d: int = 70, tol: float = 1e-4, share: float = 0.85) -> bool:
    """True when >= share of values sit on k/d (or 100*k/d) for a single small integer d <= max_d."""
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 6:
        return False
    # Check single shared denominator d <= max_d (avoids accidental multi-denom coverage)
    for d in range(1, max_d + 1):
        if np.mean(np.abs(x - np.rint(x * d) / d) <= tol) >= share:
            return True
        if np.mean(np.abs(x - 100.0 * np.rint(x * d / 100.0) / d) <= tol) >= share:
            return True
    return False


def is_fdr_ceiling_series(values: np.ndarray) -> bool:
    """True for probability/FDR columns saturated at ~0.9999 / 1.0."""
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 6:
        return False
    if np.all((x >= 0.0) & (x <= 1.0 + 1e-9)):
        if np.mean(x >= 0.999) >= 0.5:
            return True
    return False


def is_flat_tiny_spread_block(block: np.ndarray, rel_tol: float = 1e-4) -> bool:
    """True if >= 80% of rows in a midpoint block have (max - min) / max(|x|) < rel_tol."""
    B = np.asarray(block, dtype=float)
    if B.ndim != 2 or B.shape[0] < 4 or B.shape[1] < 3:
        return False
    row_ok = np.all(np.isfinite(B), axis=1)
    B = B[row_ok]
    if len(B) < 4:
        return False
    spread = np.ptp(B, axis=1)
    scale = np.maximum(np.max(np.abs(B), axis=1), 1e-30)
    return bool(np.mean(spread / scale < rel_tol) >= 0.8)


def is_pairwise_distance_or_bilinear_grid(sheet_values: np.ndarray, block: np.ndarray) -> str | None:
    """Detect pairwise sequence-identity/p-distance matrices or 2D bilinear upsampling grids."""
    V = np.asarray(sheet_values, dtype=float)
    # 1. Pairwise symmetric matrix check (square submatrix with constant 0 or 1 or 100 diagonal)
    h, w = V.shape
    m = min(h, w)
    if m >= 6:
        # Find top-left finite square block
        finite_rows = np.flatnonzero(np.sum(np.isfinite(V), axis=1) >= 6)
        finite_cols = np.flatnonzero(np.sum(np.isfinite(V), axis=0) >= 6)
        if len(finite_rows) >= 6 and len(finite_cols) >= 6:
            r0, c0 = int(finite_rows[0]), int(finite_cols[0])
            k = min(len(finite_rows), len(finite_cols), 40)
            sub = V[r0 : r0 + k, c0 : c0 + k]
            if sub.shape == (k, k) and np.all(np.isfinite(sub)):
                diag = np.diag(sub)
                if np.ptp(diag) <= 1e-6 and (abs(diag[0]) <= 1e-6 or abs(diag[0] - 1.0) <= 1e-6 or abs(diag[0] - 100.0) <= 1e-4):
                    sym = np.max(np.abs(sub - sub.T)) <= 1e-4 * max(1.0, float(np.max(np.abs(sub))))
                    if sym:
                        return "midpoint:pairwise_distance_matrix_values"
    # 2. 2D bilinear upsampling grid: along columns or rows, second differences vanish on >= 70% of interior points
    B = np.asarray(block, dtype=float)
    if B.ndim == 2 and B.shape[0] >= 8 and B.shape[1] >= 3:
        ok = np.all(np.isfinite(B), axis=1)
        B = B[ok]
        if len(B) >= 8:
            d2_col = np.diff(B, n=2, axis=0)
            scale = max(float(np.ptp(B)), 1e-9)
            zero_d2 = np.mean(np.abs(d2_col) <= 1e-4 * scale)
            if zero_d2 >= 0.7:
                return "midpoint:bilinear_upsampling_grid"
    return None


def _col_spec_to_index(spec: Any) -> int | None:
    if isinstance(spec, int):
        return spec
    if isinstance(spec, str) and spec.isalpha():
        from openpyxl.utils import column_index_from_string
        return column_index_from_string(spec.upper())
    return None


def inspect_local_file_for_hit(
    scanner_name: str,
    ev: dict[str, Any],
    file_path: Path,
) -> str | None:
    """Inspect a local workbook file for value-based FP patterns on a single hit."""
    from batch_scanner.detectors import source_data_forensics_v10 as v10

    sheets = {s.name: s for s in v10.load(file_path, file_path.name, [v10.BOOK_CELLS])}
    exs = _examples(ev)
    if not exs:
        return None

    reasons = []
    for ex in exs:
        # First check metadata
        r = classify_example_metadata(scanner_name, ex)
        if r:
            reasons.append(r)
            continue
        a_ref = ex.get("a") or ex.get("column")
        if not isinstance(a_ref, (list, tuple)) or not a_ref:
            return None
        sname = str(a_ref[0])
        sheet = sheets.get(sname)
        if sheet is None:
            return None

        if scanner_name in OFFSET_SCANNERS:
            col_idx = _col_spec_to_index(a_ref[2] if len(a_ref) >= 5 and a_ref[1] in ("column", "row") else a_ref[1])
            if col_idx is not None and 1 <= col_idx <= sheet.values.shape[1]:
                vals = sheet.values[:, col_idx - 1]
                if is_monotonic_or_triangle_wave(vals):
                    reasons.append("offset:monotonic_or_triangle_wave_axis")
                    continue
            return None

        if scanner_name == "batch_v10/any_position_midpoint_and_sd_mean":
            if ex.get("mode") == "stdev_includes_own_mean":
                return None
            if len(a_ref) >= 5 and a_ref[1] == "block":
                c0 = int(a_ref[2]) - 1
                r0, r1 = int(a_ref[3]) - 1, int(a_ref[4])
                w = int(ex.get("width") or 3)
                block = sheet.values[r0:r1, c0 : c0 + w]
                if is_flat_tiny_spread_block(block):
                    reasons.append("midpoint:flat_tiny_spread_tuple")
                    continue
                grid_reason = is_pairwise_distance_or_bilinear_grid(sheet.values, block)
                if grid_reason:
                    reasons.append(grid_reason)
                    continue
            return None

        if scanner_name in TAIL_SCANNERS:
            if len(a_ref) >= 5 and a_ref[1] == "column":
                c_idx = int(a_ref[2]) - 1
                r0, r1 = int(a_ref[3]) - 1, int(a_ref[4])
                if 0 <= c_idx < sheet.values.shape[1]:
                    vals = sheet.values[r0:r1, c_idx]
                    if is_monotonic_or_triangle_wave(vals):
                        reasons.append("tail:monotonic_axis_values")
                        continue
                    if is_float32_quantization_tail(vals):
                        reasons.append("tail:float32_quantization")
                        continue
                    if is_small_denominator_rational_grid(vals):
                        reasons.append("tail:small_denom_rational_grid")
                        continue
                    if is_fdr_ceiling_series(vals):
                        reasons.append("tail:fdr_ceiling_values")
                        continue
            return None

        return None

    if len(reasons) == len(exs):
        return Counter(reasons).most_common(1)[0][0]
    return None


def _find_local_file(asset: str, paper_id: str, search_dirs: list[Path]) -> Path | None:
    if not asset:
        return None
    for base in search_dirs:
        if not base.is_dir():
            continue
        direct = base / asset
        if direct.is_file():
            return direct
        nested = base / paper_id / asset
        if nested.is_file():
            return nested
    return None


# ---------------------------------------------------------------------------
# Survivor Ranking for Wave Managers
# ---------------------------------------------------------------------------

SCANNER_BASE_WEIGHT = {
    "batch_v10/any_position_midpoint_and_sd_mean": 40.0,
    "batch_v10/fractional_tail_null_scored": 42.0,
    "batch_v9/shared_formula_offset": 35.0,
    "batch_v5/affine_replicate_formula": 34.0,
    "batch_v6/partial_column_affine": 26.0,
    "batch_v9/cross_sheet_fractional_tail": 24.0,
    "batch_v3/additive_offset": 20.0,
}
GRADE_BONUS = {"S": 35.0, "A": 20.0, "B": 10.0, "C": 4.0, "D": 0.0}


def rank_survivor(row: dict[str, Any], surviving_examples: list[dict[str, Any]]) -> float:
    """Score a surviving hit for Wave Manager triage priority."""
    scanner = row["scanner_name"]
    score = SCANNER_BASE_WEIGHT.get(scanner, 15.0)
    grade = str(row.get("predicted_grade") or (row.get("evidence_json") or {}).get("grade") or "")
    score += GRADE_BONUS.get(grade, 0.0)
    cites = int(row.get("citations") or 0)
    score += min(25.0, 5.0 * math.log10(cites + 1))

    best_ev = 0.0
    for ex in surviving_examples:
        ev_score = 0.0
        n = int(ex.get("matched") or ex.get("n") or ex.get("count") or 0)
        ev_score += min(12.0, 3.0 * math.log10(max(n, 1) + 1))
        if ex.get("mode") == "stdev_includes_own_mean":
            ev_score += 18.0
        if ex.get("zero_sum_offsets"):
            ev_score += 12.0
        if ex.get("tenfold_decimal_shift"):
            ev_score += 8.0
        if ex.get("distinct_offsets") and int(ex["distinct_offsets"]) >= 4:
            ev_score += 6.0
        if ex.get("b_asset") and ex.get("asset") and ex["b_asset"] != ex["asset"]:
            ev_score += 4.0
        a_sheet, ha = _ref_parts(ex.get("a") or ex.get("column"))
        b_sheet, hb = _ref_parts(ex.get("b"))
        if a_sheet and b_sheet and a_sheet != b_sheet:
            ev_score += 4.0
        if ha and hb and ha.lower() != hb.lower():
            ev_score += 3.0
        best_ev = max(best_ev, ev_score)
    return round(score + best_ev, 2)


# ---------------------------------------------------------------------------
# Database query, breakdown formatting, and CLI
# ---------------------------------------------------------------------------

@dataclass
class PrefilterResult:
    row: dict[str, Any]
    is_fp: bool
    reason: str | None
    rank: float
    survivor_count: int


def fetch_hits(
    conn: Any,
    scanners: list[str] | None,
    journal: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    clauses = ["sh.status = 'new'"]
    params: list[Any] = []
    if scanners:
        clauses.append("sh.scanner_name = ANY(%s)")
        params.append(scanners)
    if journal:
        clauses.append("COALESCE(g.journal, p.journal_canonical, p.journal_raw, '') ILIKE %s")
        params.append(f"%{journal}%")
    where_sql = " AND ".join(clauses)
    params.append(limit)
    return conn.execute(
        f"""
        SELECT sh.id, sh.paper_id, sh.scanner_name, sh.score, sh.summary, sh.evidence_json,
               COALESCE(g.journal, p.journal_canonical, p.journal_raw, '') AS journal,
               COALESCE(g.citations, p.citations, 0) AS citations,
               COALESCE(g.predicted_grade, sh.evidence_json->>'grade', '') AS predicted_grade,
               COALESCE(g.priority_score, 0) AS priority_score
        FROM scanner_hits sh
        LEFT JOIN grade_s_candidates g ON g.pmcid = sh.paper_id
        LEFT JOIN papers p ON p.pmcid = sh.paper_id
        WHERE {where_sql}
        ORDER BY COALESCE(g.priority_score, 0) DESC, COALESCE(g.citations, p.citations, 0) DESC, sh.id DESC
        LIMIT %s
        """,
        params,
    ).fetchall()


def validate_against_confirmed(conn: Any, scanners: list[str]) -> list[dict[str, Any]]:
    """Verify 0% loss on confirmed high/critical findings from the target scanners."""
    rows = conn.execute(
        """
        SELECT sh.id, sh.paper_id, sh.scanner_name, sh.evidence_json,
               f.id AS finding_id, f.effective_severity, f.title
        FROM scanner_hits sh
        JOIN findings f ON f.source_hit_id = sh.id
        WHERE sh.scanner_name = ANY(%s)
          AND f.effective_verdict = 'confirmed'
          AND f.effective_severity IN ('high', 'critical')
        ORDER BY f.id DESC
        """,
        (scanners,),
    ).fetchall()
    leaks = []
    for row in rows:
        is_fp, reason, _ = classify_hit_metadata(row["scanner_name"], row["evidence_json"] or {})
        if is_fp:
            leaks.append(
                {
                    "hit_id": row["id"],
                    "finding_id": row["finding_id"],
                    "severity": row["effective_severity"],
                    "scanner": row["scanner_name"],
                    "paper_id": row["paper_id"],
                    "reason": reason,
                    "title": row["title"],
                }
            )
    return leaks


def run_prefilter(
    rows: list[dict[str, Any]],
    *,
    inspect_files: bool = False,
    local_dirs: list[Path] | None = None,
) -> list[PrefilterResult]:
    search_dirs = local_dirs or [ROOT / "corpus_local", ROOT / "data_tmp"]
    out: list[PrefilterResult] = []
    for row in rows:
        ev = row.get("evidence_json") or {}
        scanner = row["scanner_name"]
        is_fp, reason, survivors = classify_hit_metadata(scanner, ev)
        if not is_fp and inspect_files:
            asset = str(ev.get("asset") or "")
            fpath = _find_local_file(asset, row["paper_id"], search_dirs)
            if fpath is not None:
                try:
                    file_reason = inspect_local_file_for_hit(scanner, ev, fpath)
                except Exception:
                    file_reason = None
                if file_reason:
                    is_fp, reason, survivors = True, file_reason, []
        rank = 0.0 if is_fp else rank_survivor(row, survivors or [ev])
        out.append(PrefilterResult(row=row, is_fp=is_fp, reason=reason, rank=rank, survivor_count=len(survivors)))
    return out


def apply_dismissals(conn: Any, fp_results: list[PrefilterResult]) -> int:
    if not fp_results:
        return 0
    updated = 0
    with conn.transaction():
        for res in fp_results:
            hit = res.row
            reason = res.reason or "prefilter_fp"
            old_summary = str(hit.get("summary") or "")
            new_summary = (
                f"[PREFILTER] FP ({reason}): {old_summary}"
                if not old_summary.startswith("[PREFILTER]")
                else old_summary
            )
            cur = conn.execute(
                """
                UPDATE scanner_hits
                SET status = 'dismissed',
                    summary = %s,
                    evidence_json = evidence_json || jsonb_build_object(
                        'prefilter_dismissed', true,
                        'prefilter_reason', %s::text
                    )
                WHERE id = %s AND status = 'new'
                """,
                (new_summary[:1000], reason, hit["id"]),
            )
            updated += cur.rowcount
    return updated


def format_report(results: list[PrefilterResult], *, top_n: int = 25, applied: int | None = None) -> str:
    by_scanner: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"scanned": 0, "fp": 0, "survivors": 0, "reasons": Counter()}
    )
    all_reasons: Counter[str] = Counter()
    survivors: list[PrefilterResult] = []
    for res in results:
        st = by_scanner[res.row["scanner_name"]]
        st["scanned"] += 1
        if res.is_fp:
            st["fp"] += 1
            st["reasons"][res.reason] += 1
            all_reasons[res.reason] += 1
        else:
            st["survivors"] += 1
            survivors.append(res)

    lines: list[str] = []
    mode_tag = f"APPLIED ({applied} dismissed)" if applied is not None else "DRY-RUN (read-only)"
    lines.append(f"=== Triage Pre-Filter Summary [{mode_tag}] ===")
    lines.append("")
    lines.append(
        f"{'Scanner':<45} {'Scanned':>8} {'FP Flag':>8} {'Survive':>8} {'FP Rate':>8}  Top FP Reasons"
    )
    lines.append("-" * 112)
    tot_scanned = tot_fp = tot_surv = 0
    for sc in sorted(by_scanner, key=lambda s: -by_scanner[s]["scanned"]):
        st = by_scanner[sc]
        tot_scanned += st["scanned"]
        tot_fp += st["fp"]
        tot_surv += st["survivors"]
        rate = 100.0 * st["fp"] / st["scanned"] if st["scanned"] else 0.0
        top_r = ", ".join(f"{k}({v})" for k, v in st["reasons"].most_common(3)) or "-"
        lines.append(
            f"{sc:<45} {st['scanned']:>8} {st['fp']:>8} {st['survivors']:>8} {rate:>7.1f}%  {top_r}"
        )
    lines.append("-" * 112)
    tot_rate = 100.0 * tot_fp / tot_scanned if tot_scanned else 0.0
    lines.append(f"{'TOTAL':<45} {tot_scanned:>8} {tot_fp:>8} {tot_surv:>8} {tot_rate:>7.1f}%")

    if all_reasons:
        lines.append("")
        lines.append("=== Top FP Reasons (overall) ===")
        for reason, cnt in all_reasons.most_common(15):
            lines.append(f"  {cnt:>5}  {reason}")

    survivors.sort(key=lambda r: (-r.rank, -int(r.row.get("citations") or 0), r.row["id"]))
    if survivors and top_n > 0:
        lines.append("")
        lines.append(f"=== Top {min(top_n, len(survivors))} Ranked Survivors for Wave Managers ===")
        lines.append(
            f"{'Rank':>6} {'HitID':>7} {'Grade':>5} {'Cites':>6} {'Paper':<18} {'Scanner':<38} {'Header / Preview'}"
        )
        lines.append("-" * 120)
        for res in survivors[:top_n]:
            row = res.row
            ev = row.get("evidence_json") or {}
            _, ha = _ref_parts(ev.get("a") or ev.get("column"))
            _, hb = _ref_parts(ev.get("b"))
            preview = f"{ha} -> {hb}" if hb else (ha or ev.get("mode") or ev.get("pattern") or ev.get("formula") or "")
            preview = str(preview).replace("\n", " ")[:48]
            lines.append(
                f"{res.rank:>6.1f} {row['id']:>7} {str(row.get('predicted_grade') or '-'):>5} "
                f"{int(row.get('citations') or 0):>6} {row['paper_id']:<18} "
                f"{row['scanner_name']:<38} {preview}"
            )
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True, help="Read-only preview (default).")
    mode.add_argument("--apply", action="store_true", help="Write dismissals to scanner_hits (status='dismissed').")
    p.add_argument(
        "--scanner",
        action="append",
        help="Scanner name(s) to inspect (repeatable or comma-separated). Defaults to the 7 prefilter target scanners; pass 'all' for any.",
    )
    p.add_argument("--journal", help="Case-insensitive journal substring filter.")
    p.add_argument("--limit", type=int, default=2000, help="Max status='new' hits to inspect (default: 2000).")
    p.add_argument("--top", type=int, default=25, help="Number of top-ranked survivors to display (default: 25).")
    p.add_argument("--inspect-files", action="store_true", help="Also inspect cached local workbooks for value-based FP rules.")
    p.add_argument("--local-dir", action="append", type=Path, help="Extra local directory to search for workbook assets.")
    p.add_argument("--validate-confirmed", action="store_true", help="Run zero-loss audit against confirmed high/critical findings.")
    p.add_argument("--json", action="store_true", help="Output structured JSON summary.")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    from audit_db import connect

    args = parse_args(argv)
    if args.limit < 1:
        raise SystemExit("--limit must be positive")

    scanners: list[str] | None
    if not args.scanner:
        scanners = list(TARGET_SCANNERS)
    else:
        parsed = [s.strip() for item in args.scanner for s in item.split(",") if s.strip()]
        scanners = None if any(s.lower() == "all" for s in parsed) else parsed

    with connect() as conn:
        if args.validate_confirmed:
            conn.execute("SET TRANSACTION READ ONLY")
            leaks = validate_against_confirmed(conn, scanners or list(TARGET_SCANNERS))
            if args.json:
                print(json.dumps({"confirmed_leaks": leaks}, indent=2))
            else:
                print(f"Confirmed high/critical leaks: {len(leaks)}")
                for leak in leaks:
                    print("  LEAK:", leak)
            return 1 if leaks else 0

        if not args.apply:
            conn.execute("SET TRANSACTION READ ONLY")
        rows = fetch_hits(conn, scanners, args.journal, args.limit)
        results = run_prefilter(rows, inspect_files=args.inspect_files, local_dirs=args.local_dir)
        applied = apply_dismissals(conn, [r for r in results if r.is_fp]) if args.apply else None

    if args.json:
        by_sc = defaultdict(lambda: {"scanned": 0, "fp_flagged": 0, "survivors": 0, "reasons": Counter()})
        for r in results:
            st = by_sc[r.row["scanner_name"]]
            st["scanned"] += 1
            if r.is_fp:
                st["fp_flagged"] += 1
                st["reasons"][r.reason] += 1
            else:
                st["survivors"] += 1
        payload = {
            "mode": "apply" if args.apply else "dry-run",
            "applied": applied,
            "total_scanned": len(results),
            "total_fp": sum(r.is_fp for r in results),
            "total_survivors": sum(not r.is_fp for r in results),
            "scanners": {k: {**v, "reasons": dict(v["reasons"])} for k, v in by_sc.items()},
        }
        print(json.dumps(payload, indent=2))
    else:
        print(format_report(results, top_n=args.top, applied=applied))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
