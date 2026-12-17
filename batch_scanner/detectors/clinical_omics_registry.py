"""batch_v11 ClinicalTrials.gov, GEO metadata cross-check & RCT Carlisle-Stouffer auditor.

High-precision, conservative forensic detectors targeting clinical trials and
genomics/proteomics publications:

1. ``registry_ctgov_outcome_or_enrollment_mismatch``:
   Cross-checks a paper's own registered ClinicalTrials.gov v2 study record
   against its JATS XML text for indisputable contradictions in:
   - Actual enrollment / randomized N (>20% discrepancy),
   - Posted primary outcome results (significance flip p < 0.05 vs p >= 0.10,
     contradictory 95% CI effect estimate, or mismatched arm event counts),
   - Retrospective primary outcome switching after primary completion.

2. ``rct_carlisle_stouffer_randomization``:
   Monte Carlo rounding-aware Carlisle-Stouffer randomization integrity test
   over >= 6 independent continuous baseline variables (mean +/- SD) in genuine
   parallel-arm human RCTs, strictly excluding observational, matched,
   stratified, minimization, cluster-randomized, crossover, and SEM tables.

3. ``registry_geo_sample_mismatch``:
   Cross-checks a paper's own deposited NCBI GEO ``GSE`` series SOFT header
   against its Methods / Data Availability claims for sharp sample-count
   deficits or complete organism contradictions, excluding SuperSeries,
   SubSeries, multi-assay deposits, and reused public datasets.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import re
import threading
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

import numpy as np
import requests
from lxml import etree
from scipy.special import fdtr, fdtrc, ndtr, ndtri

LOG = logging.getLogger(__name__)

MODULE_NAME = "clinical_omics_v11"

V11_RULES = {
    "registry_ctgov_outcome_or_enrollment_mismatch",
    "rct_carlisle_stouffer_randomization",
    "registry_geo_sample_mismatch",
}

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "v11_registry_cache"

CTGOV_API_BASE = "https://clinicaltrials.gov/api/v2/studies/"
GEO_SOFT_URL = "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi"

# Polite pacing intervals (seconds)
CTGOV_MIN_INTERVAL = 0.35
GEO_MIN_INTERVAL = 0.45

# Carlisle Monte Carlo draws
CARLISLE_DRAWS = 16384
CARLISLE_ALPHA = 1e-4

# Shared numeric regexes
NUM_RX = r"(?:\d+(?:\.\d+)?|\.\d+)"
SIGNED_NUM_RX = r"-?\d+(?:\.\d+)?"
COUNT_RX = r"(\d{1,3}(?:,\d{3})+|\d+)"
NCT_RX = re.compile(r"(?<![A-Za-z0-9])NCT[\s:#–-]*(\d{8})(?!\d)", re.IGNORECASE)
GSE_RX = re.compile(r"(?<![A-Za-z0-9])(GSE\d{3,8})(?!\d)", re.IGNORECASE)

DASHES = str.maketrans({c: "-" for c in "−–—‐"})


def _normalize_text(text: str) -> str:
    if not text:
        return ""
    text = text.translate(DASHES).replace("\u2009", " ").replace("\u00a0", " ")
    text = re.sub(r"(?<=\d)·(?=\d)", ".", text)
    return " ".join(text.split())


def _plain(node) -> str:
    if node is None:
        return ""
    return _normalize_text("".join(node.itertext()))


def _sentences(text: str) -> list[str]:
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])|\n+", text)
    return [p.strip() for p in parts if p.strip()]


def _parse_jats(xml_bytes: bytes) -> etree._Element | None:
    try:
        root = etree.fromstring(
            xml_bytes,
            etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True),
        )
    except (etree.XMLSyntaxError, ValueError):
        return None
    if isinstance(root.tag, str) and root.tag.startswith("{"):
        for node in root.iter():
            if isinstance(node.tag, str):
                node.tag = etree.QName(node).localname
    if root.tag != "article":
        article = root.find(".//article")
        if article is None:
            return None
        root = article
    return root


# ---------------------------------------------------------------------------
# Polite, cached Registry API Client (ClinicalTrials.gov v2 & NCBI GEO SOFT)
# ---------------------------------------------------------------------------


class RegistryClient:
    """Thread-safe cached HTTP client for ClinicalTrials.gov v2 and NCBI GEO."""

    def __init__(
        self,
        cache_dir: Path | str | None = None,
        *,
        ctgov_interval: float = CTGOV_MIN_INTERVAL,
        geo_interval: float = GEO_MIN_INTERVAL,
        session: requests.Session | None = None,
        ctgov_fetcher: Callable[[str], dict | None] | None = None,
        geo_fetcher: Callable[[str], str | None] | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
        self.ctgov_interval = max(0.0, float(ctgov_interval))
        self.geo_interval = max(0.0, float(geo_interval))
        self.session = session or requests.Session()
        self.session.headers.setdefault(
            "User-Agent",
            "AuditScienceForensics/1.1 (+https://audit.science; research-audit)",
        )
        self._ctgov_fetcher = ctgov_fetcher
        self._geo_fetcher = geo_fetcher
        self.timeout = timeout
        self._lock = threading.Lock()
        self._last_request: dict[str, float] = {}

    def _pace(self, host: str, interval: float) -> None:
        if interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            last = self._last_request.get(host, 0.0)
            wait = last + interval - now
            if wait > 0:
                time.sleep(wait)
            self._last_request[host] = time.monotonic()

    def _get(
        self,
        url: str,
        *,
        host: str,
        interval: float,
        params: dict | None = None,
    ) -> requests.Response | None:
        for attempt in range(4):
            self._pace(host, interval)
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
                if resp.status_code == 404:
                    return resp
                if resp.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
                    resp.raise_for_status()
                    return resp
                retry_after = resp.headers.get("Retry-After", "")
                delay = max(
                    2.0 ** (attempt + 1),
                    float(retry_after) if retry_after.isdigit() else 0.0,
                )
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt == 3:
                    LOG.warning("Registry request failed for %s: %s", url, exc)
                    return None
                delay = 2.0 ** (attempt + 1)
            except requests.RequestException as exc:
                LOG.warning("Registry request error for %s: %s", url, exc)
                return None
            time.sleep(min(delay, 30.0))
        return None

    def fetch_ctgov(self, nct_id: str) -> dict | None:
        nct = nct_id.upper().strip()
        if not re.fullmatch(r"NCT\d{8}", nct):
            return None
        if self._ctgov_fetcher is not None:
            return self._ctgov_fetcher(nct)

        cache_path = self.cache_dir / "ctgov" / f"{nct}.json"
        if cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                return None if cached.get("_not_found") else cached
            except (OSError, json.JSONDecodeError):
                pass

        resp = self._get(
            f"{CTGOV_API_BASE}{nct}",
            host="clinicaltrials.gov",
            interval=self.ctgov_interval,
        )
        if resp is None:
            return None
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        if resp.status_code == 404:
            self._atomic_write(cache_path, json.dumps({"_not_found": True}))
            return None
        try:
            data = resp.json()
        except ValueError:
            return None
        self._atomic_write(
            cache_path, json.dumps(data, ensure_ascii=False, sort_keys=True)
        )
        return data

    def fetch_geo_soft(self, gse_id: str) -> str | None:
        gse = gse_id.upper().strip()
        if not re.fullmatch(r"GSE\d{3,8}", gse):
            return None
        if self._geo_fetcher is not None:
            return self._geo_fetcher(gse)

        cache_path = self.cache_dir / "geo" / f"{gse}.soft"
        if cache_path.is_file():
            try:
                text = cache_path.read_text(encoding="utf-8", errors="replace")
                return None if text.startswith("#NOT_FOUND") else text
            except OSError:
                pass

        resp = self._get(
            GEO_SOFT_URL,
            host="www.ncbi.nlm.nih.gov",
            interval=self.geo_interval,
            params={"acc": gse, "targ": "self", "form": "text", "view": "brief"},
        )
        if resp is None:
            return None
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        if resp.status_code == 404 or "^SERIES" not in resp.text:
            self._atomic_write(cache_path, "#NOT_FOUND\n")
            return None
        self._atomic_write(cache_path, resp.text)
        return resp.text

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)


# ---------------------------------------------------------------------------
# JATS Article Structured Extraction
# ---------------------------------------------------------------------------


def extract_article(root: etree._Element) -> dict:
    """Extract normalized text sections and metadata from a parsed JATS article."""

    def join_xpath(expr: str) -> str:
        return "\n".join(_plain(n) for n in root.xpath(expr) if _plain(n))

    def aid(key: str) -> str:
        vals = [_plain(n) for n in root.xpath(f'front/article-meta/article-id[@pub-id-type="{key}"]')]
        return vals[0] if vals else ""

    pmc = aid("pmcid") or aid("pmc") or aid("pmcaid")
    if pmc and pmc.isdigit():
        pmc = "PMC" + pmc

    sections: dict[str, list[str]] = defaultdict(list)
    data_avail_paras: list[str] = []
    reg_paras: list[str] = []

    for para in root.xpath(
        "body//p[not(ancestor::table-wrap) and not(ancestor::ref-list)]"
        "|back//ack//p|back//notes//p|back//fn-group//p|back//sec//p[not(ancestor::ref-list)]"
        "|front/article-meta/author-notes//p"
    ):
        txt = _plain(para)
        if not txt:
            continue
        heads = " ".join(_plain(x) for x in para.xpath("ancestor::sec/title"))
        sec_types = " ".join(
            str(x.get("sec-type", "")) for x in para.xpath("ancestor::sec")
        )
        note_types = " ".join(
            str(x.get("notes-type", "")) for x in para.xpath("ancestor::notes")
        )
        head_ctx = f"{heads} {sec_types} {note_types}".strip()

        if re.search(
            r"data[- ]?availab|accession|deposition|data[- ]?sharing|resource availab|"
            r"key resources|data and code|code and data|data statement|availability of data",
            head_ctx,
            re.IGNORECASE,
        ):
            data_avail_paras.append(txt)

        if re.search(
            r"trial[- ]?regist|clinical[- ]?trial|registration",
            head_ctx,
            re.IGNORECASE,
        ):
            reg_paras.append(txt)

        if re.search(
            r"\b(?:discussions?|introductions?|background|limitations?|conclusions?|references?|literature)\b",
            head_ctx,
            re.IGNORECASE,
        ) and not re.search(r"data[- ]?availab|registration|accession", head_ctx, re.IGNORECASE):
            tag = "excluded"
        elif re.search(
            r"\b(?:methods?|methodology|design|patients?|participants?|registration|ethics?|funding|"
            r"procedures?|materials?|study population|randomi[sz]\w*|interventions?|data[- ]?availab|accession)\b",
            head_ctx,
            re.IGNORECASE,
        ):
            tag = "methods"
        elif re.search(
            r"\b(?:results?|findings?|safety|efficacy|outcomes?|adverse)\b",
            head_ctx,
            re.IGNORECASE,
        ):
            tag = "results"
        else:
            tag = "other"
        sections[tag].append(txt)

    metadata = join_xpath(
        "front/article-meta/article-id"
        "|front/article-meta/funding-group"
        "|front/article-meta/custom-meta-group"
        "|front/article-meta/related-article"
        "|front/article-meta/clinical-trial-number"
        "|front/article-meta/notes"
    )
    abstract = join_xpath("front/article-meta/abstract")
    tables = join_xpath("body//table-wrap|floats-group//table-wrap")

    return {
        "pmcid": pmc,
        "doi": aid("doi").lower(),
        "pmid": aid("pmid"),
        "title": join_xpath("front/article-meta/title-group/article-title"),
        "journal": join_xpath("front/journal-meta/journal-title-group/journal-title"),
        "kind": (root.get("article-type") or "").lower(),
        "abstract": abstract,
        "metadata": metadata,
        "tables": tables,
        "data_availability": "\n".join(data_avail_paras),
        "registration_section": "\n".join(reg_paras),
        "methods": "\n".join(sections["methods"]),
        "results": "\n".join(sections["results"]),
        "other": "\n".join(sections["other"]),
        "excluded": "\n".join(sections["excluded"]),
    }


# ---------------------------------------------------------------------------
# Pillar 4A: ClinicalTrials.gov v2 Outcome / Enrollment / Switching Auditor
# ---------------------------------------------------------------------------

CTGOV_EXCLUDE_TITLE_RX = re.compile(
    r"\b(?:protocol|meta[- ]?analysis|systematic review|preprint|post[- ]?hoc|"
    r"secondary analysis|secondary report|subgroup|sub[- ]?study|ancillary|"
    r"exploratory analysis|interim|pooled analysis|baseline characteristics|"
    r"long[- ]?term follow[- ]?up|follow[- ]?up (?:of|study|analysis)|"
    r"open[- ]?label extension|extension study|subanalysis|subcohort|"
    r"rationale and design|study design|trial design|economic evaluation|"
    r"cost[- ]?effectiveness|one[- ]cent(?:er|re)|single[- ]site analysis|"
    r"subsample|correction|erratum|corrigendum|retraction|editorial|commentary|"
    r"mendelian randomi[sz]ation|biomarker analysis|pharmacokinetic|quality[- ]of[- ]life)\b",
    re.IGNORECASE,
)

CTGOV_EXCLUDE_ABSTRACT_RX = re.compile(
    r"\b(?:interim analysis|post[- ]?hoc analysis|secondary analysis|secondary report|"
    r"subgroup analysis of|subset of|sub[- ]?study|pooled analysis|systematic review|"
    r"meta[- ]?analysis|study protocol|trial protocol|exploratory analysis|"
    r"extended follow[- ]?up|follow[- ]?up analysis|open[- ]?label extension|"
    r"subsample of|site[- ]specific analysis|nested (?:prospective |observational )?cohort|"
    r"previously reported primary|primary (?:outcome|endpoint).{0,160}"
    r"(?:previously reported|reported previously|published previously)|"
    r"primary analysis will|we will (?:recruit|randomi[sz]e)|results (?:will|are expected)|"
    r"two (?:phase \d )?(?:randomi[sz]ed )?trials|pooled data from)\b",
    re.IGNORECASE,
)

CTGOV_REG_CONTEXT_RX = re.compile(
    r"clinicaltrials\.gov|regist(?:ration|ered|ry)|trial (?:number|id|identifier)|"
    r"identifier\s*[:#]?\s*NCT|study number|protocol number",
    re.IGNORECASE,
)

CTGOV_BACKGROUND_NCT_RX = re.compile(
    r"\b(?:prior|previous|earlier|another|background|original|reference|ongoing|companion|"
    r"parent|sister|completed) (?:study|trial)|"
    r"(?:study|trial).{0,90}NCT\d{8}.{0,25}(?:showed|demonstrated|reported|found|evaluated)|"
    r"(?:assumptions|data|evidence|based on results|adapted|derived) from|"
    r"similar patients|historical control|compared (?:to|with) (?:the )?NCT|"
    r"in contrast to|as previously described in",
    re.IGNORECASE,
)

PRIMARY_PHRASE_RX = re.compile(
    r"\bprimary (?:efficacy |clinical |safety |composite |study )?(?:outcome|end[- ]?point)(?: measure)?\b",
    re.IGNORECASE,
)

PV_VALUE_RX = r"([<>=≤≥]{0,2})\s*(" + NUM_RX + r")(?!\d|\.\d|[eE][+-]?\d)"

ENDPOINT_SYNONYMS = {
    "deaths": "mortality",
    "death": "mortality",
    "died": "mortality",
    "dying": "mortality",
    "fatal": "mortality",
    "hospitalisation": "hospitalization",
    "hospitalisations": "hospitalization",
    "hospitalizations": "hospitalization",
    "hospitalized": "hospitalization",
    "hospitalised": "hospitalization",
    "admissions": "hospitalization",
    "admission": "hospitalization",
    "haemoglobin": "hemoglobin",
    "a1c": "hba1c",
    "glycated": "hba1c",
    "glycosylated": "hba1c",
    "sbp": "bloodpressure",
    "dbp": "bloodpressure",
    "hypertension": "bloodpressure",
    "mi": "myocardial",
    "infarction": "myocardial",
    "pfs": "progression",
    "os": "survival",
    "dfs": "recurrence",
    "relapse": "recurrence",
    "tumour": "tumor",
    "tumours": "tumor",
    "tumors": "tumor",
    "bleeds": "bleeding",
    "haemorrhage": "bleeding",
    "hemorrhage": "bleeding",
    "infections": "infection",
    "fractures": "fracture",
    "strokes": "stroke",
    "cerebrovascular": "stroke",
    "seizures": "seizure",
    "exacerbations": "exacerbation",
    "responders": "response",
    "remissions": "remission",
}

ENDPOINT_STOPWORDS = {
    "the", "was", "were", "is", "are", "be", "been", "a", "an", "at", "in", "on",
    "of", "for", "and", "or", "by", "from", "to", "as", "with", "without", "between",
    "during", "after", "before", "over", "up", "within", "through", "until", "per",
    "day", "days", "week", "weeks", "month", "months", "year", "years", "hour", "hours",
    "primary", "secondary", "outcome", "outcomes", "endpoint", "endpoints", "end", "point",
    "measure", "measured", "measures", "number", "percentage", "percent", "proportion",
    "rate", "rates", "incidence", "cumulative", "mean", "median", "change", "changes",
    "score", "scores", "total", "overall", "all", "cause", "time", "first", "occurrence",
    "event", "events", "composite", "participants", "patients", "subjects", "individuals",
    "adults", "children", "women", "men", "defined", "assessed", "evaluated", "using",
    "baseline", "treatment", "group", "groups", "arm", "arms", "study", "trial",
}

ENDPOINT_DOMAINS = {
    "mortality", "survival", "progression", "pain", "depression", "anxiety",
    "hospitalization", "stroke", "myocardial", "remission", "recurrence",
    "fatigue", "bleeding", "fracture", "infection", "hba1c", "bloodpressure",
    "seizure", "exacerbation", "response", "cholesterol", "ldl", "weight", "bmi",
    "cognitive", "dementia", "pneumonia", "sepsis", "readmission", "disability",
    "walking", "mobility", "sleep", "insomnia", "nausea", "vomiting", "fever",
}


def _extract_nct_ids(text: str) -> set[str]:
    return {"NCT" + m for m in NCT_RX.findall(text or "")}


def extract_own_ncts(article: dict) -> tuple[set[str], bool]:
    """Return (own_ncts, has_explicit_reg_phrase) from primary-trial sections only.

    Excludes Discussion, Introduction, References, and secondary/protocol papers.
    Returns an empty set if the paper is not an eligible primary trial report or
    if multiple distinct NCTs are present (pooled/multi-trial papers).
    """
    kind = article.get("kind", "")
    if kind and kind not in (
        "research-article",
        "article",
        "brief-report",
        "clinical-trial",
        "original-article",
    ):
        return set(), False

    title = article.get("title", "")
    abstract = article.get("abstract", "")
    methods = article.get("methods", "")

    if CTGOV_EXCLUDE_TITLE_RX.search(title):
        return set(), False
    if CTGOV_EXCLUDE_ABSTRACT_RX.search(abstract):
        return set(), False
    if CTGOV_EXCLUDE_ABSTRACT_RX.search(methods[:1500]):
        return set(), False

    own: set[str] = set()
    explicit_reg = False

    # 1. Structured metadata & dedicated registration section
    for field in ("metadata", "registration_section"):
        for para in article.get(field, "").splitlines():
            found = _extract_nct_ids(para)
            if found and not CTGOV_BACKGROUND_NCT_RX.search(para):
                own.update(found)
                explicit_reg = True

    # 2. Abstract (strip Background/Introduction lead-in before Methods/Design/Results)
    for para in abstract.splitlines():
        cleaned = re.sub(
            r"^.{0,50}\b(?:Background|Introduction)\b.*?(?=\b(?:Methods|Design|Results|Trial Registration|Registration|Funding)\b)",
            "",
            para,
            flags=re.IGNORECASE,
        )
        found = _extract_nct_ids(cleaned)
        if found and not CTGOV_BACKGROUND_NCT_RX.search(cleaned):
            own.update(found)
            if CTGOV_REG_CONTEXT_RX.search(cleaned):
                explicit_reg = True

    # 3. Methods & other body paragraphs (only with explicit registration context)
    for field in ("methods", "other"):
        for para in article.get(field, "").splitlines():
            found = _extract_nct_ids(para)
            if not found:
                continue
            if CTGOV_BACKGROUND_NCT_RX.search(para):
                continue
            if CTGOV_REG_CONTEXT_RX.search(para):
                own.update(found)
                explicit_reg = True

    # Require a single unambiguous own NCT (avoid multi-trial pooled publications)
    if len(own) != 1:
        return set(), False
    return own, explicit_reg


def _parse_ctgov_date(struct: dict | None, *, require_actual: bool = False) -> date | None:
    if not isinstance(struct, dict):
        return None
    if require_actual and struct.get("type") != "ACTUAL":
        return None
    raw = str(struct.get("date", "")).strip()
    if len(raw) == 7 and re.fullmatch(r"\d{4}-\d{2}", raw):
        yr, mo = map(int, raw.split("-"))
        raw = f"{yr:04d}-{mo:02d}-{calendar.monthrange(yr, mo)[1]:02d}"
    if len(raw) == 10:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    return None


def _time_windows(text: str) -> set[tuple[int, str]]:
    matches = re.findall(
        r"\b(?:(\d+)[ -]?(day|week|month|year)s?|(day|week|month|year)\s+(\d+))\b",
        (text or "").lower(),
    )
    return {(int(a or d), b or c) for a, b, c, d in matches}


def _endpoint_terms(text: str) -> set[str]:
    norm = (text or "").lower()
    norm = re.sub(r"\bblood\s+pressure\b", "bloodpressure", norm)
    norm = re.sub(r"\boverall\s+survival\b", "survival mortality", norm)
    norm = re.sub(r"\bprogression[- ]free\s+survival\b", "progression survival", norm)
    norm = re.sub(r"\bdisease[- ]free\s+survival\b", "recurrence survival", norm)
    norm = re.sub(r"\bmyocardial\s+infarction\b", "myocardial", norm)
    tokens = set()
    for tok in re.findall(r"[a-z0-9]+", norm):
        tok = ENDPOINT_SYNONYMS.get(tok, tok)
        if len(tok) >= 2 and tok not in ENDPOINT_STOPWORDS and not tok.isdigit():
            tokens.add(tok)
    return tokens


def _p_band(op: str, value: str) -> str | None:
    try:
        p = float(value)
    except ValueError:
        return None
    if not (0.0 <= p <= 1.0):
        return None
    if (op in ("", "=", "<=", "≤") and p < 0.05) or (op == "<" and p <= 0.05):
        return "sig"
    if op in ("", "=", ">=", "≥", ">") and p >= 0.10:
        return "nonsig"
    return None


def _flow_milestone_totals(flow: dict) -> dict[str, int]:
    """Return {'STARTED': N, 'COMPLETED': M} for a clean single-period flow."""
    periods = flow.get("periods") or []
    if len(periods) != 1:
        return {}
    groups = {g["id"] for g in flow.get("groups") or [] if "id" in g}
    totals: dict[str, int] = {}
    for milestone in periods[0].get("milestones") or []:
        mtype = milestone.get("type")
        if mtype not in ("STARTED", "COMPLETED"):
            continue
        rows = milestone.get("achievements") or []
        ids = {a.get("groupId") for a in rows}
        if not rows or len(ids) != len(rows) or (groups and groups != ids):
            continue
        if all(str(a.get("numSubjects", "")).isdigit() for a in rows):
            totals[mtype] = sum(int(a["numSubjects"]) for a in rows)
    return totals


def _flow_started_by_group(flow: dict) -> dict[str, int]:
    periods = flow.get("periods") or []
    if len(periods) != 1:
        return {}
    starts = [m for m in periods[0].get("milestones") or [] if m.get("type") == "STARTED"]
    if len(starts) != 1:
        return {}
    counts = {
        a["groupId"]: int(a["numSubjects"])
        for a in starts[0].get("achievements") or []
        if str(a.get("numSubjects", "")).isdigit()
    }
    groups = flow.get("groups") or []
    if len(groups) < 2 or len(groups) != len(counts):
        return {}
    if any(g.get("id") not in counts for g in groups):
        return {}
    titles = [g.get("title", "") for g in groups]
    if len(set(titles)) != len(groups):
        return {}
    return {g["title"]: counts[g["id"]] for g in groups}


def _study_matches_paper(article: dict, study: dict, explicit_reg: bool) -> bool:
    """Confirm the CT.gov study genuinely corresponds to this paper."""
    proto = study.get("protocolSection") or {}
    pmid = article.get("pmid", "")
    refs = (proto.get("referencesModule") or {}).get("references") or []
    if pmid and any(str(r.get("pmid", "")) == pmid for r in refs):
        return True
    if explicit_reg:
        return True
    ident = proto.get("identificationModule") or {}
    conds = (proto.get("conditionsModule") or {}).get("conditions") or []
    ct_text = " ".join(
        [
            ident.get("briefTitle", ""),
            ident.get("officialTitle", ""),
            ident.get("acronym", ""),
            *conds,
        ]
    )
    paper_text = f"{article.get('title', '')} {article.get('abstract', '')}"
    ct_terms = _endpoint_terms(ct_text)
    paper_terms = _endpoint_terms(paper_text)
    return len(ct_terms & paper_terms) >= 2


def _check_ctgov_enrollment(article: dict, study: dict) -> dict | None:
    """Check >20% contradiction between CT.gov ACTUAL enrollment and paper N."""
    proto = study.get("protocolSection") or {}
    status = proto.get("statusModule") or {}
    design = proto.get("designModule") or {}
    results = study.get("resultsSection") or {}
    flow = results.get("participantFlowModule") or {}

    if status.get("overallStatus") not in ("COMPLETED", "TERMINATED"):
        return None

    enroll_info = design.get("enrollmentInfo") or {}
    actual_enroll = (
        int(enroll_info["count"])
        if enroll_info.get("type") == "ACTUAL" and str(enroll_info.get("count", "")).isdigit()
        else None
    )
    flow_totals = _flow_milestone_totals(flow)
    flow_started = flow_totals.get("STARTED")
    flow_completed = flow_totals.get("COMPLETED")

    # Collect valid CT.gov reference N values (if screened vs started differ,
    # paper must disagree with BOTH to be an indisputable contradiction).
    ctgov_refs: list[int] = []
    if actual_enroll and actual_enroll >= 10:
        ctgov_refs.append(actual_enroll)
    if flow_started and flow_started >= 10 and flow_started not in ctgov_refs:
        ctgov_refs.append(flow_started)
    if not ctgov_refs:
        return None

    # Exclude multi-phase dose-escalation / cohort / run-in / cluster / crossover designs
    # where a single paper legitimately reports one phase/stage/cohort of an umbrella trial.
    pre_assign = str(flow.get("preAssignmentDetails", ""))
    arm_names = " ".join(
        str(g.get("title", "")) for g in (flow.get("groups") or [])
    )
    if re.search(
        r"\b(?:cohort|clinician|provider|caregiver|physician|part [12ab]|phase [1i]|dose[- ]escalation)\b",
        arm_names,
        re.IGNORECASE,
    ):
        return None
    phases = design.get("phases") or []
    if "PHASE1" in phases and len(phases) >= 2:
        # Phase 1/2 combined trial often published separately by phase
        return None

    report = article.get("abstract", "") + "\n" + article.get("results", "")
    full_ctx = f"{article.get('title', '')}\n{report}\n{article.get('methods', '')[:2000]}\n{pre_assign}"
    if re.search(
        r"\b(?:cluster[- ]?random|cross[- ]?over|run[- ]?in|lead[- ]?in|umbrella trial|"
        r"platform trial|basket trial|adaptive platform|multi[- ]?stage|dose[- ]?escalation|"
        r"phase\s*(?:1/2|i/ii|1b/2))\b",
        full_ctx,
        re.IGNORECASE,
    ):
        return None

    # Primary outcome denominators in CT.gov (avoid flagging when paper reports analyzed N)
    ctgov_alt_ns: set[int] = set()
    if flow_completed:
        ctgov_alt_ns.add(flow_completed)
    for om in (results.get("outcomeMeasuresModule") or {}).get("outcomeMeasures") or []:
        if om.get("type") == "PRIMARY":
            for denom in om.get("denoms") or []:
                vals = [
                    int(c["value"])
                    for c in denom.get("counts") or []
                    if str(c.get("value", "")).isdigit()
                ]
                if vals:
                    ctgov_alt_ns.add(sum(vals))
    started_groups = _flow_started_by_group(flow)
    ctgov_alt_ns.update(started_groups.values())

    # Extract randomized / enrolled N statements from Abstract + Results
    candidates: list[tuple[int, str]] = []
    people = r"(?:participants|patients|subjects|adults|individuals|children|women|men|infants|volunteers)"
    n_patterns = [
        re.compile(
            rf"\b(?:a total of |overall,?\s+)?{COUNT_RX}\s+{people}\s+"
            rf"(?:were\s+(?:randomi[sz]ed|randomly\s+(?:assigned|allocated)|enrolled)|"
            rf"underwent\s+randomi[sz]ation)",
            re.IGNORECASE,
        ),
        re.compile(
            rf"\bwe\s+(?:randomi[sz]ed|randomly\s+(?:assigned|allocated)|enrolled)\s+"
            rf"(?:a total of\s+)?{COUNT_RX}\s+{people}\b",
            re.IGNORECASE,
        ),
    ]
    skip_sentence_rx = re.compile(
        r"\b(?:subset|subgroup|sub[- ]?cohort|site|cohort\s+[a-z0-9]|part\s+[12ab]|"
        r"phase\s+[123]|stage\s+[12]|planned|needed|target|sample size|power|will|would|"
        r"at least|among|of whom|first\s+\d+|remaining|eligible for|screened|assessed for|"
        r"excluded|completed|analy[sz]ed|evaluable|per[- ]?protocol|safety population|"
        r"biomarker|interim|extension|open[- ]?label|pilot|feasibility|"
        r"in (?:study|trial)\s+[12ab])\b",
        re.IGNORECASE,
    )

    for sent in _sentences(report):
        if skip_sentence_rx.search(sent):
            continue
        for pat in n_patterns:
            m = pat.search(sent)
            if not m:
                continue
            # Avoid "N patients were randomized to drug A and M patients to placebo"
            tail = sent[m.end() :]
            if re.search(
                r"\band\s+\d+|(?:randomi[sz]ed|assigned|allocated)\s+to\s+(?!either|one of|two|three|four|receive\s+(?:either|one))",
                tail,
                re.IGNORECASE,
            ) and not re.search(r"\bn\s*=", sent, re.IGNORECASE):
                continue
            n_val = int(m.group(1).replace(",", ""))
            if n_val >= 10:
                candidates.append((n_val, sent[:400]))
                break

    if not candidates:
        return None

    # If ANY extracted primary randomized N matches a CT.gov reference within 20%,
    # or matches CT.gov completed/analyzed denominator within 10%, do not flag.
    for n_val, _ in candidates:
        for ref in ctgov_refs:
            if abs(n_val - ref) / max(n_val, ref) <= 0.20:
                return None
        for alt in ctgov_alt_ns:
            if alt >= 10 and abs(n_val - alt) / max(n_val, alt) <= 0.10:
                return None

    # Pick the largest/most authoritative candidate (prefer abstract first)
    paper_n, quote = candidates[0]
    primary_ctgov_n = flow_started or actual_enroll
    rel_diff = abs(paper_n - primary_ctgov_n) / max(paper_n, primary_ctgov_n)
    abs_diff = abs(paper_n - primary_ctgov_n)

    # Must exceed BOTH >20% relative and >= 20 participants against ALL ctgov_refs
    if rel_diff <= 0.20 or abs_diff < 20:
        return None
    for ref in ctgov_refs:
        if abs(paper_n - ref) / max(paper_n, ref) <= 0.20 or abs(paper_n - ref) < 20:
            return None

    return {
        "subcheck": "enrollment_mismatch",
        "paper_n": paper_n,
        "ctgov_enrollment": actual_enroll,
        "ctgov_flow_started": flow_started,
        "ctgov_reference_n": primary_ctgov_n,
        "relative_diff": round(rel_diff, 4),
        "abs_diff": abs_diff,
        "quote": quote,
    }


def _event_values_by_denom(outcome: dict) -> dict[int, tuple[str, bool, str]]:
    """Map uniquely-identifying arm denominator N -> (posted_value, is_percent, group_id)."""
    denoms = outcome.get("denoms") or []
    classes = outcome.get("classes") or []
    if len(denoms) != 1 or len(classes) != 1 or len(classes[0].get("categories") or []) != 1:
        return {}
    unit = str(outcome.get("unitOfMeasure", "")).lower()
    if not re.fullmatch(
        r"(?:(?:number|percentage|percent|%) of )?(?:participants|patients|subjects|events)|%|percent|percentage",
        unit,
    ):
        return {}
    counts = denoms[0].get("counts") or []
    values: dict[int, tuple[str, bool, str]] = {}
    for item in classes[0]["categories"][0].get("measurements") or []:
        for c in counts:
            if c.get("groupId") == item.get("groupId") and str(c.get("value", "")).isdigit():
                n = int(c["value"])
                if (
                    n >= 10
                    and sum(str(d.get("value", "")) == str(n) for d in counts) == 1
                    and re.fullmatch(NUM_RX, str(item.get("value", "")))
                ):
                    values[n] = (
                        str(item["value"]),
                        "%" in unit or "percent" in unit,
                        str(c["groupId"]),
                    )
    return values


def _check_ctgov_posted_outcomes(article: dict, study: dict) -> dict | None:
    """Check posted CT.gov primary outcome results vs paper's reported primary outcome."""
    results = study.get("resultsSection") or {}
    measures = (results.get("outcomeMeasuresModule") or {}).get("outcomeMeasures") or []
    prim = [m for m in measures if m.get("type") == "PRIMARY"]
    if not prim:
        return None

    full_ctx = "\n".join(
        str(article.get(k, ""))
        for k in ("title", "abstract", "methods", "results", "other")
    )
    if re.search(
        r"\b(?:non[- ]?inferiority|co[- ]?primary|protocol amendment|amended (?:the )?primary|"
        r"changed (?:the )?primary|revised (?:the )?primary|modified (?:the )?primary|"
        r"original primary|prespecified change)\b",
        full_ctx,
        re.IGNORECASE,
    ):
        return None

    report = article.get("abstract", "") + "\n" + article.get("results", "")
    effect_rx = re.compile(
        rf"\b(hazard ratio|risk ratio|relative risk|odds ratio|mean difference|HR|RR|OR)\b"
        rf"(?:[^.;()=]{{0,45}}?)\s*[=:,]?\s*({SIGNED_NUM_RX})\s*[,;( \[]+\s*"
        rf"95(?:\.0)?\s*%\s*(?:CI|confidence interval)[,: =]*({SIGNED_NUM_RX})\s*(?:to|-|,)\s*({SIGNED_NUM_RX})",
        re.IGNORECASE,
    )
    event_rx = re.compile(rf"\b{COUNT_RX}\s*(?:of|/)\s*{COUNT_RX}\b")
    metric_norm = {
        "hazard ratio": "HR",
        "hr": "HR",
        "risk ratio": "RR",
        "relative risk": "RR",
        "rr": "RR",
        "odds ratio": "OR",
        "or": "OR",
        "mean difference": "MD",
    }

    for sent in _sentences(report):
        if not PRIMARY_PHRASE_RX.search(sent):
            continue
        if re.search(
            r"\b(?:subgroup|secondary|adjusted|post[- ]?hoc|per[- ]?protocol|sensitivity|"
            r"interaction|interim|one[- ]?sided|exploratory|milestone|landmark)\b",
            sent,
            re.IGNORECASE,
        ):
            continue

        # Match sentence to a unique CT.gov PRIMARY outcome
        matched: list[dict] = []
        sent_terms = _endpoint_terms(sent)
        sent_win = _time_windows(sent)
        for m in prim:
            m_terms = _endpoint_terms(m.get("title", ""))
            m_win = _time_windows(m.get("timeFrame", ""))
            win_ok = (not m_win) or (not sent_win) or (m_win == sent_win)
            if m_terms and (m_terms <= sent_terms or len(m_terms & sent_terms) >= 2) and win_ok:
                matched.append(m)
        if not matched and len(prim) == 1:
            m_win = _time_windows(prim[0].get("timeFrame", ""))
            if not m_win or not sent_win or m_win == sent_win:
                matched = prim
        if len(matched) != 1:
            continue

        outcome = matched[0]
        analyses = outcome.get("analyses") or []
        valid_analyses = [
            a
            for a in analyses
            if not str(a.get("nonInferiorityType", "")).startswith("NON_INFERIORITY")
            and a.get("ciNumSides") != "ONE_SIDED"
            and not a.get("pValueComment")
        ]

        # 1. P-value significance contradiction: paper p < 0.05 vs CT.gov posted p >= 0.10
        if len(valid_analyses) == 1 and len(outcome.get("groups") or []) <= 2:
            a = valid_analyses[0]
            posted_m = re.fullmatch(PV_VALUE_RX, str(a.get("pValue", "")).strip())
            pub_ps = re.findall(r"\bp(?:[ -]?value)?\s*" + PV_VALUE_RX, sent, re.IGNORECASE)
            if posted_m and len(pub_ps) == 1:
                posted_band = _p_band(*posted_m.groups())
                pub_band = _p_band(*pub_ps[0])
                if pub_band == "sig" and posted_band == "nonsig":
                    return {
                        "subcheck": "outcome_p_value_flip",
                        "outcome_title": outcome.get("title", ""),
                        "time_frame": outcome.get("timeFrame", ""),
                        "paper_p": "".join(pub_ps[0]).strip(),
                        "ctgov_p": str(a.get("pValue", "")).strip(),
                        "ctgov_analysis": {
                            k: a.get(k)
                            for k in (
                                "pValue",
                                "statisticalMethod",
                                "paramType",
                                "paramValue",
                                "ciLowerLimit",
                                "ciUpperLimit",
                            )
                            if k in a
                        },
                        "quote": sent[:500],
                    }

        # 2. Disjoint 95% CI / effect direction contradiction on matched metric
        effs = list(effect_rx.finditer(sent))
        if len(effs) == 1 and len(valid_analyses) == 1 and len(outcome.get("groups") or []) <= 2:
            a = valid_analyses[0]
            a_metric = metric_norm.get(
                str(a.get("paramType", "")).split("(")[0].strip().lower()
            )
            p_metric = metric_norm.get(effs[0].group(1).strip().lower())
            if a_metric and a_metric == p_metric and str(a.get("ciPctValue", "")) in ("95", "95.0"):
                try:
                    c_val = float(a["paramValue"])
                    c_lo = float(a["ciLowerLimit"])
                    c_hi = float(a["ciUpperLimit"])
                    p_val, p_lo, p_hi = map(float, effs[0].groups()[1:])
                except (KeyError, TypeError, ValueError):
                    c_val = c_lo = c_hi = p_val = p_lo = p_hi = None  # type: ignore[assignment]
                if (
                    c_val is not None
                    and c_lo <= c_val <= c_hi
                    and p_lo <= p_val <= p_hi
                ):
                    if a_metric == "MD":
                        inv = (-c_hi, -c_lo)
                        intervals = [(c_lo, c_hi), inv]
                    elif c_lo > 0 and p_lo > 0:
                        inv = (1.0 / c_hi, 1.0 / c_lo)
                        intervals = [(c_lo, c_hi), inv]
                    else:
                        intervals = []
                    if intervals and all(p_hi < lo or p_lo > hi for lo, hi in intervals):
                        return {
                            "subcheck": "outcome_effect_ci_contradiction",
                            "outcome_title": outcome.get("title", ""),
                            "metric": a_metric,
                            "paper_estimate": [p_val, p_lo, p_hi],
                            "ctgov_estimate": [c_val, c_lo, c_hi],
                            "quote": sent[:500],
                        }

        # 3. Direct arm event count contradiction on uniquely-identifying denominator
        events = _event_values_by_denom(outcome)
        if events:
            all_posted_counts: set[int] = set()
            for denom_n, (posted_str, is_pct, _) in events.items():
                try:
                    val_d = Decimal(posted_str)
                except InvalidOperation:
                    continue
                if is_pct:
                    all_posted_counts.add(round(float(val_d) * denom_n / 100.0))
                else:
                    all_posted_counts.add(round(float(val_d)))
            for em in event_rx.finditer(sent):
                k = int(em.group(1).replace(",", ""))
                n = int(em.group(2).replace(",", ""))
                if n not in events or k > n:
                    continue
                posted_str, is_pct, gid = events[n]
                try:
                    posted_d = Decimal(posted_str)
                except InvalidOperation:
                    continue
                if is_pct:
                    posted_k = round(float(posted_d) * n / 100.0)
                    tol = max(2, int(0.01 * n))
                else:
                    posted_k = round(float(posted_d))
                    tol = 0
                if (
                    abs(k - posted_k) > max(tol, 3)
                    and abs(k - posted_k) / max(k, posted_k, 1) > 0.15
                    and k not in all_posted_counts
                ):
                    return {
                        "subcheck": "outcome_event_count_contradiction",
                        "outcome_title": outcome.get("title", ""),
                        "group_id": gid,
                        "denominator": n,
                        "paper_events": k,
                        "ctgov_posted": posted_str,
                        "ctgov_is_percent": is_pct,
                        "ctgov_implied_events": posted_k,
                        "quote": sent[:500],
                    }

    return None


def _check_ctgov_outcome_switch(article: dict, study: dict) -> dict | None:
    """Detect retrospective primary outcome switching after study completion."""
    proto = study.get("protocolSection") or {}
    status = proto.get("statusModule") or {}
    outcomes_mod = proto.get("outcomesModule") or {}
    results_mod = (study.get("resultsSection") or {}).get("outcomeMeasuresModule") or {}

    primary_completion = _parse_ctgov_date(
        status.get("primaryCompletionDateStruct"), require_actual=True
    )
    last_update = _parse_ctgov_date(status.get("lastUpdatePostDateStruct"))
    if not (primary_completion and last_update and primary_completion < last_update):
        return None

    # Gather CT.gov primary and secondary outcome titles from protocol & results
    ct_prim_titles: list[str] = [
        m.get("measure", "")
        for m in outcomes_mod.get("primaryOutcomes") or []
        if m.get("measure")
    ]
    ct_sec_titles: list[str] = [
        m.get("measure", "")
        for m in outcomes_mod.get("secondaryOutcomes") or []
        if m.get("measure")
    ]
    for m in results_mod.get("outcomeMeasures") or []:
        if m.get("type") == "PRIMARY" and m.get("title"):
            ct_prim_titles.append(m["title"])
        elif m.get("type") == "SECONDARY" and m.get("title"):
            ct_sec_titles.append(m["title"])

    if not ct_prim_titles:
        return None

    full_ctx = "\n".join(
        str(article.get(k, ""))
        for k in ("title", "abstract", "methods", "results", "other")
    )
    if re.search(
        r"\b(?:amend(?:ment|ed)|changed (?:the )?primary|revised (?:the )?primary|"
        r"modified (?:the )?primary|protocol change|original primary|co[- ]?primary|"
        r"secondary (?:outcome|endpoint) was promoted)\b",
        full_ctx,
        re.IGNORECASE,
    ):
        return None

    ct_prim_terms = set().union(*(_endpoint_terms(t) for t in ct_prim_titles))
    if not ct_prim_terms:
        return None

    decl_rx = re.compile(
        r"\b(?:the\s+)?primary\s+(?:efficacy\s+|clinical\s+|safety\s+|study\s+)?"
        r"(?:outcome|end[- ]?point)(?:\s+measure)?\s+(?:was|is|:|consisted of|defined as)\s+([^.;]{8,220})",
        re.IGNORECASE,
    )
    non_def_predicate_rx = re.compile(
        r"^(?:restricted|limited|assessed|evaluated|analy[sz]ed|measured|compared|tested|"
        r"met|not|reached|achieved|confirmed|reported|powered|calculated|determined|performed|"
        r"collected|adjudicated|reviewed|similar|significantly|higher|lower|greater|reduced|"
        r"improved|unchanged|observed|monitored|examined|chosen|selected|based|maintained|"
        r"consistent|available|missing|censored|summarized|estimated|prespecified|specified|"
        r"changed|modified|revised|amended|updated)\b",
        re.IGNORECASE,
    )
    subordinate_split_rx = re.compile(
        r",?\s*\b(?:because|whereas|although|since|however|while|which|compared with|in contrast)\b",
        re.IGNORECASE,
    )

    search_text = article.get("abstract", "") + "\n" + article.get("methods", "")[:4000]
    candidates: list[tuple[str, set[str], str]] = []
    for sent in _sentences(search_text):
        if re.search(
            r"\b(?:secondary|subgroup|exploratory|post[- ]?hoc|co[- ]?primary|safety)\b",
            sent,
            re.IGNORECASE,
        ):
            continue
        m = decl_rx.search(sent)
        if not m:
            continue
        raw_clause = m.group(1).strip()
        if non_def_predicate_rx.search(raw_clause):
            continue
        declared_clause = subordinate_split_rx.split(raw_clause, maxsplit=1)[0].strip()
        declared_terms = _endpoint_terms(declared_clause)
        if len(declared_terms) < 2:
            continue
        # If ANY genuine primary-endpoint definition in the paper matches CT.gov's primary
        # outcomes, there is no undocumented primary outcome switch.
        if declared_terms & ct_prim_terms:
            return None
        candidates.append((declared_clause, declared_terms, sent))

    for declared_clause, declared_terms, sent in candidates:
        # Check if paper's declared primary matches a CT.gov SECONDARY outcome
        matched_secondary = [
            t
            for t in ct_sec_titles
            if (sec_terms := _endpoint_terms(t))
            and (sec_terms <= declared_terms or len(sec_terms & declared_terms) >= 2)
        ]

        # Or distinct domain contradiction with zero lexical overlap
        declared_domains = declared_terms & ENDPOINT_DOMAINS
        ct_prim_domains = ct_prim_terms & ENDPOINT_DOMAINS
        distinct_domain = (
            bool(declared_domains)
            and bool(ct_prim_domains)
            and not (declared_domains & ct_prim_domains)
        )

        if matched_secondary or distinct_domain:
            return {
                "subcheck": "retrospective_primary_outcome_switch",
                "declared_primary": declared_clause[:240],
                "ctgov_primary_outcomes": list(dict.fromkeys(ct_prim_titles))[:5],
                "matched_ctgov_secondary": list(dict.fromkeys(matched_secondary))[:5],
                "primary_completion_date": primary_completion.isoformat(),
                "last_update_post_date": last_update.isoformat(),
                "quote": sent[:500],
            }

    return None


def scan_ctgov(
    article: dict,
    client: RegistryClient,
    *,
    asset: str = "article.xml",
) -> list[dict]:
    """Run ClinicalTrials.gov v2 registry cross-checks on a parsed JATS article."""
    own_ncts, explicit_reg = extract_own_ncts(article)
    if not own_ncts:
        return []
    nct = next(iter(own_ncts))
    study = client.fetch_ctgov(nct)
    if not study or "protocolSection" not in study:
        return []
    if not _study_matches_paper(article, study, explicit_reg):
        return []

    proto = study["protocolSection"]
    design = proto.get("designModule") or {}
    if design.get("studyType") != "INTERVENTIONAL":
        return []

    findings: list[dict] = []
    for check_fn in (
        _check_ctgov_enrollment,
        _check_ctgov_posted_outcomes,
        _check_ctgov_outcome_switch,
    ):
        res = check_fn(article, study)
        if res:
            findings.append(res)

    if not findings:
        return []

    subchecks = [f["subcheck"] for f in findings]
    primary_sub = findings[0]
    if primary_sub["subcheck"] == "enrollment_mismatch":
        summary = (
            f"ClinicalTrials.gov ({nct}) ACTUAL enrollment ({primary_sub['ctgov_reference_n']}) "
            f"contradicts paper randomized N ({primary_sub['paper_n']}, "
            f"{primary_sub['relative_diff']*100:.1f}% difference)"
        )
        score = 0.94
    elif primary_sub["subcheck"] == "outcome_p_value_flip":
        summary = (
            f"ClinicalTrials.gov ({nct}) posted primary outcome p={primary_sub['ctgov_p']} "
            f"(non-significant) contradicts published primary p={primary_sub['paper_p']}"
        )
        score = 0.97
    elif primary_sub["subcheck"] == "outcome_effect_ci_contradiction":
        summary = (
            f"ClinicalTrials.gov ({nct}) posted primary {primary_sub['metric']} 95% CI "
            f"contradicts published estimate"
        )
        score = 0.96
    elif primary_sub["subcheck"] == "outcome_event_count_contradiction":
        summary = (
            f"ClinicalTrials.gov ({nct}) posted primary outcome event count "
            f"({primary_sub['ctgov_posted']}) contradicts paper ({primary_sub['paper_events']}/{primary_sub['denominator']})"
        )
        score = 0.96
    else:
        summary = (
            f"ClinicalTrials.gov ({nct}) registered primary outcome differs from paper's "
            f"declared primary endpoint after completion ({primary_sub['primary_completion_date']})"
        )
        score = 0.93

    evidence = {
        "nct_id": nct,
        "ctgov_url": f"https://clinicaltrials.gov/study/{nct}",
        "ctgov_title": (proto.get("identificationModule") or {}).get("briefTitle", ""),
        "ctgov_status": (proto.get("statusModule") or {}).get("overallStatus", ""),
        "subchecks": subchecks,
        "details": findings,
    }
    return [
        {
            "rule": "registry_ctgov_outcome_or_enrollment_mismatch",
            "module": MODULE_NAME,
            "asset": asset,
            "score": score,
            "summary": summary,
            "evidence": evidence,
        }
    ]


# ---------------------------------------------------------------------------
# Pillar 4B: RCT Carlisle-Stouffer Baseline Table 1 Randomization Auditor
# ---------------------------------------------------------------------------

RCT_ALLOC_RX = re.compile(
    r"\b(?:random(?:ly|i[sz]ed)\s+(?:(?:in|a|an|equal|ratio|were|then|either|centrally|"
    r"electronically|1:1|1:1:1)\s+){0,5}(?:to|into|allocated|assigned|divided|distributed into|"
    r"split into|grouped into)\b|"
    r"random\s+(?:allocation|assignment|sequence)|"
    r"randomi[sz]ation\s+(?:was|sequence|list|schedule|procedure|scheme|code)|"
    r"random\s+number\s+(?:table|generator))",
    re.IGNORECASE,
)

RCT_NON_PARALLEL_INTRO_RX = re.compile(
    r"\b(?:observational(?:\s+(?:study|analysis|cohort))?|retrospective|case[- ]?control|"
    r"non[- ]?randomi[sz]ed|prospective cohort|cohort study|cross[- ]?sectional|"
    r"propensity[- ]?score|mendelian randomi[sz]ation|protocol (?:for|of)|study protocol|"
    r"trial protocol|systematic review|meta[- ]?analysis|secondary analysis|post[- ]?hoc|"
    r"subgroup analysis|pooled analysis|single[- ]?arm|stepped[- ]?wedge|cross[- ]?over|"
    r"cluster[- ]?randomi[sz]ed|split[- ]?mouth|within[- ]?subject|within[- ]?patient|"
    r"matched[- ]?pair|in mice|in rats|preclinical|experimental animals)\b",
    re.IGNORECASE,
)

RCT_NON_PARALLEL_BODY_RX = re.compile(
    r"\b(?:cross[- ]?over\s+(?:trial|design|study|random)|"
    r"(?:randomi[sz]ed|period|way|blind|a)\s+cross[- ]?over|"
    r"cluster[- ]?randomi[sz]|randomi[sz]ed\s+(?:by cluster|at the cluster)|"
    r"stepped[- ]?wedge|split[- ]?mouth|within[- ]?subject\s+design|"
    r"single[- ]?arm\s+(?:trial|study)|propensity[- ]?score|"
    r"case[- ]?control\s+study|non[- ]?randomi[sz]ed\s+(?:study|trial|cohort)|"
    r"(?:hospitals|schools|clinics|practices|wards|villages|communities)\s+were\s+(?:randomly\s+)?(?:assigned|allocated|randomi[sz]ed)|"
    r"(?:rodents|mice|rats|pigs|swine|rabbits|dogs|animals|cell lines)\s+(?:were\s+)?(?:then\s+)?random)\b",
    re.IGNORECASE,
)

RCT_GUARD_PATTERNS = [
    (
        "stratification",
        re.compile(
            r"\bstrata\b|stratified\s+by\s+(?:age|sex|gender|weight|bmi|blood pressure|site|center|centre|stage|score|baseline)|"
            r"stratif(?:ied|ication|ying).{0,70}(?:random|allocat|assign|block)|"
            r"(?:random|allocat|assign).{0,100}stratif|"
            r"(?:patients|participants|subjects|women|children)\s+were\s+(?:first\s+)?stratified",
            re.IGNORECASE,
        ),
    ),
    (
        "minimization",
        re.compile(
            r"minimi[sz]ation|minimi[sz]ed\s+randomi[sz]|minimi[sz]ing\s+imbalance|"
            r"balanced\s+for\s+(?:age|sex|gender|baseline|bmi|site|center|centre)|"
            r"covariate[- ]?adaptive|dynamic\s+allocation|pocock\s+and\s+simon",
            re.IGNORECASE,
        ),
    ),
    (
        "matching",
        re.compile(
            r"\bmatched\s+(?:groups?|design|subjects|patients|participants|controls?)|"
            r"matched[- ]?pair|pair[- ]?match|"
            r"(?:age|sex|gender|score|frequency|propensity)[- ,/]+matched|"
            r"matched\s+(?:on|by|for|according|with respect)|"
            r"matching\s+(?:on|by|for|algorithm|procedure)|matched\s+random",
            re.IGNORECASE,
        ),
    ),
]

CARLISLE_CLUSTERS = {
    "size": r"height|weight|bmi|body mass|bsa|body surface area|waist|hip circumference",
    "pressure": r"sbp|dbp|mbp|map|pp|(?:systolic|diastolic|arterial|pulse|blood)\s+pressure|systolic|diastolic|bp",
    "cholesterol": r"tc|ldl|hdl|non[- ]?hdl|cholesterol|ldlc|hdlc",
    "blood": r"hb|hgb|hct|rbc|hemoglobin|haemoglobin|h[ae]+matocrit|red blood cells?",
    "renal": r"cr|creatinine|egfr|gfr|scr|glomerular filtration rate",
    "hepatic": r"ast|alt|aspartate aminotransferase|alanine aminotransferase|sgot|sgpt",
    "bilirubin": r"bilirubin|tbil|dbil|bil[ -]?[td]",
    "glycemia": r"hba1c|a1c|fbg|fbs|fpg|glucose|glycated h[ae]+moglobin|blood sugar",
    "age": r"age|aged",
}

MEAN_PAIR_RX = re.compile(rf"({SIGNED_NUM_RX})\s*(±|\+/-|\+-|\()\s*({NUM_RX})\s*(%?)\s*(\)?)")
SD_CTX_RX = re.compile(r"\bsd\b|standard deviation|mean\s*[±(]\s*sd|mean\s+std", re.IGNORECASE)
SE_CTX_RX = re.compile(
    r"standard\s+error|\bsem\b|\bs\.e\.m?\.?\b|\bse\b|mean[s]?\s*[±(]\s*se\b",
    re.IGNORECASE,
)


def _table_grid(table_el: etree._Element) -> tuple[list[list[str]], int]:
    """Expand JATS rowspan/colspan into a clean 2D text grid + header row count."""
    cells: dict[tuple[int, int], str] = {}
    head = 0
    rows = table_el.findall(".//tr")
    for i, row in enumerate(rows):
        col = 0
        parent = row.getparent()
        if (parent is not None and parent.tag == "thead") or (
            i == head and len(row) > 0 and all(x.tag == "th" for x in row)
        ):
            head = i + 1
        for x in row:
            if x.tag not in ("th", "td"):
                continue
            while (i, col) in cells:
                col += 1
            try:
                h = int(x.get("rowspan", "1"))
                w = int(x.get("colspan", "1"))
            except ValueError:
                return [], 0
            if not (1 <= w <= 64 and 1 <= h <= len(rows) and col + w <= 128):
                return [], 0
            # Keep stacked <p> or <break/> separated so two values don't glue together
            parts = []
            for seg in x.itertext():
                parts.append(seg)
            value = _plain(x) if w == 1 or i < head or col == 0 else ""
            for y in range(i, i + h):
                for z in range(col, col + w):
                    if (y, z) in cells:
                        return [], 0
                    cells[y, z] = value if i < head or (y == i and z == col) else ""
            col += w
    ncols = max((z + 1 for _, z in cells), default=0)
    if ncols < 3 or any((i, z) not in cells for i in range(head) for z in range(ncols)):
        return [], 0
    return [[cells.get((i, z), "") for z in range(ncols)] for i in range(len(rows))], head


def _parse_arm_n(header_cell: str) -> int | None:
    s = header_cell.lower().replace(",", "")
    if re.search(
        r"\b(?:overall|total|sum|all|entire|pooled|combined|missing|change|difference|p[- ]?value)\b",
        s,
    ):
        return None
    if len(re.findall(r"\bn\s*[=:：]\s*\d+", s)) > 1:
        return None
    m = re.search(r"\bn\s*[=:：]\s*(\d+)|\((\d+)\s*(?:patients|participants|subjects)?\)", s)
    if not m:
        return None
    val = int(m.group(1) or m.group(2))
    return val if val >= 5 else None


def _ulp(num_str: str) -> float:
    return 10.0 ** (-len(num_str.partition(".")[2]))


def _parse_continuous_cell(cell: str) -> tuple[str, str, str] | None:
    """Parse 'mean ± SD' or 'mean (SD)' returning (op_kind, mean_str, sd_str)."""
    cleaned = _normalize_text(cell).strip(" *†‡§¶#`")
    m = MEAN_PAIR_RX.fullmatch(cleaned)
    if not m:
        return None
    mean_s, op, sd_s, pct, close = m.groups()
    if pct:
        return None
    if (op == "(") != bool(close):
        return None
    if op == "(":
        return ("paren", mean_s, sd_s)
    return ("pm", mean_s, sd_s)


def _var_cluster(label: str) -> str:
    low = label.lower()
    for key, pat in CARLISLE_CLUSTERS.items():
        if re.search(r"\b(?:" + pat + r")\b", low):
            return key
    return re.sub(r"\W+", " ", low.split("(")[0]).strip()


def _carlisle_variable_p(
    parsed_cells: list[tuple[str, str, str]],
    ns: list[int],
    rng: np.random.Generator,
    draws: int = CARLISLE_DRAWS,
) -> dict:
    """Monte Carlo rounding-integrated two-sample Student t / ANOVA F p-value."""
    center = np.array([[float(m), float(s)] for _, m, s in parsed_cells], dtype=float)
    widths = np.array([[_ulp(m), _ulp(s)] for _, m, s in parsed_cells], dtype=float)
    samples = center + widths * rng.uniform(-0.5, 0.5, (draws, len(ns), 2))
    means = samples[:, :, 0]
    sds = np.maximum(samples[:, :, 1], 1e-9)
    variances = sds ** 2
    n_arr = np.array(ns, dtype=float)
    total_n = float(n_arr.sum())
    df1 = len(ns) - 1
    df2 = int(total_n) - len(ns)

    grand = np.sum(means * n_arr, axis=1) / total_n
    ss_between = np.sum(n_arr * (means - grand[:, None]) ** 2, axis=1)
    ss_within = np.sum((n_arr - 1.0) * variances, axis=1)
    # Note: for k == 2, F = t^2 with df1 = 1, df2 = n1 + n2 - 2,
    # so fdtrc(1, df2, F) is exact two-sided two-sample Student t-test p-value!
    f_stat = (ss_between / df1) / np.maximum(ss_within / df2, 1e-30)
    p_draws = fdtrc(df1, df2, f_stat)

    # Point-estimate statistic (no rounding jitter)
    c_means = center[:, 0]
    c_vars = np.maximum(center[:, 1], 1e-9) ** 2
    c_grand = float(np.sum(c_means * n_arr) / total_n)
    c_ss_b = float(np.sum(n_arr * (c_means - c_grand) ** 2))
    c_ss_w = float(np.sum((n_arr - 1.0) * c_vars))
    c_f = (c_ss_b / df1) / max(c_ss_w / df2, 1e-30)
    p_point = float(fdtrc(df1, df2, c_f))

    out = {
        "p_mc": float(p_draws.mean()),
        "mcse": float(p_draws.std() / np.sqrt(draws)),
        "p_point": p_point,
    }
    if len(ns) == 2:
        t_point = float(np.sqrt(c_f)) * (1.0 if c_means[0] >= c_means[1] else -1.0)
        d1, d2 = ns[0] - 1, ns[1] - 1
        var_ratio = variances[:, 0] / np.maximum(variances[:, 1], 1e-30)
        p_var = 2.0 * np.minimum(fdtr(d1, d2, var_ratio), fdtrc(d1, d2, var_ratio))
        out["t_point"] = round(t_point, 4)
        out["p_var_mc"] = float(p_var.mean())
    return out


def _stouffer_combine(ps: list[float]) -> dict:
    clipped = np.clip(np.asarray(ps, dtype=float), 1e-300, np.nextafter(1.0, 0.0))
    zs = ndtri(clipped)
    z = float(zs.sum() / np.sqrt(len(ps)))
    p_lower = float(ndtr(z))
    p_upper = float(ndtr(-z))
    return {
        "k": len(ps),
        "z": round(z, 5),
        "p_stouffer": p_lower,
        "p_upper": p_upper,
        "p_two_sided": float(2.0 * ndtr(-abs(z))),
    }


def _check_rct_eligibility(article: dict) -> tuple[bool, list[str]]:
    """Verify genuine parallel-arm human RCT with no stratification/matching/SE guards."""
    kind = article.get("kind", "")
    if kind and kind not in (
        "research-article",
        "article",
        "brief-report",
        "clinical-trial",
        "original-article",
    ):
        return False, ["article_type"]

    title = article.get("title", "")
    abstract = article.get("abstract", "")
    methods = article.get("methods", "")
    body = methods or (article.get("results", "") + " " + article.get("other", ""))
    intro = f"{title} {abstract}"
    report = f"{intro} {body}"

    # Must explicitly state randomized/randomised in title or abstract
    if not re.search(r"\brandomi[sz](?:ed|ing|ation)\b", intro, re.IGNORECASE):
        return False, ["not_randomized_in_title_or_abstract"]

    reasons: list[str] = []
    if RCT_NON_PARALLEL_INTRO_RX.search(intro):
        reasons.append("non_parallel_or_observational_intro")
    if RCT_NON_PARALLEL_BODY_RX.search(report):
        reasons.append("incompatible_design_body")
    if not RCT_ALLOC_RX.search(report):
        reasons.append("allocation_unclear")
    if not re.search(
        r"\b(?:groups?|arms?|placebo|control\s+group|parallel|versus|vs\.?|1\s*:\s*1)\b",
        report,
        re.IGNORECASE,
    ):
        reasons.append("arms_unclear")
    if not re.search(
        r"\b(?:patients?|participants?|volunteers?|subjects?|children|adults|women|men|infants|neonates)\b",
        report,
        re.IGNORECASE,
    ):
        reasons.append("human_unclear")

    # Exclude stratification, minimization, matching, and global SE reporting
    for guard_name, rx in RCT_GUARD_PATTERNS:
        if rx.search(report):
            reasons.append(f"guard_{guard_name}")
    if re.search(
        r"mean[s]?\s*(?:±|\+/-|\band\b|\()\s*(?:standard error|\bsem\b|\bse\b)",
        body,
        re.IGNORECASE,
    ):
        reasons.append("guard_se_not_sd")

    return len(reasons) == 0, reasons


def _audit_baseline_table(table_dict: dict) -> dict | None:
    """Run Carlisle-Stouffer continuous baseline test on a single JATS Table 1."""
    rows = table_dict["rows"]
    head = table_dict["head"] or 1
    if not rows or head >= len(rows):
        return None

    caption = table_dict["caption"]
    foot = table_dict["foot"]
    label = table_dict["label"]

    # Must look like a baseline/Table 1 table, NOT an outcomes/follow-up/subgroup table
    if re.search(
        r"\b(?:cohorts?|change|changes|quartiles?|tertiles?|quintiles?|response\s+rates?|"
        r"outcomes?|end\s+of\s+treatment|between\s+baseline|after|response\s+to|subgroups?|"
        r"by\s+(?:age|sex|gender)|complications?|adverse\s+events?|efficacy|safety\s+outcomes?|"
        r"at\s+follow|by\s+treatment\s+response|pharmacokinetic|\bpk\b|analytic\s+sample)\b",
        caption,
        re.IGNORECASE,
    ):
        return None

    is_baseline_caption = bool(
        re.search(
            r"baseline|demograph|initial\s+characteristics|preoperative\s+characteristics|"
            r"pretreatment|pre[- ]?intervention|before\s+treatment|characteristics\s+of",
            caption,
            re.IGNORECASE,
        )
    )
    is_table_1 = bool(re.search(r"\btable\s*1\b", label, re.IGNORECASE)) or table_dict["index"] == 1
    if not is_baseline_caption and not (is_table_1 and not caption):
        return None

    heads = [" ".join(dict.fromkeys(c for c in col if c)).strip() for col in zip(*rows[:head])]
    arm_cols = [i for i, h in enumerate(heads) if i > 0 and _parse_arm_n(h) is not None]
    if len(arm_cols) < 2:
        return None
    arm_names = [heads[i] for i in arm_cols]
    if len(set(arm_names)) != len(arm_names):
        return None
    ns = [_parse_arm_n(heads[i]) for i in arm_cols]
    assert all(n is not None for n in ns)
    ns_int: list[int] = [int(n) for n in ns if n is not None]

    # Reject if a p-value column sits between arm columns (separate analyses)
    if any(
        re.fullmatch(r"p(?:[- ]?value)?[*.]?", heads[c], re.IGNORECASE)
        for c in range(arm_cols[0], arm_cols[-1])
    ):
        return None

    # Reject extreme arm-size imbalance in 3+ arm tables (often Total + arms)
    if len(ns_int) > 2 and (
        max(ns_int) >= 5 * min(ns_int) or any(sum(ns_int) - n == n for n in ns_int)
    ):
        return None

    # Reject non-randomized column splits
    joined_arms = " ".join(arm_names)
    if re.search(
        r"\b(?:men|women|male|female|train|test|validation|derivation|cohort|quartile|tertile|"
        r"quintile|after|post|end\s+of\s+treatment|\d+\s+(?:weeks?|months?|years?)|healthy|"
        r"non[- ]?responders?|responders?|survivors?|non[- ]?survivors?|unmatched|matched|"
        r"cases?|controls?\s+without|patients\s+with|groups?\s+with|week\s+\d|month\s+\d|"
        r"follow[- ]?up|extension|ole|part\s+[ab])\b|[≤≥<>]",
        joined_arms,
        re.IGNORECASE,
    ):
        return None

    table_ctx = f"{caption} {' '.join(heads)} {foot}"
    if SE_CTX_RX.search(table_ctx):
        return None
    table_declares_sd = bool(SD_CTX_RX.search(table_ctx))
    table_has_median = bool(re.search(r"\b(?:median|iqr|interquartile)\b", table_ctx, re.IGNORECASE))
    # Lancet-style tables declare "mean (SD), or median (IQR)" where median/IQR cells
    # print two-number ranges like "55 (42-68)" or "55 (42, 68)", making single-number
    # "(x)" cells unambiguously SD.
    table_has_range_iqr = any(
        re.search(rf"{SIGNED_NUM_RX}\s*\(\s*{SIGNED_NUM_RX}\s*(?:-|to|,|;)\s*{SIGNED_NUM_RX}\s*\)", c)
        for r in rows[head:]
        for c in (r[col] for col in arm_cols)
    )

    rng = np.random.default_rng(202611)
    used_clusters: set[str] = set()
    used_tuples: set[tuple[str, ...]] = set()
    section_hdr = ""
    variables: list[dict] = []

    for r_idx, cells in enumerate(rows[head:], start=head + 1):
        stub = " ".join(c for c in cells[: min(arm_cols)] if c and not _parse_continuous_cell(c)).strip()
        if stub and not any(cells[c].strip() for c in arm_cols):
            section_hdr = stub
            continue
        if not stub:
            continue
        # NEJM-style tables place the variable name in a header row ("Age - yr")
        # and use a generic stub ("Mean" or "Mean ± SD") on the data row below.
        if (
            section_hdr
            and re.fullmatch(r"mean(?:\s*(?:±|\+/-|\()\s*sd\)?)?", stub, re.IGNORECASE)
        ):
            eff_label = f"{section_hdr} ({stub})"
            cluster_source = section_hdr
        else:
            eff_label = stub
            cluster_source = stub
        if re.search(
            r"\b(?:median|iqr|interquartile|range|total|change|difference|after|postoperative|"
            r"extubation|anesthesia\s+time|operation\s+time|duration\s+of\s+(?:anesthesia|surgery)|"
            r"intraoperative|dose|outcomes?|response|adverse|follow[- ]?up|p[- ]?value|sem|se)\b",
            eff_label,
            re.IGNORECASE,
        ):
            continue

        row_ctx = f"{eff_label} {section_hdr}"
        if SE_CTX_RX.search(row_ctx):
            continue
        if re.search(r"%|n\s*\(%\)|\bmedian\b|\biqr\b|\brange\b", eff_label, re.IGNORECASE):
            continue

        raw_vals = [cells[c].strip() for c in arm_cols]
        parsed = [_parse_continuous_cell(v) for v in raw_vals]
        if any(p is None for p in parsed):
            continue
        parsed_ok: list[tuple[str, str, str]] = [p for p in parsed if p is not None]
        kinds = {p[0] for p in parsed_ok}
        if len(kinds) != 1:
            continue
        kind = next(iter(kinds))

        if kind == "paren":
            # 'mean (SD)' only accepted when SD is explicitly stated AND NOT ambiguous with single-number IQR or count(%)
            row_declares_sd = bool(SD_CTX_RX.search(row_ctx))
            sd_unambiguous = table_declares_sd and (not table_has_median or table_has_range_iqr)
            if not (row_declares_sd or sd_unambiguous):
                continue
            # Reject n (%) masquerading as a (b)
            if all(p[1].isdigit() for p in parsed_ok):
                if all(
                    int(p[1]) <= n
                    and abs(100.0 * int(p[1]) / n - float(p[2])) <= _ulp(p[2]) * 0.5 + 1.0
                    for p, n in zip(parsed_ok, ns_int)
                ):
                    continue

        # Validate positive SDs
        sds = [float(p[2]) for p in parsed_ok]
        means = [float(p[1]) for p in parsed_ok]
        if any(sd <= 0.0 for sd in sds):
            continue
        # Nonnegative clinical measurements cannot have absurd SD > sqrt(n)*mean
        if re.search(
            r"\b(?:age|height|weight|bmi|sbp|dbp|creatinine|glucose|bilirubin|cholesterol)\b",
            eff_label,
            re.IGNORECASE,
        ) and any(
            sd - _ulp(p[2]) / 2.0 > np.sqrt(n) * (abs(m) + _ulp(p[1]) / 2.0)
            for p, m, sd, n in zip(parsed_ok, means, sds, ns_int)
        ):
            continue

        cl = _var_cluster(cluster_source)
        if not cl or cl in used_clusters or tuple(raw_vals) in used_tuples:
            continue
        used_clusters.add(cl)
        used_tuples.add(tuple(raw_vals))

        stat = _carlisle_variable_p(parsed_ok, ns_int, rng)
        variables.append(
            {
                "row": r_idx,
                "label": eff_label[:120],
                "cluster": cl,
                "values": raw_vals,
                "p_mc": round(stat["p_mc"], 6),
                "p_point": round(stat["p_point"], 6),
                "mcse": round(stat["mcse"], 6),
            }
        )

    if len(variables) < 6:
        return None

    # Anti-SE heuristic guard: if >60% of nonnegative clinical variables have
    # implausibly tiny CV (SD / |mean| < 0.025) when n >= 25, table likely prints SEM.
    if min(ns_int) >= 25:
        tiny_cv = 0
        checked_cv = 0
        for v in variables:
            parsed_v = [_parse_continuous_cell(val) for val in v["values"]]
            if all(p is not None and abs(float(p[1])) > 1.0 for p in parsed_v):
                checked_cv += 1
                cvs = [float(p[2]) / abs(float(p[1])) for p in parsed_v if p is not None]
                if max(cvs) < 0.025:
                    tiny_cv += 1
        if checked_cv >= 4 and tiny_cv / checked_cv >= 0.60:
            return None

    ps = [v["p_mc"] for v in variables]
    stouffer = _stouffer_combine(ps)

    direction = None
    if stouffer["p_stouffer"] < CARLISLE_ALPHA:
        # Impossibly imbalanced: require multi-variable confirmation so a single
        # typo/skewed variable cannot trigger a false positive.
        loo_ps = [
            _stouffer_combine(ps[:i] + ps[i + 1 :])["p_stouffer"] for i in range(len(ps))
        ]
        n_sig = sum(1 for p in ps if p < 0.01)
        if max(loo_ps) < 0.01 and n_sig >= 2:
            direction = "impossibly_imbalanced"
    elif stouffer["p_upper"] < CARLISLE_ALPHA:
        # Impossibly similar (p_stouffer > 1 - 1e-4)
        # Verify Monte Carlo rounding uncertainty keeps upper tail below alpha
        conservative_ps = [max(1e-300, v["p_mc"] - 2.0 * v["mcse"]) for v in variables]
        if _stouffer_combine(conservative_ps)["p_upper"] < 5e-4:
            direction = "impossibly_similar"

    if not direction:
        return None

    return {
        "direction": direction,
        "table_label": label or f"Table {table_dict['index']}",
        "caption": caption[:300],
        "arms": arm_names,
        "arm_ns": ns_int,
        "n_variables": len(variables),
        "stouffer": stouffer,
        "variables": variables,
    }


def scan_carlisle(
    root: etree._Element,
    article: dict,
    *,
    asset: str = "article.xml",
) -> list[dict]:
    """Run Carlisle-Stouffer baseline randomization audit on a parsed JATS RCT."""
    eligible, _ = _check_rct_eligibility(article)
    if not eligible:
        return []

    hits: list[dict] = []
    for idx, wrap in enumerate(root.findall(".//table-wrap"), start=1):
        for tbl in wrap.findall(".//table"):
            grid_rows, head = _table_grid(tbl)
            if not grid_rows:
                continue
            res = _audit_baseline_table(
                {
                    "index": idx,
                    "label": _plain(wrap.find("label")),
                    "caption": _plain(wrap.find("caption")),
                    "foot": _plain(wrap.find("table-wrap-foot")),
                    "rows": grid_rows,
                    "head": head,
                }
            )
            if not res:
                continue
            st = res["stouffer"]
            tail_desc = (
                f"impossibly similar (p_stouffer={st['p_stouffer']:.6f}, Z=+{abs(st['z']):.2f})"
                if res["direction"] == "impossibly_similar"
                else f"impossibly imbalanced (p_stouffer={st['p_stouffer']:.2e}, Z={st['z']:.2f})"
            )
            summary = (
                f"RCT baseline {res['table_label']} ({res['n_variables']} continuous variables, "
                f"arms n={res['arm_ns']}) is {tail_desc}"
            )
            hits.append(
                {
                    "rule": "rct_carlisle_stouffer_randomization",
                    "module": MODULE_NAME,
                    "asset": asset,
                    "score": 0.95,
                    "summary": summary,
                    "evidence": res,
                }
            )
    return hits


# ---------------------------------------------------------------------------
# Pillar 4C: NCBI GEO (GSE) Metadata Cross-Check Auditor
# ---------------------------------------------------------------------------

GEO_DEPOSIT_RX = re.compile(
    r"\b(?:deposited|submitted|uploaded|archived|released|stored)\b|"
    r"\b(?:data|sequences?|raw\s+data|rna[- ]?seq|microarray|expression\s+data)\s+"
    r"(?:are|is|have\s+been|were)\s+(?:available|accessible|deposited|submitted)|"
    r"\baccession\s+(?:number|code|id)s?\b|"
    r"\bunder\s+(?:the\s+)?(?:geo\s+)?accession\b|"
    r"\b(?:gene expression omnibus|geo)\s+(?:database\s+)?(?:under|with|at|accession|:)\b",
    re.IGNORECASE,
)

GEO_REUSE_RX = re.compile(
    r"\b(?:downloaded\s+from|obtained\s+from|retrieved\s+from|acquired\s+from|"
    r"collected\s+from|extracted\s+from|sourced\s+from|curated\s+from|"
    r"publicly\s+available\s+dataset|previously\s+published|published\s+dataset|"
    r"validation\s+cohort|external\s+(?:cohort|dataset|validation)|"
    r"independent\s+(?:cohort|dataset|validation)|re[- ]?analy[sz]ed|"
    r"from\s+a\s+previous\s+study|from\s+another\s+study|reference\s+dataset|"
    r"\btcga\b|\bgtex\b|\bencode\b|for\s+comparison\s+with)\b",
    re.IGNORECASE,
)

SPECIES_PATTERNS: dict[str, re.Pattern[str]] = {
    "human": re.compile(
        r"\b(?:homo\s+sapiens|humans?|patients?|clinical\s+(?:samples?|specimens?|cohorts?|tumors?|biopsies)|"
        r"donors?|subjects?|volunteers?|pbmcs?|hela|hek293|hek-?293|jurkat|k562|a549|mcf-?7|hepg2|u2os|thp-?1|ipscs?)\b",
        re.IGNORECASE,
    ),
    "mouse": re.compile(
        r"\b(?:mus\s+musculus|mice|mouse|murine|c57bl|balb/c|fvb|cd-?1\s+mice|nih3t3|raw264|3t3-?l1|b16|mc38|4t1)\b",
        re.IGNORECASE,
    ),
    "rat": re.compile(
        r"\b(?:rattus\s+norvegicus|rats?|sprague[- ]?dawley|wistar|fischer\s+344|pc12)\b",
        re.IGNORECASE,
    ),
    "zebrafish": re.compile(r"\b(?:danio\s+rerio|zebrafish)\b", re.IGNORECASE),
    "fruit_fly": re.compile(r"\b(?:drosophila(?:\s+melanogaster)?|fruit\s+fl(?:y|ies))\b", re.IGNORECASE),
    "worm": re.compile(r"\b(?:caenorhabditis\s+elegans|c\.\s*elegans)\b", re.IGNORECASE),
    "yeast": re.compile(r"\b(?:saccharomyces\s+cerevisiae|budding\s+yeast|s\.\s*cerevisiae)\b", re.IGNORECASE),
    "arabidopsis": re.compile(r"\b(?:arabidopsis\s+thaliana|arabidopsis)\b", re.IGNORECASE),
    "pig": re.compile(r"\b(?:sus\s+scrofa|pigs?|porcine|swine|piglets?)\b", re.IGNORECASE),
    "macaque": re.compile(r"\b(?:macaca\s+(?:mulatta|fascicularis)|rhesus\s+macaques?|cynomolgus)\b", re.IGNORECASE),
}

GEO_ORGANISM_CANON = {
    "homo sapiens": "human",
    "mus musculus": "mouse",
    "rattus norvegicus": "rat",
    "danio rerio": "zebrafish",
    "drosophila melanogaster": "fruit_fly",
    "caenorhabditis elegans": "worm",
    "saccharomyces cerevisiae": "yeast",
    "arabidopsis thaliana": "arabidopsis",
    "sus scrofa": "pig",
    "macaca mulatta": "macaque",
    "macaca fascicularis": "macaque",
}


def extract_own_gses(article: dict) -> list[str]:
    """Extract GSE accessions deposited by this paper (excluding reused public GSEs)."""
    found: list[str] = []
    seen: set[str] = set()

    def _collect(text: str, *, require_deposit_phrase: bool) -> None:
        for para in (text or "").splitlines():
            if not GSE_RX.search(para):
                continue
            for sent in _sentences(para):
                matches = [m.upper() for m in GSE_RX.findall(sent)]
                if not matches:
                    continue
                if GEO_REUSE_RX.search(sent):
                    continue
                if require_deposit_phrase and not GEO_DEPOSIT_RX.search(sent):
                    continue
                for gse in matches:
                    if gse not in seen:
                        seen.add(gse)
                        found.append(gse)

    _collect(article.get("data_availability", ""), require_deposit_phrase=False)
    _collect(article.get("metadata", ""), require_deposit_phrase=True)
    _collect(article.get("methods", ""), require_deposit_phrase=True)
    _collect(article.get("other", ""), require_deposit_phrase=True)
    return found


def parse_geo_soft(soft_text: str) -> dict | None:
    """Parse NCBI GEO brief SOFT series text into structured metadata."""
    if not soft_text or "^SERIES" not in soft_text:
        return None
    meta: dict = {
        "accession": "",
        "title": "",
        "status": "",
        "pubmed_ids": [],
        "summary": [],
        "overall_design": [],
        "series_types": [],
        "sample_ids": [],
        "organisms": [],
        "relations": [],
    }
    for line in soft_text.splitlines():
        line = line.strip()
        if line.startswith("^SERIES = "):
            meta["accession"] = line.split(" = ", 1)[1].strip().upper()
        elif line.startswith("!Series_title = "):
            meta["title"] = line.split(" = ", 1)[1].strip()
        elif line.startswith("!Series_status = "):
            meta["status"] = line.split(" = ", 1)[1].strip()
        elif line.startswith("!Series_pubmed_id = "):
            meta["pubmed_ids"].append(line.split(" = ", 1)[1].strip())
        elif line.startswith("!Series_summary = "):
            meta["summary"].append(line.split(" = ", 1)[1].strip())
        elif line.startswith("!Series_overall_design = "):
            meta["overall_design"].append(line.split(" = ", 1)[1].strip())
        elif line.startswith("!Series_type = "):
            meta["series_types"].append(line.split(" = ", 1)[1].strip())
        elif line.startswith("!Series_sample_id = "):
            meta["sample_ids"].append(line.split(" = ", 1)[1].strip().upper())
        elif line.startswith("!Series_sample_organism = "):
            meta["organisms"].append(line.split(" = ", 1)[1].strip())
        elif line.startswith("!Series_relation = "):
            meta["relations"].append(line.split(" = ", 1)[1].strip())

    meta["summary_text"] = " ".join(meta["summary"])
    meta["design_text"] = " ".join(meta["overall_design"])
    meta["sample_ids"] = list(dict.fromkeys(meta["sample_ids"]))
    meta["sample_count"] = len(meta["sample_ids"])
    meta["organisms"] = list(dict.fromkeys(meta["organisms"]))
    meta["series_types"] = list(dict.fromkeys(meta["series_types"]))
    meta["is_superseries"] = any(
        r.lower().startswith("superseries of:") for r in meta["relations"]
    ) or ("superseries" in meta["summary_text"].lower())
    meta["is_subseries"] = any(
        r.lower().startswith("subseries of:") for r in meta["relations"]
    )
    meta["is_public"] = "public" in meta["status"].lower()
    return meta


def _extract_paper_omics_sample_counts(article: dict) -> list[tuple[int, str]]:
    """Extract explicit total sequenced/profiled sample counts from Methods/Results/Data Avail."""
    assay_rx = re.compile(
        r"\b(?:rna[- ]?seq(?:uencing)?|mrna[- ]?seq|transcriptome\s+sequencing|"
        r"microarray(?:\s+(?:analysis|profiling|expression))?|expression\s+profiling|"
        r"bulk\s+rna[- ]?seq|chip[- ]?seq|atac[- ]?seq|methylation\s+array|gse\d{3,8})\b",
        re.IGNORECASE,
    )
    exclude_sent_rx = re.compile(
        r"\b(?:cells?|nuclei|genes?|transcripts?|reads?|fragments?|peaks?|probes?|"
        r"per\s+(?:group|condition|arm|treatment|timepoint|genotype|mouse|patient|sample)|"
        r"each\s+(?:group|condition)|replicates?\s+per|technical\s+replicates?|"
        r"pooled|multiplexed|barcoded|lanes?|batches?|subset|randomly\s+selected|"
        r"at\s+least|up\s+to|more\s+than|validation|tcga|gtex|public(?:ly)?|downloaded|"
        r"obtained\s+from|single[- ]?cell|scrna[- ]?seq|10x\s+genomics|drop[- ]?seq|smart[- ]?seq)\b",
        re.IGNORECASE,
    )
    entities = r"(?:(?:rna[- ]?seq|microarray|sequencing|transcriptome|tumor|tumour|tissue|liver|brain|blood|clinical|patient|mouse|mice|rat|biological)\s+){0,2}(?:samples?|specimens?|biopsies|tumors?|tumours?|libraries|mice|patients|subjects|individuals)"
    patterns = [
        re.compile(
            rf"\b(?:a\s+total\s+of\s+)?{COUNT_RX}\s+{entities}\s+"
            rf"(?:were\s+(?:sequenced|profiled|subjected\s+to\s+(?:rna[- ]?seq|microarray|sequencing)|"
            rf"analy[sz]ed\s+by\s+(?:rna[- ]?seq|microarray)|deposited|uploaded))",
            re.IGNORECASE,
        ),
        re.compile(
            rf"\b(?:rna[- ]?seq(?:uencing)?|microarray(?:\s+(?:analysis|profiling))?|transcriptome\s+sequencing|"
            rf"expression\s+profiling)\s+(?:was\s+)?(?:performed|conducted|carried\s+out)\s+(?:on|in|for|using)\s+"
            rf"(?:a\s+total\s+of\s+)?{COUNT_RX}\s+{entities}\b",
            re.IGNORECASE,
        ),
        re.compile(
            rf"\bwe\s+(?:sequenced|profiled|performed\s+(?:rna[- ]?seq|microarray)\s+on)\s+"
            rf"(?:a\s+total\s+of\s+)?{COUNT_RX}\s+{entities}\b",
            re.IGNORECASE,
        ),
        re.compile(
            rf"\b(?:bulk\s+rna[- ]?seq|rna[- ]?seq(?:uencing)?|transcriptom(?:e|ic)\s+profiling|"
            rf"microarray\s+(?:data|profiles?|profiling)|methylation\s+(?:profiles?|profiling))\s+"
            rf"(?:of|from)\s+(?:a\s+total\s+of\s+)?{COUNT_RX}\s+{entities}\b",
            re.IGNORECASE,
        ),
    ]

    text = "\n".join(
        article.get(k, "") for k in ("data_availability", "methods", "results", "abstract")
    )
    found: list[tuple[int, str]] = []
    for sent in _sentences(text):
        if not assay_rx.search(sent) or exclude_sent_rx.search(sent):
            continue
        for pat in patterns:
            m = pat.search(sent)
            if m:
                n = int(m.group(1).replace(",", ""))
                if 6 <= n <= 50000:
                    found.append((n, sent[:400]))
                    break
    return found


def _paper_mentions_geo_ownership(article: dict, geo: dict) -> bool:
    """Confirm GEO series plausibly belongs to this paper (not a mis-parsed public GSE)."""
    pmid = article.get("pmid", "")
    geo_pmids = geo.get("pubmed_ids") or []
    if pmid and geo_pmids:
        if pmid in geo_pmids:
            return True
        # Different PMID linked on GEO: require substantial title/summary overlap
        # (e.g. preprint/companion paper) OR skip to prevent reused-dataset FPs.
        paper_terms = _endpoint_terms(f"{article.get('title', '')} {article.get('abstract', '')}")
        geo_terms = _endpoint_terms(f"{geo.get('title', '')} {geo.get('summary_text', '')}")
        return len(paper_terms & geo_terms) >= 3
    return True


def scan_geo(
    article: dict,
    client: RegistryClient,
    *,
    asset: str = "article.xml",
) -> list[dict]:
    """Run NCBI GEO GSE sample-count and organism cross-checks on a parsed JATS article."""
    own_gses = extract_own_gses(article)
    if not own_gses:
        return []

    hits: list[dict] = []
    paper_all_text = "\n".join(
        article.get(k, "")
        for k in ("title", "abstract", "methods", "data_availability", "results")
    )
    paper_species = {
        sp for sp, rx in SPECIES_PATTERNS.items() if rx.search(paper_all_text)
    }
    paper_counts = _extract_paper_omics_sample_counts(article) if len(own_gses) == 1 else []

    for gse in own_gses[:5]:
        soft_text = client.fetch_geo_soft(gse)
        if not soft_text:
            continue
        geo = parse_geo_soft(soft_text)
        if not geo or not geo["is_public"] or geo["sample_count"] == 0:
            continue
        if not _paper_mentions_geo_ownership(article, geo):
            continue

        # 1. Organism contradiction (strict: GEO has 1 canonical species, paper never mentions it
        #    anywhere and clearly focuses on a different canonical species)
        geo_species = {
            GEO_ORGANISM_CANON[o.lower()]
            for o in geo["organisms"]
            if o.lower() in GEO_ORGANISM_CANON
        }
        if (
            len(geo_species) == 1
            and len(paper_species) >= 1
            and not (geo_species & paper_species)
        ):
            geo_sp = next(iter(geo_species))
            summary = (
                f"NCBI GEO ({gse}) sample organism is {geo['organisms'][0]} ({geo_sp}), "
                f"contradicting paper species ({', '.join(sorted(paper_species))})"
            )
            hits.append(
                {
                    "rule": "registry_geo_sample_mismatch",
                    "module": MODULE_NAME,
                    "asset": asset,
                    "score": 0.96,
                    "summary": summary,
                    "evidence": {
                        "subcheck": "geo_organism_mismatch",
                        "gse_id": gse,
                        "geo_url": f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={gse}",
                        "geo_title": geo["title"],
                        "geo_organisms": geo["organisms"],
                        "geo_canonical_species": sorted(geo_species),
                        "paper_detected_species": sorted(paper_species),
                        "geo_sample_count": geo["sample_count"],
                    },
                }
            )
            continue

        # 2. Sample count deficit (single deposited GSE, not SuperSeries/SubSeries/multi-assay)
        if (
            len(own_gses) == 1
            and paper_counts
            and not geo["is_superseries"]
            and not geo["is_subseries"]
            and len(geo["series_types"]) <= 1
        ):
            geo_n = geo["sample_count"]
            # Skip if GEO summary/design explicitly mentions single-cell or pooling
            geo_desc = f"{geo['summary_text']} {geo['design_text']}"
            if re.search(
                r"\b(?:pooled|single[- ]?cell|scrna|10x\s+genomics|multiplexed)\b",
                geo_desc,
                re.IGNORECASE,
            ):
                continue
            # If ANY extracted omics sample count in the paper is reasonably close to geo_n, skip
            if any(abs(n - geo_n) / max(n, geo_n) <= 0.30 for n, _ in paper_counts):
                continue
            # Check for sharp sample deficit: GEO has <= 50% of claimed N and missing >= 4 samples
            deficits = [
                (n, quote)
                for n, quote in paper_counts
                if geo_n <= 0.50 * n and (n - geo_n) >= 4
            ]
            if deficits:
                claimed_n, quote = deficits[0]
                summary = (
                    f"NCBI GEO ({gse}) contains {geo_n} samples, sharply contradicting "
                    f"paper's stated {claimed_n} sequenced/profiled samples"
                )
                hits.append(
                    {
                        "rule": "registry_geo_sample_mismatch",
                        "module": MODULE_NAME,
                        "asset": asset,
                        "score": 0.94,
                        "summary": summary,
                        "evidence": {
                            "subcheck": "geo_sample_count_deficit",
                            "gse_id": gse,
                            "geo_url": f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={gse}",
                            "geo_title": geo["title"],
                            "geo_series_types": geo["series_types"],
                            "geo_sample_count": geo_n,
                            "paper_claimed_samples": claimed_n,
                            "ratio_geo_to_paper": round(geo_n / claimed_n, 4),
                            "quote": quote,
                        },
                    }
                )

    return hits


# ---------------------------------------------------------------------------
# Unified Entry Points (scan_xml_bytes & scan_xml)
# ---------------------------------------------------------------------------


def hit_fingerprint(paper_id: str, hit: dict) -> str:
    payload = {
        "paper_id": paper_id,
        "rule": hit["rule"],
        "evidence": hit["evidence"],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def scan_xml_bytes(
    xml_bytes: bytes,
    *,
    asset: str = "article.xml",
    client: RegistryClient | None = None,
    enable_ctgov: bool = True,
    enable_carlisle: bool = True,
    enable_geo: bool = True,
) -> list[dict]:
    """Run all enabled Pillar 4 detectors against JATS XML bytes."""
    root = _parse_jats(xml_bytes)
    if root is None:
        return []
    article = extract_article(root)
    reg_client = client or RegistryClient()

    hits: list[dict] = []
    if enable_ctgov:
        try:
            hits.extend(scan_ctgov(article, reg_client, asset=asset))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("CT.gov scan failed on %s: %s", asset, exc)
    if enable_carlisle:
        try:
            hits.extend(scan_carlisle(root, article, asset=asset))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Carlisle scan failed on %s: %s", asset, exc)
    if enable_geo:
        try:
            hits.extend(scan_geo(article, reg_client, asset=asset))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("GEO scan failed on %s: %s", asset, exc)

    # Validate JSON serializability without NaN/Inf
    for h in hits:
        json.dumps(h, allow_nan=False)
    return hits


def scan_xml(
    xml_path: Path | str,
    *,
    client: RegistryClient | None = None,
    enable_ctgov: bool = True,
    enable_carlisle: bool = True,
    enable_geo: bool = True,
) -> list[dict]:
    """Run all enabled Pillar 4 detectors on a JATS XML file path."""
    path = Path(xml_path)
    return scan_xml_bytes(
        path.read_bytes(),
        asset=path.name,
        client=client,
        enable_ctgov=enable_ctgov,
        enable_carlisle=enable_carlisle,
        enable_geo=enable_geo,
    )
