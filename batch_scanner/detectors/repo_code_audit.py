"""Pillar 3: Code & Replication-Package Forensics + Sandboxed Re-Execution (batch_v11/code_*).

Strictly complements (zero duplication with) `batch_scanner/detectors/code_forensics.py`:
- Polite GitHub / Zenodo / OSF / Dryad discovery & bounded caching fetcher
- `batch_v11/code_train_test_leakage`: AST/dataflow ML leakage detector (Python/Jupyter/R)
- `batch_v11/code_hardcoded_override_or_p_hacking`: Metric/p-value overrides, seed cherry-picking,
  and silent hardcoded sample drops paired with metric/figure reporting
- `batch_v11/code_notebook_output_contradicts_paper`: Static `.ipynb` saved-output parser
  cross-checked against paper-reported JATS XML metrics (zero execution)
- `batch_v11/code_sandbox_repro_mismatch`: Strictly isolated subprocess re-execution for
  self-contained Python scripts with bundled small CSV/TSV data (<= 10 MB)
"""

from __future__ import annotations

import ast
import hashlib
import html as html_lib
import json
import math
import os
import re
import resource
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import warnings
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import requests
from lxml import etree

V11_CODE_RULES = frozenset(
    {
        "code_train_test_leakage",
        "code_hardcoded_override_or_p_hacking",
        "code_notebook_output_contradicts_paper",
        "code_sandbox_repro_mismatch",
    }
)

CODE_EXTENSIONS = frozenset({".py", ".ipynb", ".r", ".rmd"})
DATA_EXTENSIONS = frozenset({".csv", ".tsv"})
ARCHIVE_EXTENSIONS = frozenset({".zip", ".tar.gz", ".tgz"})

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "v11_repo_code"
MAX_REPO_BYTES = 25 * 1024 * 1024  # 25 MB per repo
MAX_DATA_FILE_BYTES = 10 * 1024 * 1024  # 10 MB per CSV/TSV
MAX_NOTEBOOK_BYTES = 8 * 1024 * 1024
MAX_SCRIPT_BYTES = 2 * 1024 * 1024
MAX_REPO_FILES = 40
MAX_SANDBOX_DATA_BYTES = 10 * 1024 * 1024  # 10 MB bundled data cap for sandbox

SKIP_DIR_PARTS = frozenset(
    {
        ".git",
        ".github",
        "__pycache__",
        "node_modules",
        "venv",
        ".venv",
        "env",
        "site-packages",
        "build",
        "dist",
        ".eggs",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".ipynb_checkpoints",
    }
)

# Non-repository GitHub top-level paths and generic third-party infrastructure libraries
# commonly cited in Methods sections rather than being a paper's own analysis code.
GITHUB_RESERVED_OWNERS = frozenset(
    {
        "about",
        "account",
        "apps",
        "blog",
        "collections",
        "contact",
        "customer-stories",
        "enterprise",
        "events",
        "explore",
        "features",
        "gist",
        "issues",
        "join",
        "login",
        "logout",
        "marketplace",
        "new",
        "notifications",
        "organizations",
        "orgs",
        "pricing",
        "pulls",
        "search",
        "security",
        "sessions",
        "settings",
        "signup",
        "site",
        "sponsors",
        "stars",
        "team",
        "topics",
        "trending",
        "users",
    }
)

THIRD_PARTY_LIBRARY_REPOS = frozenset(
    {
        "scikit-learn/scikit-learn",
        "pytorch/pytorch",
        "tensorflow/tensorflow",
        "keras-team/keras",
        "numpy/numpy",
        "scipy/scipy",
        "pandas-dev/pandas",
        "matplotlib/matplotlib",
        "mwaskom/seaborn",
        "statsmodels/statsmodels",
        "dmlc/xgboost",
        "microsoft/lightgbm",
        "catboost/catboost",
        "huggingface/transformers",
        "satijalab/seurat",
        "theislab/scanpy",
        "scverse/scanpy",
        "scverse/anndata",
        "broadinstitute/gatk",
        "broadinstitute/picard",
        "samtools/samtools",
        "samtools/bcftools",
        "samtools/htslib",
        "lh3/bwa",
        "lh3/minimap2",
        "alexdobin/star",
        "arq5x/bedtools2",
        "vcftools/vcftools",
        "igvteam/igv",
        "nextflow-io/nextflow",
        "snakemake/snakemake",
        "tidyverse/ggplot2",
        "tidyverse/dplyr",
        "tidyverse/tidyverse",
        "s-andrews/fastqc",
        "usadellab/trimmomatic",
        "benlangmead/bowtie2",
        "daehwankimlab/hisat2",
        "bioconda/bioconda-recipes",
        "conda/conda",
        "python/cpython",
        "rstudio/rstudio",
        "jupyter/notebook",
        "ipython/ipython",
        "pypa/pip",
        "git/git",
        "cran/caret",
        "cran/randomforest",
        "cran/glmnet",
    }
)

# ---------------------------------------------------------------------------
# Environment / Token Loading (NEVER prints or logs secrets)
# ---------------------------------------------------------------------------


def _load_env_secret(name: str) -> str | None:
    val = os.environ.get(name)
    if val:
        return val
    # Walk upward from this module to find repo .env.local if present
    for parent in (Path(__file__).resolve().parents[2], Path.cwd()):
        env_file = parent / ".env.local"
        if env_file.is_file():
            prefix = f"{name}="
            try:
                for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                    stripped = line.strip()
                    if stripped.startswith(prefix):
                        raw = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                        if raw:
                            return raw
            except OSError:
                pass
    return None


# ---------------------------------------------------------------------------
# 1. Repository Link Discovery from JATS XML + Extra URLs
# ---------------------------------------------------------------------------

_AVAIL_HEADING_RX = re.compile(
    r"(?:code|data|software|script|material|resource|reproduc\w*)[\s_/-]*"
    r"(?:and[\s_/-]*(?:code|data|material)s?[\s_/-]*)?availab"
    r"|availability\s+of\s+(?:data|code|software|materials?)"
    r"|data\s+and\s+code\s+deposition"
    r"|source\s+code",
    re.IGNORECASE,
)

_URL_OR_DOI_RX = re.compile(
    r"https?://[^\s<>\"'()\[\]{}]+|"
    r"(?:doi:\s*)?10\.(?:5281/zenodo\.\d+|17605/osf\.io/[A-Za-z0-9]+|5061/dryad\.[A-Za-z0-9._-]+)",
    re.IGNORECASE,
)

_GITHUB_RX = re.compile(
    r"^(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"
    r"(?:/(?:tree|blob)/([^/?#\s]+))?",
    re.IGNORECASE,
)
_ZENODO_RX = re.compile(
    r"^(?:https?://)?(?:(?:dx\.)?doi\.org/|www\.)?(?:zenodo\.org/records?/|10\.5281/zenodo\.)(\d+)",
    re.IGNORECASE,
)
_OSF_RX = re.compile(
    r"^(?:https?://)?(?:(?:dx\.)?doi\.org/|www\.)?(?:osf\.io/|10\.17605/osf\.io/)([A-Za-z0-9]{5,12})(?:/|$|\?)",
    re.IGNORECASE,
)
_DRYAD_RX = re.compile(
    r"^(?:https?://)?(?:(?:dx\.)?doi\.org/|www\.)?"
    r"(?:datadryad\.org/(?:stash/)?dataset/(?:doi:)?|)(10\.5061/dryad\.[A-Za-z0-9._-]+)",
    re.IGNORECASE,
)


def _normalize_repo_candidate(raw: str) -> dict[str, Any] | None:
    cleaned = raw.strip().rstrip(".,;:)]}'\"")
    cleaned = re.sub(r"^doi:\s*", "", cleaned, flags=re.IGNORECASE)
    if not cleaned:
        return None

    m = _GITHUB_RX.match(cleaned)
    if m:
        slug = m.group(1).removesuffix(".git")
        parts = slug.split("/")
        if len(parts) != 2:
            return None
        owner, repo = parts[0], parts[1]
        if owner.lower() in GITHUB_RESERVED_OWNERS or owner in (".", "..") or repo in (".", ".."):
            return None
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not re.fullmatch(
            r"[A-Za-z0-9_.-]+", repo
        ):
            return None
        ref = m.group(2)
        if ref and ref.lower() in ("issues", "pulls", "releases", "wiki", "actions", "blob", "tree"):
            ref = None
        return {
            "provider": "github",
            "repo_id": f"{owner}/{repo}",
            "ref": ref,
            "url": f"https://github.com/{owner}/{repo}",
            "raw_url": cleaned,
        }

    m = _ZENODO_RX.match(cleaned)
    if m:
        rec_id = m.group(1)
        return {
            "provider": "zenodo",
            "repo_id": rec_id,
            "ref": None,
            "url": f"https://zenodo.org/records/{rec_id}",
            "raw_url": cleaned,
        }

    m = _OSF_RX.match(cleaned)
    if m:
        node_id = m.group(1).lower()
        if node_id in ("login", "register", "search", "support", "preprints", "registries", "meetings"):
            return None
        return {
            "provider": "osf",
            "repo_id": node_id,
            "ref": None,
            "url": f"https://osf.io/{node_id}/",
            "raw_url": cleaned,
        }

    m = _DRYAD_RX.match(cleaned)
    if m:
        doi = m.group(1).rstrip(".,;:)]}")
        return {
            "provider": "dryad",
            "repo_id": doi,
            "ref": None,
            "url": f"https://datadryad.org/stash/dataset/doi:{doi}",
            "raw_url": cleaned,
        }

    return None


def _local_tag(el) -> str:
    tag = getattr(el, "tag", "")
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _in_ref_list(el) -> bool:
    cur = el
    while cur is not None:
        if _local_tag(cur) in ("ref-list", "ref"):
            return True
        cur = cur.getparent()
    return False


def extract_code_repo_links(
    jats_xml: str | bytes | None = None,
    extra_urls: list[str] | None = None,
    *,
    skip_third_party_libraries: bool = True,
) -> list[dict[str, Any]]:
    """Extract GitHub, Zenodo, OSF, and Dryad links from JATS XML and optional extra URLs.

    Prioritizes links from Data/Code Availability sections, ignores `<ref-list>` citations,
    and optionally skips ubiquitous third-party libraries cited only in Methods.
    """
    found: dict[tuple[str, str], dict[str, Any]] = {}

    def _add(raw_url: str, *, in_availability: bool, source: str, context: str = "") -> None:
        item = _normalize_repo_candidate(raw_url)
        if not item:
            return
        if (
            skip_third_party_libraries
            and item["provider"] == "github"
            and item["repo_id"].lower() in THIRD_PARTY_LIBRARY_REPOS
        ):
            return
        key = (item["provider"], item["repo_id"].lower())
        existing = found.get(key)
        if existing:
            if in_availability and not existing["in_availability_section"]:
                existing["in_availability_section"] = True
                existing["source"] = source
                if context:
                    existing["context"] = context[:300]
            if item.get("ref") and not existing.get("ref"):
                existing["ref"] = item["ref"]
            return
        found[key] = {
            **item,
            "in_availability_section": in_availability,
            "source": source,
            "context": context[:300].strip(),
        }

    if extra_urls:
        for u in extra_urls:
            if isinstance(u, str):
                for m in _URL_OR_DOI_RX.findall(u):
                    _add(m, in_availability=True, source="metadata_source_urls", context=u)

    if jats_xml:
        raw_bytes = jats_xml.encode("utf-8", errors="ignore") if isinstance(jats_xml, str) else jats_xml
        parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True, huge_tree=True)
        try:
            root = etree.fromstring(raw_bytes, parser=parser)
        except etree.XMLSyntaxError:
            root = None

        if root is not None:
            avail_nodes: set[int] = set()
            for el in root.iter():
                if _in_ref_list(el):
                    continue
                tag = _local_tag(el)
                if tag in ("sec", "notes", "fn", "ack", "custom-meta"):
                    sec_meta = " ".join(
                        [
                            el.get("sec-type", ""),
                            el.get("id", ""),
                            el.get("notes-type", ""),
                            el.get("fn-type", ""),
                        ]
                    )
                    title_text = ""
                    for child in el:
                        if _local_tag(child) in ("title", "label", "meta-name"):
                            title_text += " " + "".join(child.itertext())
                    if _AVAIL_HEADING_RX.search(sec_meta + " " + title_text):
                        for desc in el.iter():
                            avail_nodes.add(id(desc))

            # 1) Explicit <ext-link> and <uri> tags (outside <ref-list>)
            for el in root.iter():
                if _in_ref_list(el):
                    continue
                tag = _local_tag(el)
                in_avail = id(el) in avail_nodes
                if tag in ("ext-link", "uri"):
                    parent = el.getparent()
                    ctx = " ".join(parent.itertext()) if parent is not None else " ".join(el.itertext())
                    if not in_avail and _AVAIL_HEADING_RX.search(ctx[:400]):
                        in_avail = True
                    vals = [v for k, v in el.attrib.items() if k.lower().endswith("href")]
                    vals.append(" ".join(el.itertext()))
                    for val in vals:
                        for match in _URL_OR_DOI_RX.findall(val):
                            _add(match, in_availability=in_avail, source=f"jats_{tag}", context=ctx)

            # 2) Plain-text URLs/DOIs inside availability sections and paragraphs
            for el in root.iter():
                if _in_ref_list(el):
                    continue
                tag = _local_tag(el)
                if tag not in ("p", "sec", "notes", "fn", "meta-value"):
                    continue
                in_avail = id(el) in avail_nodes
                text = " ".join(el.itertext())
                if not in_avail and _AVAIL_HEADING_RX.search(text[:300]):
                    in_avail = True
                if not any(tok in text.lower() for tok in ("github.com", "zenodo", "osf.io", "dryad")):
                    continue
                for match in _URL_OR_DOI_RX.findall(text):
                    _add(match, in_availability=in_avail, source="jats_text", context=text)
        else:
            # Fallback plain text scan if XML was malformed
            text = raw_bytes.decode("utf-8", errors="ignore")
            for match in _URL_OR_DOI_RX.findall(text):
                _add(match, in_availability=False, source="raw_text")

    results = list(found.values())
    # Sort: availability section first, then GitHub > Zenodo > OSF > Dryad
    provider_rank = {"github": 0, "zenodo": 1, "osf": 2, "dryad": 3}
    results.sort(
        key=lambda r: (
            0 if r["in_availability_section"] else 1,
            provider_rank.get(r["provider"], 9),
            r["repo_id"].lower(),
        )
    )
    return results


# ---------------------------------------------------------------------------
# 2. Polite Rate-Limited Repository Fetcher
# ---------------------------------------------------------------------------


def _parse_retry_after(value: str | None) -> float:
    if not value:
        return 0.0
    stripped = value.strip()
    try:
        if stripped.isdigit():
            return float(int(stripped))
        dt = parsedate_to_datetime(stripped)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, dt.timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return 0.0


def _is_wanted_repo_file(rel_path: str) -> tuple[bool, str]:
    """Return (wanted, kind) where kind is 'code' or 'data'."""
    p = Path(rel_path)
    parts_lower = {part.lower() for part in p.parts[:-1]}
    if parts_lower & SKIP_DIR_PARTS:
        return False, ""
    if any(part.startswith(".") and part not in (".",) for part in p.parts):
        return False, ""
    ext = p.suffix.lower()
    if ext in CODE_EXTENSIONS:
        return True, "code"
    if ext in DATA_EXTENSIONS:
        return True, "data"
    return False, ""


def _safe_rel_path(member_name: str, strip_top_dir: bool = False) -> Path | None:
    cleaned = member_name.replace("\\", "/").lstrip("/")
    if not cleaned or cleaned.endswith("/"):
        return None
    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if strip_top_dir and len(parts) > 1:
        parts = parts[1:]
    if not parts or any(p == ".." for p in parts):
        return None
    return Path(*parts)


@dataclass
class FetchedRepo:
    provider: str
    repo_id: str
    repo_url: str
    commit_sha: str | None
    local_dir: Path
    files: list[str]
    total_bytes: int
    status: str
    error: str | None = None
    from_cache: bool = False


class PoliteRepoFetcher:
    """Polite, rate-limit-aware, bounded repository fetcher with local disk caching."""

    def __init__(
        self,
        cache_dir: Path | str = DEFAULT_CACHE_DIR,
        min_interval: float = 0.55,
        max_repo_bytes: int = MAX_REPO_BYTES,
        max_files: int = MAX_REPO_FILES,
        session: requests.Session | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = max(0.0, float(min_interval))
        self.max_repo_bytes = int(max_repo_bytes)
        self.max_files = int(max_files)
        self.session = session or requests.Session()
        self.session.headers.setdefault(
            "User-Agent",
            "AuditScience-CodeForensics/1.1 (+https://audit.science; polite-academic-audit)",
        )
        self._github_token = _load_env_secret("GITHUB_TOKEN")
        self._lock = threading.Lock()
        self._host_next_at: dict[str, float] = defaultdict(float)
        self._github_api_remaining: int | None = None
        self._github_api_reset: float = 0.0

    def close(self) -> None:
        self.session.close()

    def _pace(self, url: str) -> None:
        host = (urlparse(url).hostname or "").lower()
        interval = min(self.min_interval, 0.15) if host == "raw.githubusercontent.com" else self.min_interval
        with self._lock:
            now = time.monotonic()
            delay = self._host_next_at[host] - now
            if delay > 0:
                time.sleep(delay)
                now = time.monotonic()
            self._host_next_at[host] = now + interval

    def _request(
        self,
        url: str,
        *,
        stream: bool = False,
        timeout: int | tuple[int, int] = 25,
        use_github_auth: bool = False,
    ) -> requests.Response:
        headers: dict[str, str] = {}
        host = (urlparse(url).hostname or "").lower()
        if use_github_auth and self._github_token and host == "api.github.com":
            headers["Authorization"] = f"Bearer {self._github_token}"
            headers["Accept"] = "application/vnd.github+json"

        last_exc: Exception | None = None
        for attempt in range(3):
            self._pace(url)
            try:
                resp = self.session.get(url, headers=headers, stream=stream, timeout=timeout)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt == 2:
                    raise
                time.sleep(min(4.0, 0.75 * (2**attempt)))
                continue

            if host == "api.github.com":
                rem = resp.headers.get("X-RateLimit-Remaining")
                reset = resp.headers.get("X-RateLimit-Reset")
                if rem is not None and rem.isdigit():
                    self._github_api_remaining = int(rem)
                if reset is not None and reset.isdigit():
                    self._github_api_reset = float(int(reset))

            if resp.status_code in (429, 503) or (
                resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0"
            ):
                wait_sec = _parse_retry_after(resp.headers.get("Retry-After"))
                resp.close()
                if wait_sec > 30 or (
                    resp.status_code == 403 and host == "api.github.com" and self._github_api_remaining == 0
                ):
                    raise requests.HTTPError(f"Rate limited ({resp.status_code}) on {host}", response=resp)
                time.sleep(min(15.0, max(1.0, wait_sec or (1.5 * (attempt + 1)))))
                continue

            return resp

        if last_exc:
            raise last_exc
        raise requests.RequestException(f"Failed to fetch {url}")

    def _can_use_github_api(self) -> bool:
        if self._github_token:
            return self._github_api_remaining is None or self._github_api_remaining > 5
        if self._github_api_remaining is not None and self._github_api_remaining <= 10:
            if time.time() < self._github_api_reset:
                return False
        return False  # Prefer codeload + git ls-remote when unauthenticated to preserve 60/hr API quota

    def _git_ls_remote_sha(self, owner_repo: str, ref: str | None = None) -> str | None:
        self._pace("https://github.com/")
        target_ref = ref or "HEAD"
        cmd = [
            "git",
            "ls-remote",
            f"https://github.com/{owner_repo}.git",
            target_ref,
        ]
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_TERMINAL_PROMPT": "0",
        }
        try:
            proc = subprocess.run(
                cmd,
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                first_line = proc.stdout.strip().splitlines()[0]
                sha = first_line.split()[0]
                if re.fullmatch(r"[0-9a-f]{40}", sha):
                    return sha
        except (OSError, subprocess.SubprocessError):
            pass
        return None

    def _stream_to_bytes(self, url: str, max_bytes: int, use_github_auth: bool = False) -> bytes | None:
        resp = self._request(url, stream=True, timeout=(10, 45), use_github_auth=use_github_auth)
        try:
            if resp.status_code != 200:
                return None
            cl = resp.headers.get("Content-Length")
            if cl and cl.isdigit() and int(cl) > max_bytes:
                return None
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=131072):
                if not chunk:
                    continue
                if len(buf) + len(chunk) > max_bytes:
                    return None
                buf.extend(chunk)
            return bytes(buf)
        finally:
            resp.close()

    def _extract_archive_bytes(
        self,
        archive_bytes: bytes,
        filename: str,
        dest_dir: Path,
        *,
        strip_top_dir: bool,
        budget_remaining: int,
    ) -> tuple[list[str], int]:
        extracted: list[str] = []
        used = 0
        lower = filename.lower()
        dest_resolved = dest_dir.resolve()

        with tempfile.NamedTemporaryFile(suffix=Path(lower).suffix, delete=True) as tmp:
            tmp.write(archive_bytes)
            tmp.flush()

            if lower.endswith(".zip") or zipfile.is_zipfile(tmp.name):
                with zipfile.ZipFile(tmp.name) as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        # Reject symlinks inside zip
                        if stat.S_ISLNK(info.external_attr >> 16):
                            continue
                        rel = _safe_rel_path(info.filename, strip_top_dir=strip_top_dir)
                        if rel is None:
                            continue
                        wanted, kind = _is_wanted_repo_file(rel.as_posix())
                        if not wanted:
                            continue
                        file_cap = MAX_DATA_FILE_BYTES if kind == "data" else (
                            MAX_NOTEBOOK_BYTES if rel.suffix.lower() == ".ipynb" else MAX_SCRIPT_BYTES
                        )
                        if info.file_size > file_cap or used + info.file_size > budget_remaining:
                            continue
                        if len(extracted) >= self.max_files:
                            break
                        target = (dest_dir / rel).resolve()
                        if not str(target).startswith(str(dest_resolved) + os.sep):
                            continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        data = zf.read(info)
                        if len(data) > file_cap or used + len(data) > budget_remaining:
                            continue
                        target.write_bytes(data)
                        used += len(data)
                        extracted.append(rel.as_posix())
            elif lower.endswith((".tar.gz", ".tgz")):
                with tarfile.open(tmp.name, "r:gz") as tf:
                    for member in tf.getmembers():
                        if not member.isfile() or member.issym() or member.islnk():
                            continue
                        rel = _safe_rel_path(member.name, strip_top_dir=strip_top_dir)
                        if rel is None:
                            continue
                        wanted, kind = _is_wanted_repo_file(rel.as_posix())
                        if not wanted:
                            continue
                        file_cap = MAX_DATA_FILE_BYTES if kind == "data" else (
                            MAX_NOTEBOOK_BYTES if rel.suffix.lower() == ".ipynb" else MAX_SCRIPT_BYTES
                        )
                        if member.size > file_cap or used + member.size > budget_remaining:
                            continue
                        if len(extracted) >= self.max_files:
                            break
                        target = (dest_dir / rel).resolve()
                        if not str(target).startswith(str(dest_resolved) + os.sep):
                            continue
                        src = tf.extractfile(member)
                        if src is None:
                            continue
                        data = src.read(file_cap + 1)
                        if len(data) > file_cap or used + len(data) > budget_remaining:
                            continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(data)
                        used += len(data)
                        extracted.append(rel.as_posix())
        return extracted, used

    def _fetch_github_via_api(
        self, owner_repo: str, ref: str | None, dest_dir: Path
    ) -> tuple[str | None, list[str], int, str]:
        base = f"https://api.github.com/repos/{owner_repo}"
        repo_resp = self._request(base, use_github_auth=True)
        if repo_resp.status_code == 404:
            repo_resp.close()
            return None, [], 0, "not_found"
        repo_resp.raise_for_status()
        repo_meta = repo_resp.json()
        branch = ref or repo_meta.get("default_branch") or "HEAD"

        commit_resp = self._request(f"{base}/commits/{quote(branch, safe='')}", use_github_auth=True)
        commit_resp.raise_for_status()
        sha = commit_resp.json().get("sha")

        tree_resp = self._request(f"{base}/git/trees/{quote(sha or branch, safe='')}?recursive=1", use_github_auth=True)
        tree_resp.raise_for_status()
        tree = tree_resp.json().get("tree", [])

        candidates: list[tuple[int, int, str, str]] = []
        for entry in tree:
            if entry.get("type") != "blob":
                continue
            path = entry.get("path", "")
            wanted, kind = _is_wanted_repo_file(path)
            if not wanted:
                continue
            size = int(entry.get("size") or 0)
            file_cap = MAX_DATA_FILE_BYTES if kind == "data" else (
                MAX_NOTEBOOK_BYTES if path.lower().endswith(".ipynb") else MAX_SCRIPT_BYTES
            )
            if size <= 0 or size > file_cap:
                continue
            # Priority: .ipynb first (saved outputs!), then .py/.R/.Rmd, then small .csv/.tsv
            prio = 0 if path.lower().endswith(".ipynb") else (1 if kind == "code" else 2)
            candidates.append((prio, size, path, kind))

        candidates.sort(key=lambda t: (t[0], t[1]))
        files: list[str] = []
        total = 0
        dest_resolved = dest_dir.resolve()
        for _prio, size, path, _kind in candidates:
            if len(files) >= self.max_files:
                break
            if total + size > self.max_repo_bytes:
                continue
            rel = _safe_rel_path(path, strip_top_dir=False)
            if rel is None:
                continue
            target = (dest_dir / rel).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep):
                continue
            raw_url = f"https://raw.githubusercontent.com/{owner_repo}/{sha or branch}/{quote(path)}"
            data = self._stream_to_bytes(raw_url, min(size + 4096, self.max_repo_bytes - total))
            if data is None:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            total += len(data)
            files.append(rel.as_posix())
        return sha, files, total, "ok" if files else "no_target_files"

    def _fetch_github_via_partial_clone(
        self, owner_repo: str, ref: str | None, dest_dir: Path
    ) -> tuple[str | None, list[str], int, str]:
        """Use git partial clone (--filter=blob:none --no-checkout) to list all paths in <1s
        with zero REST API quota, then selectively download code & small CSV/TSV files via raw URLs."""
        self._pace("https://github.com/")
        tmp_git = Path(tempfile.mkdtemp(prefix="v11_git_meta_"))
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_TERMINAL_PROMPT": "0",
        }
        try:
            cmd = [
                "git",
                "clone",
                "--quiet",
                "--depth",
                "1",
                "--filter=blob:none",
                "--no-checkout",
            ]
            if ref and not re.fullmatch(r"[0-9a-f]{40}", ref):
                cmd.extend(["--branch", ref])
            cmd.extend([f"https://github.com/{owner_repo}.git", str(tmp_git)])
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=20, check=False)
            if proc.returncode != 0:
                # Retry without --branch in case ref was a tag/path segment
                if ref:
                    shutil.rmtree(tmp_git, ignore_errors=True)
                    tmp_git = Path(tempfile.mkdtemp(prefix="v11_git_meta_"))
                    proc = subprocess.run(
                        [
                            "git",
                            "clone",
                            "--quiet",
                            "--depth",
                            "1",
                            "--filter=blob:none",
                            "--no-checkout",
                            f"https://github.com/{owner_repo}.git",
                            str(tmp_git),
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=20,
                        check=False,
                    )
                if proc.returncode != 0:
                    return None, [], 0, "not_found_or_private"

            sha_proc = subprocess.run(
                ["git", "-C", str(tmp_git), "rev-parse", "HEAD"],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else None
            if sha and not re.fullmatch(r"[0-9a-f]{40}", sha):
                sha = None

            ls_proc = subprocess.run(
                ["git", "-C", str(tmp_git), "ls-tree", "-r", "--name-only", "-z", "HEAD"],
                env=env,
                capture_output=True,
                timeout=15,
                check=False,
            )
            if ls_proc.returncode != 0:
                return sha, [], 0, "ls_tree_failed"
            raw_paths = [p.decode("utf-8", errors="ignore") for p in ls_proc.stdout.split(b"\x00") if p]

            code_paths: list[str] = []
            data_paths: list[str] = []
            for path in raw_paths:
                wanted, kind = _is_wanted_repo_file(path)
                if not wanted:
                    continue
                if kind == "code":
                    code_paths.append(path)
                else:
                    data_paths.append(path)

            # Prioritize notebooks first, then top-level/short-path scripts
            code_paths.sort(key=lambda p: (0 if p.lower().endswith(".ipynb") else 1, len(p), p))
            data_paths.sort(key=lambda p: (len(p), p))
            selected_code = code_paths[: max(1, self.max_files - 5)]
            selected_data = data_paths[: min(5, max(0, self.max_files - len(selected_code)))]

            files: list[str] = []
            total = 0
            dest_resolved = dest_dir.resolve()
            tree_ref = sha or ref or "HEAD"

            # Batch-checkout all code files in ONE multiplexed git packfile request (~0.5s!)
            if selected_code:
                try:
                    co = subprocess.run(
                        ["git", "-C", str(tmp_git), "checkout", "HEAD", "--", *selected_code],
                        env=env,
                        capture_output=True,
                        timeout=25,
                        check=False,
                    )
                    if co.returncode == 0:
                        for path in selected_code:
                            src = tmp_git / path
                            if not src.is_file() or src.is_symlink():
                                continue
                            sz = src.stat().st_size
                            cap = MAX_NOTEBOOK_BYTES if path.lower().endswith(".ipynb") else MAX_SCRIPT_BYTES
                            if sz <= 0 or sz > cap or total + sz > self.max_repo_bytes:
                                continue
                            rel = _safe_rel_path(path, strip_top_dir=False)
                            if rel is None:
                                continue
                            target = (dest_dir / rel).resolve()
                            if not str(target).startswith(str(dest_resolved) + os.sep):
                                continue
                            target.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(src, target)
                            total += sz
                            files.append(rel.as_posix())
                except (OSError, subprocess.SubprocessError):
                    pass
        finally:
            shutil.rmtree(tmp_git, ignore_errors=True)

        # Fetch up to 5 small CSV/TSV files via raw.githubusercontent.com with Content-Length guard
        for path in selected_data:
            if len(files) >= self.max_files or total >= self.max_repo_bytes:
                break
            rel = _safe_rel_path(path, strip_top_dir=False)
            if rel is None:
                continue
            target = (dest_dir / rel).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep):
                continue
            raw_url = f"https://raw.githubusercontent.com/{owner_repo}/{tree_ref}/{quote(path)}"
            data = self._stream_to_bytes(raw_url, min(MAX_DATA_FILE_BYTES, self.max_repo_bytes - total))
            if data is None:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            total += len(data)
            files.append(rel.as_posix())

        return sha, files, total, "ok" if files else "no_target_files"

    def _fetch_github(self, link: dict[str, Any], dest_dir: Path) -> FetchedRepo:
        owner_repo = link["repo_id"]
        ref = link.get("ref")
        url = link["url"]

        # Strategy 1: If authenticated (GITHUB_TOKEN), API tree lets us inspect exact blob sizes
        # before downloading code & small CSVs.
        if self._can_use_github_api():
            try:
                sha, files, total, status = self._fetch_github_via_api(owner_repo, ref, dest_dir)
                return FetchedRepo("github", owner_repo, url, sha, dest_dir, files, total, status)
            except Exception as exc:
                api_err = f"{type(exc).__name__}: {exc}"
        else:
            api_err = None

        # Strategy 2: Fast git partial clone (--filter=blob:none --no-checkout) -> zero REST API quota,
        # <1s tree listing even on multi-GB repos, then selective raw.githubusercontent.com fetch!
        try:
            sha, files, total, status = self._fetch_github_via_partial_clone(owner_repo, ref, dest_dir)
            if status in ("ok", "no_target_files", "not_found_or_private"):
                return FetchedRepo("github", owner_repo, url, sha, dest_dir, files, total, status)
        except Exception as exc:
            api_err = f"{type(exc).__name__}: {exc}"

        # Strategy 3: Fallback to codeload zipball if git binary unavailable
        sha = self._git_ls_remote_sha(owner_repo, ref)
        for zref in ([sha] if sha else ([ref] if ref else ["HEAD", "main", "master"])):
            if not zref:
                continue
            zip_url = f"https://codeload.github.com/{owner_repo}/zip/{quote(zref, safe='')}"
            archive_bytes = self._stream_to_bytes(zip_url, self.max_repo_bytes)
            if archive_bytes:
                try:
                    files, total = self._extract_archive_bytes(
                        archive_bytes,
                        "repo.zip",
                        dest_dir,
                        strip_top_dir=True,
                        budget_remaining=self.max_repo_bytes,
                    )
                    return FetchedRepo(
                        "github",
                        owner_repo,
                        url,
                        sha,
                        dest_dir,
                        files,
                        total,
                        "ok" if files else "no_target_files",
                    )
                except (zipfile.BadZipFile, OSError) as exc:
                    return FetchedRepo("github", owner_repo, url, sha, dest_dir, [], 0, "error", str(exc))

        return FetchedRepo(
            "github",
            owner_repo,
            url,
            sha,
            dest_dir,
            [],
            0,
            "too_large_or_unavailable",
            api_err,
        )

    def _fetch_zenodo(self, link: dict[str, Any], dest_dir: Path) -> FetchedRepo:
        rec_id = link["repo_id"]
        url = link["url"]
        resp = self._request(f"https://zenodo.org/api/records/{rec_id}")
        if resp.status_code == 404:
            resp.close()
            return FetchedRepo("zenodo", rec_id, url, None, dest_dir, [], 0, "not_found")
        resp.raise_for_status()
        record = resp.json()
        version = str(record.get("metadata", {}).get("version") or record.get("id") or rec_id)
        files_out: list[str] = []
        total = 0
        dest_resolved = dest_dir.resolve()

        entries = sorted(
            record.get("files") or [],
            key=lambda f: (0 if Path(f.get("key", "")).suffix.lower() in CODE_EXTENSIONS else 1, f.get("size") or 0),
        )
        for f in entries:
            key = f.get("key") or ""
            size = int(f.get("size") or 0)
            dl_url = (f.get("links") or {}).get("content") or (f.get("links") or {}).get("self")
            if not dl_url:
                continue
            lower = key.lower()
            if lower.endswith((".zip", ".tar.gz", ".tgz")):
                if size and size > self.max_repo_bytes:
                    continue
                data = self._stream_to_bytes(dl_url, self.max_repo_bytes - total)
                if not data:
                    continue
                sub_files, sub_bytes = self._extract_archive_bytes(
                    data, key, dest_dir, strip_top_dir=False, budget_remaining=self.max_repo_bytes - total
                )
                files_out.extend(sub_files)
                total += sub_bytes
            else:
                wanted, kind = _is_wanted_repo_file(key)
                if not wanted:
                    continue
                file_cap = MAX_DATA_FILE_BYTES if kind == "data" else MAX_NOTEBOOK_BYTES
                if size > file_cap or total + size > self.max_repo_bytes:
                    continue
                rel = _safe_rel_path(key, strip_top_dir=False)
                if rel is None:
                    continue
                data = self._stream_to_bytes(dl_url, min(file_cap, self.max_repo_bytes - total))
                if not data:
                    continue
                target = (dest_dir / rel).resolve()
                if not str(target).startswith(str(dest_resolved) + os.sep):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                files_out.append(rel.as_posix())
                total += len(data)
            if len(files_out) >= self.max_files or total >= self.max_repo_bytes:
                break

        return FetchedRepo(
            "zenodo",
            rec_id,
            url,
            f"zenodo:{version}",
            dest_dir,
            files_out,
            total,
            "ok" if files_out else "no_target_files",
        )

    def _fetch_osf(self, link: dict[str, Any], dest_dir: Path) -> FetchedRepo:
        node_id = link["repo_id"]
        url = link["url"]
        pages = [f"https://api.osf.io/v2/nodes/{node_id}/files/osfstorage/"]
        seen: set[str] = set()
        files_out: list[str] = []
        total = 0
        dest_resolved = dest_dir.resolve()

        while pages and len(seen) < 15 and len(files_out) < self.max_files and total < self.max_repo_bytes:
            page_url = pages.pop(0)
            if not page_url or page_url in seen or not page_url.startswith("https://api.osf.io/"):
                continue
            seen.add(page_url)
            resp = self._request(page_url)
            if resp.status_code in (401, 403, 404):
                resp.close()
                break
            resp.raise_for_status()
            payload = resp.json()
            nxt = (payload.get("links") or {}).get("next")
            if nxt:
                pages.append(nxt)
            for item in payload.get("data") or []:
                attrs = item.get("attributes") or {}
                if attrs.get("kind") == "folder":
                    rel_href = (
                        ((item.get("relationships") or {}).get("files") or {})
                        .get("links", {})
                        .get("related", {})
                        .get("href")
                    )
                    if rel_href:
                        pages.append(rel_href)
                    continue
                mat_path = (attrs.get("materialized_path") or attrs.get("name") or "").lstrip("/")
                size = int(attrs.get("size") or 0)
                dl_url = (item.get("links") or {}).get("download")
                if not dl_url or not mat_path:
                    continue
                if mat_path.lower().endswith((".zip", ".tar.gz", ".tgz")):
                    if size and size > self.max_repo_bytes:
                        continue
                    data = self._stream_to_bytes(dl_url, self.max_repo_bytes - total)
                    if not data:
                        continue
                    sub_files, sub_bytes = self._extract_archive_bytes(
                        data, mat_path, dest_dir, strip_top_dir=False, budget_remaining=self.max_repo_bytes - total
                    )
                    files_out.extend(sub_files)
                    total += sub_bytes
                else:
                    wanted, kind = _is_wanted_repo_file(mat_path)
                    if not wanted:
                        continue
                    file_cap = MAX_DATA_FILE_BYTES if kind == "data" else MAX_NOTEBOOK_BYTES
                    if size > file_cap or total + size > self.max_repo_bytes:
                        continue
                    rel = _safe_rel_path(mat_path, strip_top_dir=False)
                    if rel is None:
                        continue
                    data = self._stream_to_bytes(dl_url, min(file_cap, self.max_repo_bytes - total))
                    if not data:
                        continue
                    target = (dest_dir / rel).resolve()
                    if not str(target).startswith(str(dest_resolved) + os.sep):
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    files_out.append(rel.as_posix())
                    total += len(data)

        return FetchedRepo(
            "osf",
            node_id,
            url,
            f"osf:{node_id}",
            dest_dir,
            files_out,
            total,
            "ok" if files_out else "no_target_files",
        )

    def _fetch_dryad(self, link: dict[str, Any], dest_dir: Path) -> FetchedRepo:
        doi = link["repo_id"]
        url = link["url"]
        encoded = quote(f"doi:{doi}", safe="")
        resp = self._request(f"https://datadryad.org/api/v2/datasets/{encoded}/versions")
        if resp.status_code in (401, 403, 404):
            resp.close()
            return FetchedRepo("dryad", doi, url, None, dest_dir, [], 0, f"http_{resp.status_code}")
        resp.raise_for_status()
        versions = ((resp.json().get("_embedded") or {}).get("stash:versions")) or []
        if not versions:
            return FetchedRepo("dryad", doi, url, None, dest_dir, [], 0, "no_versions")
        latest = versions[-1]
        files_href = ((latest.get("_links") or {}).get("stash:files") or {}).get("href")
        if not files_href:
            return FetchedRepo("dryad", doi, url, None, dest_dir, [], 0, "no_files")
        if files_href.startswith("/"):
            files_href = "https://datadryad.org" + files_href
        fresp = self._request(files_href)
        if fresp.status_code != 200:
            fresp.close()
            return FetchedRepo("dryad", doi, url, None, dest_dir, [], 0, f"http_{fresp.status_code}")
        entries = ((fresp.json().get("_embedded") or {}).get("stash:files")) or []
        files_out: list[str] = []
        total = 0
        dest_resolved = dest_dir.resolve()
        for entry in entries:
            path = entry.get("path") or ""
            size = int(entry.get("size") or 0)
            dl_href = ((entry.get("_links") or {}).get("stash:download") or {}).get("href")
            if not dl_href:
                continue
            if dl_href.startswith("/"):
                dl_href = "https://datadryad.org" + dl_href
            if path.lower().endswith((".zip", ".tar.gz", ".tgz")):
                if size and size > self.max_repo_bytes:
                    continue
                data = self._stream_to_bytes(dl_href, self.max_repo_bytes - total)
                if not data:
                    continue
                sub_files, sub_bytes = self._extract_archive_bytes(
                    data, path, dest_dir, strip_top_dir=False, budget_remaining=self.max_repo_bytes - total
                )
                files_out.extend(sub_files)
                total += sub_bytes
            else:
                wanted, kind = _is_wanted_repo_file(path)
                if not wanted:
                    continue
                file_cap = MAX_DATA_FILE_BYTES if kind == "data" else MAX_NOTEBOOK_BYTES
                if size > file_cap or total + size > self.max_repo_bytes:
                    continue
                rel = _safe_rel_path(path, strip_top_dir=False)
                if rel is None:
                    continue
                data = self._stream_to_bytes(dl_href, min(file_cap, self.max_repo_bytes - total))
                if not data:
                    continue
                target = (dest_dir / rel).resolve()
                if not str(target).startswith(str(dest_resolved) + os.sep):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                files_out.append(rel.as_posix())
                total += len(data)
        return FetchedRepo(
            "dryad",
            doi,
            url,
            f"dryad:{doi}",
            dest_dir,
            files_out,
            total,
            "ok" if files_out else "no_target_files",
        )

    def fetch_repo(self, paper_id: str, link: dict[str, Any], *, force_refresh: bool = False) -> FetchedRepo:
        safe_paper = re.sub(r"[^A-Za-z0-9._-]", "_", paper_id)
        safe_slug = re.sub(r"[^A-Za-z0-9._-]", "_", f"{link['provider']}__{link['repo_id']}")[:120]
        repo_dir = self.cache_dir / safe_paper / safe_slug
        manifest_path = repo_dir / ".v11_manifest.json"

        if not force_refresh and manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                return FetchedRepo(
                    provider=manifest["provider"],
                    repo_id=manifest["repo_id"],
                    repo_url=manifest["repo_url"],
                    commit_sha=manifest.get("commit_sha"),
                    local_dir=repo_dir,
                    files=manifest.get("files", []),
                    total_bytes=int(manifest.get("total_bytes", 0)),
                    status=manifest.get("status", "ok"),
                    error=manifest.get("error"),
                    from_cache=True,
                )
            except (ValueError, KeyError, OSError):
                pass

        if repo_dir.exists():
            shutil.rmtree(repo_dir, ignore_errors=True)
        repo_dir.mkdir(parents=True, exist_ok=True)

        provider = link["provider"]
        try:
            if provider == "github":
                res = self._fetch_github(link, repo_dir)
            elif provider == "zenodo":
                res = self._fetch_zenodo(link, repo_dir)
            elif provider == "osf":
                res = self._fetch_osf(link, repo_dir)
            elif provider == "dryad":
                res = self._fetch_dryad(link, repo_dir)
            else:
                res = FetchedRepo(provider, link["repo_id"], link["url"], None, repo_dir, [], 0, "unsupported")
        except Exception as exc:
            res = FetchedRepo(provider, link["repo_id"], link["url"], None, repo_dir, [], 0, "error", f"{type(exc).__name__}: {exc}")

        try:
            manifest_path.write_text(
                json.dumps(
                    {
                        "provider": res.provider,
                        "repo_id": res.repo_id,
                        "repo_url": res.repo_url,
                        "commit_sha": res.commit_sha,
                        "files": res.files,
                        "total_bytes": res.total_bytes,
                        "status": res.status,
                        "error": res.error,
                        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass
        return res


# ---------------------------------------------------------------------------
# Shared Code Extraction Helpers (.py, .ipynb, .R, .Rmd)
# ---------------------------------------------------------------------------


def _sanitize_ipython_cell(source: str) -> str:
    """Neutralize Jupyter magics (%time, %%bash, !pip, ?help) while preserving 1-to-1 line count."""
    out_lines: list[str] = []
    lines = source.splitlines()
    if lines and lines[0].lstrip().startswith("%%"):
        # Whole cell magic (e.g., %%bash, %%R, %%writefile) -> comment out entire cell
        return "\n".join(f"# {line}" for line in lines)
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith(("%", "!")) or stripped.endswith("?") and not stripped.startswith("#"):
            indent = line[: len(line) - len(stripped)]
            out_lines.append(f"{indent}# magic: {stripped}")
        else:
            out_lines.append(line)
    return "\n".join(out_lines)


def _extract_notebook_python(raw_text: str) -> tuple[str, list[tuple[int, int, int]]] | None:
    """Concatenate code cells from `.ipynb` and return (python_source, [(start_line, end_line, cell_idx)])."""
    try:
        nb = json.loads(raw_text)
    except (ValueError, TypeError):
        return None
    cells = nb.get("cells")
    if not isinstance(cells, list):
        return None
    chunks: list[str] = []
    line_map: list[tuple[int, int, int]] = []
    cur_line = 1
    for idx, cell in enumerate(cells):
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        src = cell.get("source", "")
        if isinstance(src, list):
            src = "".join(src)
        if not isinstance(src, str) or not src.strip():
            continue
        clean = _sanitize_ipython_cell(src)
        n_lines = len(clean.splitlines())
        chunks.append(clean)
        line_map.append((cur_line, cur_line + n_lines - 1, idx))
        cur_line += n_lines + 1  # +1 for joining newline separator
    return ("\n\n".join(chunks), line_map)


def _extract_rmd_r_chunks(raw_text: str) -> list[tuple[int, str]]:
    """Return list of (physical_line_no, code_line) inside `{r ...}` chunks of an Rmd file."""
    in_r = False
    out: list[tuple[int, str]] = []
    for i, line in enumerate(raw_text.splitlines(), 1):
        s = line.strip()
        if s.startswith("```"):
            if not in_r and re.match(r"```\s*\{[rR]\b", s):
                in_r = True
            elif in_r:
                in_r = False
            continue
        if in_r:
            out.append((i, line))
    return out


def _snippet(lines: list[str], start: int, end: int, pad: int = 2) -> str:
    lo = max(0, start - 1 - pad)
    hi = min(len(lines), end + pad)
    numbered = [f"{ln}: {lines[ln - 1]}" for ln in range(lo + 1, hi + 1)]
    return "\n".join(numbered)[:1200]


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _dotted_name(node: ast.AST) -> str:
    parts: list[str] = []
    cur: ast.AST | None = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    return ".".join(reversed(parts))


def _root_var_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Subscript):
        return _root_var_name(node.value)
    if isinstance(node, ast.Attribute):
        # e.g. X.values, X.to_numpy()
        if node.attr in ("values", "T"):
            return _root_var_name(node.value)
        return _root_var_name(node.value)
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute) and node.func.attr in (
            "copy",
            "to_numpy",
            "astype",
            "reshape",
            "fillna",
            "dropna",
            "reset_index",
        ):
            return _root_var_name(node.func.value)
        if _call_name(node.func) in ("array", "asarray", "DataFrame", "float32", "float64"):
            if node.args:
                return _root_var_name(node.args[0])
    return None


def _is_test_var_name(name: str) -> bool:
    low = name.lower()
    if "train" in low and "test" in low:
        return False
    return bool(
        re.fullmatch(
            r"(?:x|y|df|data|feat|features|inputs|labels|target|dataset|mat|matrix|emb)?_?(?:test|te|holdout|ext_val|external_val)(?:_?(?:x|y|df|data|feat|features|scaled|norm|std|imp|pca|sel|set|mat))?",
            low,
        )
    )


def _is_train_var_name(name: str) -> bool:
    low = name.lower()
    if "test" in low or "val" in low:
        return False
    return bool(
        re.search(r"(?:^|_)(?:train|tr|training)(?:_|$)", low)
    )


# ---------------------------------------------------------------------------
# 3. Detector 1: batch_v11/code_train_test_leakage
# ---------------------------------------------------------------------------

# Strictly data-dependent (distribution- or label-dependent) transformers/resamplers/selectors.
# Intentionally EXCLUDES row-wise/stateless ops (Normalizer, Binarizer, PolynomialFeatures,
# FunctionTransformer) and category-schema encoders (OneHotEncoder, LabelEncoder) for zero FPs.
LEAKY_TRANSFORMERS = frozenset(
    {
        # Scalers & distributional transformers
        "StandardScaler",
        "MinMaxScaler",
        "MaxAbsScaler",
        "RobustScaler",
        "QuantileTransformer",
        "PowerTransformer",
        # Imputers
        "SimpleImputer",
        "KNNImputer",
        "IterativeImputer",
        "Imputer",
        # Dimensionality reduction
        "PCA",
        "TruncatedSVD",
        "IncrementalPCA",
        "KernelPCA",
        "FastICA",
        "FactorAnalysis",
        "NMF",
        "LinearDiscriminantAnalysis",
        "PLSRegression",
        "UMAP",
        # Feature selectors (supervised / variance-dependent)
        "SelectKBest",
        "SelectPercentile",
        "SelectFromModel",
        "RFE",
        "RFECV",
        "VarianceThreshold",
        "SequentialFeatureSelector",
        "GenericUnivariateSelect",
        "SelectFpr",
        "SelectFdr",
        "SelectFwe",
        # Oversamplers / undersamplers (SMOTE before split is catastrophic leakage!)
        "SMOTE",
        "ADASYN",
        "BorderlineSMOTE",
        "SVMSMOTE",
        "SMOTENC",
        "SMOTEN",
        "SMOTEENN",
        "SMOTETomek",
        "RandomOverSampler",
        "KMeansSMOTE",
        # Corpus / target encoders
        "TargetEncoder",
        "TfidfVectorizer",
    }
)

SUPERVISED_SELECTORS_AND_TUNERS = frozenset(
    {
        "SelectKBest",
        "SelectPercentile",
        "SelectFromModel",
        "RFE",
        "RFECV",
        "SequentialFeatureSelector",
        "GenericUnivariateSelect",
        "SelectFpr",
        "SelectFdr",
        "SelectFwe",
        "GridSearchCV",
        "RandomizedSearchCV",
        "HalvingGridSearchCV",
        "HalvingRandomSearchCV",
        "BayesSearchCV",
        "LassoCV",
        "ElasticNetCV",
    }
)

FUNCTIONAL_SCALERS = frozenset(
    {
        "scale",
        "minmax_scale",
        "robust_scale",
        "maxabs_scale",
        "quantile_transform",
        "power_transform",
    }
)

PIPELINE_CONSTRUCTORS = frozenset(
    {
        "Pipeline",
        "make_pipeline",
        "ImbPipeline",
        "ColumnTransformer",
        "make_column_transformer",
        "FeatureUnion",
        "make_union",
    }
)

SPLIT_FUNCTIONS = frozenset({"train_test_split", "StratifiedShuffleSplit", "ShuffleSplit"})
CV_EVAL_FUNCTIONS = frozenset({"cross_val_score", "cross_validate", "cross_val_predict", "permutation_test_score"})
CV_SPLITTER_CLASSES = frozenset(
    {
        "KFold",
        "StratifiedKFold",
        "RepeatedKFold",
        "RepeatedStratifiedKFold",
        "GroupKFold",
        "StratifiedGroupKFold",
        "LeaveOneOut",
        "LeavePOut",
        "ShuffleSplit",
        "StratifiedShuffleSplit",
        "TimeSeriesSplit",
    }
)


def _collect_imports(tree: ast.AST) -> dict[str, str]:
    """Map local alias -> canonical symbol name."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                aliases[alias.asname or alias.name] = alias.name
    return aliases


def _resolve_symbol(name: str | None, imports: dict[str, str]) -> str:
    if not name:
        return ""
    return imports.get(name, name)


def _is_global_zscore_expr(expr: ast.AST) -> str | None:
    """Detect `(X - X.mean()) / X.std()` or `(X - np.mean(X, axis=0)) / np.std(X, axis=0)`."""
    if not isinstance(expr, ast.BinOp) or not isinstance(expr.op, ast.Div):
        return None
    if not isinstance(expr.left, ast.BinOp) or not isinstance(expr.left.op, ast.Sub):
        return None
    base_var = _root_var_name(expr.left.left)
    if not base_var:
        return None

    def _is_col_stat_of(node: ast.AST, stat_names: tuple[str, ...]) -> bool:
        if not isinstance(node, ast.Call):
            return False
        fname = _call_name(node.func)
        if fname not in stat_names:
            return False
        # Reject explicit row-wise normalization (axis=1 or axis=-1)
        for kw in node.keywords:
            if kw.arg == "axis" and isinstance(kw.value, ast.Constant) and kw.value.value in (1, -1):
                return False
        if isinstance(node.func, ast.Attribute) and _root_var_name(node.func.value) == base_var:
            return True
        if node.args and _root_var_name(node.args[0]) == base_var:
            return True
        return False

    if _is_col_stat_of(expr.left.right, ("mean", "nanmean", "min", "nanmin")) and _is_col_stat_of(
        expr.right, ("std", "nanstd", "ptp")
    ):
        return base_var
    return None


def _analyze_python_scope_leakage(
    stmts: list[ast.stmt],
    imports: dict[str, str],
    lines: list[str],
    file_path: str,
    repo_meta: dict[str, Any],
    scope_name: str,
) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, int]] = set()

    obj_types: dict[str, str] = {}  # var -> class name
    tainted_vars: dict[str, dict[str, Any]] = {}  # var -> leakage info
    fit_on_full: dict[str, dict[str, Any]] = {}  # transformer var -> {cls, data_var, line}
    test_vars: set[str] = set()
    train_vars: set[str] = set()
    # Target-in-features tracking
    target_cols: dict[str, tuple[str, str, int]] = {}  # y_var -> (df_var, col_name, line)
    df_aliases: dict[str, tuple[str, set[str], set[str] | None, int]] = {}
    # x_var -> (source_df, dropped_cols, explicit_cols_or_None, line)

    def _emit(
        subtype: str,
        line_start: int,
        line_end: int,
        summary: str,
        details: dict[str, Any],
        score: float = 0.96,
    ) -> None:
        key = (subtype, line_start)
        if key in seen_keys:
            return
        seen_keys.add(key)
        hits.append(
            {
                "rule": "code_train_test_leakage",
                "module": "repo_code_v11",
                "scanner_name": "batch_v11/code_train_test_leakage",
                "score": score,
                "severity": "critical" if subtype in ("fit_on_test_set", "target_in_features") else "high",
                "summary": summary,
                "leakage_subtype": subtype,
                "scope": scope_name,
                "file_path": file_path,
                "line_start": line_start,
                "line_end": line_end,
                "code_snippet": _snippet(lines, line_start, line_end),
                **repo_meta,
                **details,
            }
        )

    def _resolve_transformer_call(call: ast.Call) -> tuple[str | None, str | None, str | None]:
        """Return (obj_var, cls_name, method_name) if call invokes fit/fit_transform/fit_resample/transform."""
        if not isinstance(call.func, ast.Attribute):
            return None, None, None
        method = call.func.attr
        if method not in ("fit", "fit_transform", "fit_resample", "transform"):
            return None, None, None
        recv = call.func.value
        if isinstance(recv, ast.Name):
            cls = obj_types.get(recv.id)
            return recv.id, cls, method
        if isinstance(recv, ast.Call):
            cls = _resolve_symbol(_call_name(recv.func), imports)
            return None, cls, method
        return None, None, None

    def _extract_assigned_names(target: ast.AST) -> list[str]:
        if isinstance(target, ast.Name):
            return [target.id]
        if isinstance(target, (ast.Tuple, ast.List)):
            out: list[str] = []
            for elt in target.elts:
                out.extend(_extract_assigned_names(elt))
            return out
        return []

    def _check_call(call: ast.Call, lineno: int, end_lineno: int, in_cv_loop: bool, assign_targets: list[str]) -> None:
        fname = _resolve_symbol(_call_name(call.func), imports)
        dotted = _dotted_name(call.func)

        # 1) Track constructors (transformers, splitters, pipelines, grid searches)
        if fname in PIPELINE_CONSTRUCTORS:
            for t in assign_targets:
                obj_types[t] = "Pipeline"
            return

        if fname in LEAKY_TRANSFORMERS or fname in SUPERVISED_SELECTORS_AND_TUNERS or fname in CV_SPLITTER_CLASSES:
            # Make sure it's not an argument inside a Pipeline([...]) — here we only assign top-level RHS
            for t in assign_targets:
                obj_types[t] = fname

        # 2) Functional preprocessing calls like sklearn.preprocessing.scale(X)
        if fname in FUNCTIONAL_SCALERS and call.args:
            arg_var = _root_var_name(call.args[0])
            if arg_var and not in_cv_loop and not _is_train_var_name(arg_var):
                if arg_var in test_vars or _is_test_var_name(arg_var):
                    _emit(
                        "fit_on_test_set",
                        lineno,
                        end_lineno,
                        f"Functional scaler `{fname}({arg_var})` applied independently to test set `{arg_var}`",
                        {"operation": fname, "test_var": arg_var},
                    )
                else:
                    for t in assign_targets:
                        tainted_vars[t] = {
                            "op": fname,
                            "transformer": fname,
                            "source_var": arg_var,
                            "fit_line": lineno,
                        }

        # 3) Transformer / Resampler / Selector / Tuner / Model method calls
        obj_var, cls_name, method = _resolve_transformer_call(call)
        if method in ("fit", "fit_transform", "fit_resample") and call.args:
            first_arg_var = _root_var_name(call.args[0])
            second_arg_var = _root_var_name(call.args[1]) if len(call.args) >= 2 else None

            # Check A: fit / fit_transform / fit_resample on a TEST set variable!
            if first_arg_var and (first_arg_var in test_vars or _is_test_var_name(first_arg_var)):
                # Only skip if it's clearly a Pipeline? No, even Pipeline.fit(X_test) is test leakage!
                # Skip benign dummy/plotting objects (only flag known transformers/models or fit_transform/fit_resample)
                if (
                    method in ("fit_transform", "fit_resample")
                    or cls_name in LEAKY_TRANSFORMERS
                    or cls_name in SUPERVISED_SELECTORS_AND_TUNERS
                    or cls_name == "Pipeline"
                    or (
                        method == "fit"
                        and second_arg_var is not None
                        and (second_arg_var in test_vars or _is_test_var_name(second_arg_var))
                    )
                ):
                    _emit(
                        "fit_on_test_set",
                        lineno,
                        end_lineno,
                        f"`{dotted}({first_arg_var}, ...)` fits parameters directly on test set `{first_arg_var}`",
                        {
                            "operation": f"{cls_name or obj_var or 'estimator'}.{method}",
                            "test_var": first_arg_var,
                        },
                        score=0.98,
                    )

            # Check B: Target column left inside feature matrix X when calling model.fit(X, y)
            if method == "fit" and first_arg_var and second_arg_var:
                _check_target_in_features(first_arg_var, second_arg_var, lineno, end_lineno, f"{dotted}")

            # Check C: Leaky transformer/resampler/selector fit_transform / fit_resample BEFORE split
            if (
                not in_cv_loop
                and cls_name in LEAKY_TRANSFORMERS
                and first_arg_var
                and first_arg_var not in train_vars
                and not _is_train_var_name(first_arg_var)
                and first_arg_var not in test_vars
                and not _is_test_var_name(first_arg_var)
            ):
                if method in ("fit_transform", "fit_resample"):
                    if assign_targets:
                        tainted_vars[assign_targets[0]] = {
                            "op": f"{cls_name}.{method}",
                            "transformer": cls_name,
                            "source_var": first_arg_var,
                            "fit_line": lineno,
                        }
                    else:
                        tainted_vars[first_arg_var] = {
                            "op": f"{cls_name}.{method}",
                            "transformer": cls_name,
                            "source_var": first_arg_var,
                            "fit_line": lineno,
                        }
                elif method == "fit":
                    target_obj = obj_var or (assign_targets[0] if assign_targets else None)
                    if target_obj:
                        fit_on_full[target_obj] = {
                            "op": f"{cls_name}.fit",
                            "transformer": cls_name,
                            "source_var": first_arg_var,
                            "fit_line": lineno,
                        }
                        if not obj_var:
                            obj_types[target_obj] = cls_name

            # Check D: Supervised feature selector / GridSearchCV fit on full (X, y) before split
            if (
                not in_cv_loop
                and cls_name in SUPERVISED_SELECTORS_AND_TUNERS
                and first_arg_var
                and first_arg_var not in train_vars
                and not _is_train_var_name(first_arg_var)
                and first_arg_var not in test_vars
                and not _is_test_var_name(first_arg_var)
                and obj_var
            ):
                fit_on_full[obj_var] = {
                    "op": f"{cls_name}.{method}",
                    "transformer": cls_name,
                    "source_var": first_arg_var,
                    "fit_line": lineno,
                    "is_tuner": cls_name not in LEAKY_TRANSFORMERS,
                }

        # Track `X_scaled = scaler.transform(X)` where `scaler` was fit on full `X`
        if method == "transform" and obj_var in fit_on_full and call.args and not in_cv_loop:
            arg_var = _root_var_name(call.args[0])
            fit_info = fit_on_full[obj_var]
            if arg_var == fit_info["source_var"]:
                for t in assign_targets:
                    tainted_vars[t] = dict(fit_info)

        # 4) Split / CV sinks! Check if any tainted variable flows into train_test_split / CV / GridSearchCV
        is_split = fname in SPLIT_FUNCTIONS
        is_cv_eval = fname in CV_EVAL_FUNCTIONS
        is_cv_split = (
            isinstance(call.func, ast.Attribute)
            and call.func.attr == "split"
            and (
                (isinstance(call.func.value, ast.Name) and obj_types.get(call.func.value.id) in CV_SPLITTER_CLASSES)
                or (
                    isinstance(call.func.value, ast.Call)
                    and _resolve_symbol(_call_name(call.func.value.func), imports) in CV_SPLITTER_CLASSES
                )
            )
        )
        is_tuner_fit = (
            method == "fit"
            and cls_name in {"GridSearchCV", "RandomizedSearchCV", "HalvingGridSearchCV", "BayesSearchCV"}
        )

        if is_split:
            # Record train/test unpack targets: X_train, X_test[, y_train, y_test] = train_test_split(...)
            if len(assign_targets) >= 2:
                train_vars.add(assign_targets[0])
                test_vars.add(assign_targets[1])
            if len(assign_targets) >= 4:
                train_vars.add(assign_targets[2])
                test_vars.add(assign_targets[3])

            # Check target-in-features on train_test_split(X, y)
            if len(call.args) >= 2:
                x_arg = _root_var_name(call.args[0])
                y_arg = _root_var_name(call.args[1])
                if x_arg and y_arg:
                    _check_target_in_features(x_arg, y_arg, lineno, end_lineno, "train_test_split")

        if is_split or is_cv_eval or is_cv_split or is_tuner_fit:
            data_args = call.args[1:] if is_cv_eval else call.args
            for arg in data_args[:2]:
                arg_var = _root_var_name(arg)
                if not arg_var:
                    continue
                if arg_var in tainted_vars:
                    info = tainted_vars[arg_var]
                    sink_label = fname if (is_split or is_cv_eval) else (
                        f"{cls_name}.fit" if is_tuner_fit else f"{dotted}"
                    )
                    _emit(
                        "pre_split_fit_transform",
                        info["fit_line"],
                        end_lineno,
                        f"Data leakage: `{info['op']}` fit on `{info['source_var']}` (line {info['fit_line']}) "
                        f"before `{sink_label}({arg_var}, ...)` (line {lineno})",
                        {
                            "leakage_transformer": info["transformer"],
                            "leakage_operation": info["op"],
                            "fit_line": info["fit_line"],
                            "split_line": lineno,
                            "split_sink": sink_label,
                            "leaked_var": arg_var,
                        },
                        score=0.97,
                    )
                elif not is_tuner_fit:
                    # Only flag prior `.fit(X)` on full data when an ACTUAL split/CV sink
                    # (`train_test_split`, `cross_val_score`, `KFold.split`) follows — never
                    # on sequential coordinate-descent `GridSearchCV.fit` calls!
                    for t_var, info in list(fit_on_full.items()):
                        if info["source_var"] == arg_var and info["fit_line"] < lineno:
                            subtype = (
                                "full_dataset_tuning_before_split"
                                if info.get("is_tuner") or info["transformer"] in SUPERVISED_SELECTORS_AND_TUNERS
                                else "pre_split_fit_transform"
                            )
                            sink_label = fname if (is_split or is_cv_eval) else dotted
                            _emit(
                                subtype,
                                info["fit_line"],
                                end_lineno,
                                f"Data leakage: `{t_var}` (`{info['op']}`) fit on full `{arg_var}` "
                                f"(line {info['fit_line']}) before `{sink_label}({arg_var}, ...)` (line {lineno})",
                                {
                                    "leakage_transformer": info["transformer"],
                                    "leakage_operation": info["op"],
                                    "fit_line": info["fit_line"],
                                    "split_line": lineno,
                                    "split_sink": sink_label,
                                    "leaked_var": arg_var,
                                },
                                score=0.96,
                            )

    def _check_target_in_features(
        x_var: str, y_var: str, lineno: int, end_lineno: int, sink_name: str
    ) -> None:
        if y_var not in target_cols or x_var not in df_aliases:
            return
        y_df, target_col, y_line = target_cols[y_var]
        x_df, dropped, explicit_cols, x_line = df_aliases[x_var]
        if x_df != y_df:
            return
        if explicit_cols is not None:
            if target_col in explicit_cols and target_col not in dropped:
                _emit(
                    "target_in_features",
                    min(x_line, y_line),
                    end_lineno,
                    f"Target column `{target_col}` explicitly included in feature matrix `{x_var}` "
                    f"passed to `{sink_name}({x_var}, {y_var})`",
                    {
                        "target_column": target_col,
                        "feature_var": x_var,
                        "target_var": y_var,
                        "sink": sink_name,
                    },
                    score=0.99,
                )
        else:
            # X = df (whole dataframe) with no drop of target_col
            if target_col not in dropped:
                _emit(
                    "target_in_features",
                    min(x_line, y_line),
                    end_lineno,
                    f"Whole DataFrame `{y_df}` assigned to `{x_var}` without dropping target column "
                    f"`{target_col}` before `{sink_name}({x_var}, {y_var})`",
                    {
                        "target_column": target_col,
                        "feature_var": x_var,
                        "target_var": y_var,
                        "sink": sink_name,
                    },
                    score=0.97,
                )

    def _track_dataframe_assignment(lhs: str, rhs: ast.AST, lineno: int) -> None:
        # 1) y = df["target"]
        if (
            isinstance(rhs, ast.Subscript)
            and isinstance(rhs.value, ast.Name)
            and isinstance(rhs.slice, ast.Constant)
            and isinstance(rhs.slice.value, str)
        ):
            target_cols[lhs] = (rhs.value.id, rhs.slice.value, lineno)
            return

        # 2) X = df[["f1", "f2", "target"]]
        if (
            isinstance(rhs, ast.Subscript)
            and isinstance(rhs.value, ast.Name)
            and isinstance(rhs.slice, ast.List)
            and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in rhs.slice.elts)
        ):
            cols = {e.value for e in rhs.slice.elts if isinstance(e, ast.Constant)}
            df_aliases[lhs] = (rhs.value.id, set(), cols, lineno)
            return

        # 3) X = df.drop(...) -> mark dropped columns cleanly so we NEVER FP!
        if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute) and rhs.func.attr == "drop":
            src = _root_var_name(rhs.func.value)
            if src:
                dropped: set[str] = set()
                for arg in list(rhs.args) + [kw.value for kw in rhs.keywords if kw.arg in ("columns", "labels")]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        dropped.add(arg.value)
                    elif isinstance(arg, (ast.List, ast.Tuple, ast.Set)):
                        for elt in arg.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                dropped.add(elt.value)
                base_df, prev_dropped, prev_cols, _ = df_aliases.get(src, (src, set(), None, lineno))
                df_aliases[lhs] = (base_df, prev_dropped | dropped, prev_cols, lineno)
            return

        # 4) X = df or X = df.copy()
        if isinstance(rhs, ast.Name):
            if rhs.id in df_aliases:
                df_aliases[lhs] = df_aliases[rhs.id]
            else:
                df_aliases[lhs] = (rhs.id, set(), None, lineno)
        elif (
            isinstance(rhs, ast.Call)
            and isinstance(rhs.func, ast.Attribute)
            and rhs.func.attr == "copy"
            and isinstance(rhs.func.value, ast.Name)
        ):
            src = rhs.func.value.id
            df_aliases[lhs] = df_aliases.get(src, (src, set(), None, lineno))

    def _walk_block(block: list[ast.stmt], in_cv_loop: bool = False) -> None:
        for stmt in block:
            # Skip nested function/class definitions here — they are analyzed in their own isolated scopes
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue

            lineno = getattr(stmt, "lineno", 1)
            end_lineno = getattr(stmt, "end_lineno", lineno) or lineno

            if isinstance(stmt, ast.Delete):
                for tgt in stmt.targets:
                    if (
                        isinstance(tgt, ast.Subscript)
                        and isinstance(tgt.value, ast.Name)
                        and isinstance(tgt.slice, ast.Constant)
                        and isinstance(tgt.slice.value, str)
                    ):
                        src = tgt.value.id
                        base_df, prev_dropped, prev_cols, ln = df_aliases.get(src, (src, set(), None, lineno))
                        df_aliases[src] = (base_df, prev_dropped | {tgt.slice.value}, prev_cols, ln)
                continue

            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                targets = (
                    _extract_assigned_names(stmt.targets[0])
                    if isinstance(stmt, ast.Assign) and stmt.targets
                    else (_extract_assigned_names(stmt.target) if isinstance(stmt, ast.AnnAssign) else [])
                )
                rhs = stmt.value
                if rhs is None:
                    continue

                # Check df.pop("target") mutating df in-place
                if (
                    isinstance(rhs, ast.Call)
                    and isinstance(rhs.func, ast.Attribute)
                    and rhs.func.attr == "pop"
                    and isinstance(rhs.func.value, ast.Name)
                    and rhs.args
                    and isinstance(rhs.args[0], ast.Constant)
                    and isinstance(rhs.args[0].value, str)
                ):
                    src = rhs.func.value.id
                    col = rhs.args[0].value
                    base_df, prev_dropped, prev_cols, ln = df_aliases.get(src, (src, set(), None, lineno))
                    df_aliases[src] = (base_df, prev_dropped | {col}, prev_cols, ln)
                    continue

                if len(targets) == 1:
                    _track_dataframe_assignment(targets[0], rhs, lineno)
                    # Propagate taint through simple aliases and DataFrame composition (.merge/.join/pd.concat)
                    rhs_root = _root_var_name(rhs)
                    if rhs_root in tainted_vars and not isinstance(rhs, ast.Call):
                        tainted_vars[targets[0]] = tainted_vars[rhs_root]
                    elif isinstance(rhs, ast.Call):
                        rhs_fn = _call_name(rhs.func) or ""
                        if rhs_fn in ("merge", "join", "assign", "reindex", "fillna", "dropna", "loc", "iloc"):
                            recv_root = _root_var_name(rhs.func.value) if isinstance(rhs.func, ast.Attribute) else None
                            if recv_root in tainted_vars:
                                tainted_vars[targets[0]] = tainted_vars[recv_root]
                        elif rhs_fn == "concat" and rhs.args and isinstance(rhs.args[0], (ast.List, ast.Tuple)):
                            for elt in rhs.args[0].elts:
                                eroot = _root_var_name(elt)
                                if eroot in tainted_vars:
                                    tainted_vars[targets[0]] = tainted_vars[eroot]
                                    break
                    # Check manual global z-score: X = (X - X.mean()) / X.std()
                    z_src = _is_global_zscore_expr(rhs)
                    if z_src and not in_cv_loop and not _is_train_var_name(z_src) and not _is_test_var_name(z_src):
                        tainted_vars[targets[0]] = {
                            "op": "global_zscore_standardization",
                            "transformer": "ManualGlobalScaler",
                            "source_var": z_src,
                            "fit_line": lineno,
                        }
                    # Track X_te = X[test_idx] inside CV loop
                    if (
                        in_cv_loop
                        and isinstance(rhs, ast.Subscript)
                        and any(
                            isinstance(n, ast.Name) and re.search(r"test|val|te", n.id, re.IGNORECASE)
                            for n in ast.walk(rhs.slice)
                        )
                    ):
                        test_vars.add(targets[0])
                    elif (
                        in_cv_loop
                        and isinstance(rhs, ast.Subscript)
                        and any(
                            isinstance(n, ast.Name) and re.search(r"train|tr", n.id, re.IGNORECASE)
                            for n in ast.walk(rhs.slice)
                        )
                    ):
                        train_vars.add(targets[0])

                # Check wrapper constructors like `X_s = pd.DataFrame(scaler.fit_transform(X), ...)`
                # so wrapped pre-split fit_transform calls still propagate taint to `targets[0]`.
                unwrapped_call = rhs
                if (
                    isinstance(rhs, ast.Call)
                    and (_call_name(rhs.func) in ("DataFrame", "array", "asarray"))
                    and rhs.args
                    and isinstance(rhs.args[0], ast.Call)
                ):
                    unwrapped_call = rhs.args[0]

                if isinstance(unwrapped_call, ast.Call):
                    _check_call(unwrapped_call, lineno, end_lineno, in_cv_loop, targets)
                else:
                    for sub in ast.walk(rhs):
                        if isinstance(sub, ast.Call):
                            _check_call(sub, getattr(sub, "lineno", lineno), getattr(sub, "end_lineno", end_lineno) or end_lineno, in_cv_loop, [])

            elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                _check_call(stmt.value, lineno, end_lineno, in_cv_loop, [])

            elif isinstance(stmt, ast.For):
                loop_is_cv = in_cv_loop
                iter_node = stmt.iter
                # Unwrap enumerate(...)
                if isinstance(iter_node, ast.Call) and _call_name(iter_node.func) == "enumerate" and iter_node.args:
                    iter_node = iter_node.args[0]
                if isinstance(iter_node, ast.Call):
                    _check_call(iter_node, lineno, getattr(iter_node, "end_lineno", lineno) or lineno, in_cv_loop, [])
                    if isinstance(iter_node.func, ast.Attribute) and iter_node.func.attr == "split":
                        loop_is_cv = True
                _walk_block(stmt.body, in_cv_loop=loop_is_cv)
                if stmt.orelse:
                    _walk_block(stmt.orelse, in_cv_loop=in_cv_loop)

            elif isinstance(stmt, ast.If):
                _walk_block(stmt.body, in_cv_loop=in_cv_loop)
                if stmt.orelse:
                    _walk_block(stmt.orelse, in_cv_loop=in_cv_loop)

            elif isinstance(stmt, ast.With):
                _walk_block(stmt.body, in_cv_loop=in_cv_loop)

            elif isinstance(stmt, ast.Try):
                _walk_block(stmt.body, in_cv_loop=in_cv_loop)
                for h in stmt.handlers:
                    _walk_block(h.body, in_cv_loop=in_cv_loop)
                if stmt.finalbody:
                    _walk_block(stmt.finalbody, in_cv_loop=in_cv_loop)

    _walk_block(stmts, in_cv_loop=False)
    return hits


def _parse_python_quiet(source: str) -> ast.AST | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            return ast.parse(source)
    except SyntaxError:
        return None


def _analyze_python_leakage(
    source: str,
    file_path: str,
    repo_meta: dict[str, Any],
) -> list[dict[str, Any]]:
    tree = _parse_python_quiet(source)
    if tree is None:
        return []
    imports = _collect_imports(tree)
    lines = source.splitlines()
    hits: list[dict[str, Any]] = []

    # Top-level scope
    hits.extend(_analyze_python_scope_leakage(tree.body, imports, lines, file_path, repo_meta, "<module>"))

    # Each function/method analyzed independently so separate helpers don't cross-contaminate
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            hits.extend(
                _analyze_python_scope_leakage(node.body, imports, lines, file_path, repo_meta, node.name)
            )
    return hits


_R_PREPROCESS_RX = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9_.]*)\s*(?:<-|=)\s*(?:caret::|DMwR::|ROSE::|themis::|smotefamily::)?"
    r"(preProcess|scale|SMOTE|ovun\.sample|ROSE|prcomp)\s*\(\s*([A-Za-z][A-Za-z0-9_.]*)",
)
_R_SPLIT_RX = re.compile(
    r"\b(?:caret::|rsample::|caTools::)?"
    r"(createDataPartition|initial_split|sample\.split|createFolds|createMultiFolds|vfold_cv)\s*\(([^)]+)\)"
)
_R_TEST_PREPROC_RX = re.compile(
    r"\b(?:caret::)?(preProcess|scale)\s*\(\s*([A-Za-z0-9_.]*(?:test|te|holdout)[A-Za-z0-9_.]*)\b",
    re.IGNORECASE,
)


def _analyze_r_leakage(
    raw_text: str,
    file_path: str,
    repo_meta: dict[str, Any],
    *,
    is_rmd: bool = False,
) -> list[dict[str, Any]]:
    lines_all = raw_text.splitlines()
    numbered_lines = _extract_rmd_r_chunks(raw_text) if is_rmd else list(enumerate(lines_all, 1))
    hits: list[dict[str, Any]] = []
    # Track clean tidymodels/caret pipeline patterns (recipe/step_normalize/preProc= inside train)
    pre_split_ops: dict[str, tuple[str, str, int]] = {}  # var -> (op, src_var, line)
    seen: set[tuple[str, int]] = set()

    for lineno, raw_line in numbered_lines:
        code = raw_line.split("#", 1)[0].strip()
        if not code:
            continue

        # 1) Test-set independent preProcess / scale
        m_test = _R_TEST_PREPROC_RX.search(code)
        if m_test:
            op, tvar = m_test.group(1), m_test.group(2)
            if not re.search(r"train", tvar, re.IGNORECASE) and ("fit_on_test_set", lineno) not in seen:
                seen.add(("fit_on_test_set", lineno))
                hits.append(
                    {
                        "rule": "code_train_test_leakage",
                        "module": "repo_code_v11",
                        "scanner_name": "batch_v11/code_train_test_leakage",
                        "score": 0.95,
                        "severity": "critical",
                        "summary": f"R leakage: `{op}({tvar})` fits normalization parameters directly on test split `{tvar}`",
                        "leakage_subtype": "fit_on_test_set",
                        "file_path": file_path,
                        "line_start": lineno,
                        "line_end": lineno,
                        "code_snippet": _snippet(lines_all, lineno, lineno),
                        **repo_meta,
                    }
                )
            continue

        # 2) Track preProcess / scale / SMOTE / ROSE / prcomp on full dataset
        m_pre = _R_PREPROCESS_RX.match(code)
        if m_pre:
            lhs, op, src = m_pre.group(1), m_pre.group(2), m_pre.group(3)
            if not _is_train_var_name(src) and not _is_test_var_name(src):
                pre_split_ops[lhs] = (op, src, lineno)
                # Also if `df_norm <- predict(pp, df)`, track `predict` below
                continue

        m_pred = re.match(
            r"^\s*([A-Za-z][A-Za-z0-9_.]*)\s*(?:<-|=)\s*predict\s*\(\s*([A-Za-z][A-Za-z0-9_.]*)\s*,\s*([A-Za-z][A-Za-z0-9_.]*)",
            code,
        )
        if m_pred:
            lhs, pp_obj, arg_df = m_pred.group(1), m_pred.group(2), m_pred.group(3)
            if pp_obj in pre_split_ops and pre_split_ops[pp_obj][1] == arg_df:
                pre_split_ops[lhs] = pre_split_ops[pp_obj]

        # 3) Check split call referencing pre-processed dataset
        m_split = _R_SPLIT_RX.search(code)
        if m_split:
            split_fn, args_str = m_split.group(1), m_split.group(2)
            arg_tokens = set(re.findall(r"\b[A-Za-z][A-Za-z0-9_.]*\b", args_str))
            for var, (op, src, fit_line) in list(pre_split_ops.items()):
                if (var in arg_tokens or src in arg_tokens) and fit_line < lineno:
                    if ("pre_split_fit_transform", fit_line) not in seen:
                        seen.add(("pre_split_fit_transform", fit_line))
                        hits.append(
                            {
                                "rule": "code_train_test_leakage",
                                "module": "repo_code_v11",
                                "scanner_name": "batch_v11/code_train_test_leakage",
                                "score": 0.95,
                                "severity": "high",
                                "summary": f"R data leakage: `{op}({src})` (line {fit_line}) applied before `{split_fn}` (line {lineno})",
                                "leakage_subtype": "pre_split_fit_transform",
                                "fit_line": fit_line,
                                "split_line": lineno,
                                "file_path": file_path,
                                "line_start": fit_line,
                                "line_end": lineno,
                                "code_snippet": _snippet(lines_all, fit_line, lineno),
                                **repo_meta,
                            }
                        )
    return hits


def detect_train_test_leakage(
    repo_dir: Path,
    files: list[str],
    repo_meta: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run AST/semantic ML data leakage forensics across Python, Jupyter, and R files."""
    hits: list[dict[str, Any]] = []
    for rel in sorted(files):
        path = repo_dir / rel
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if ext == ".py":
            hits.extend(_analyze_python_leakage(raw, rel, repo_meta))
        elif ext == ".ipynb":
            extracted = _extract_notebook_python(raw)
            if extracted:
                py_src, _ = extracted
                hits.extend(_analyze_python_leakage(py_src, rel, repo_meta))
        elif ext in (".r", ".rmd"):
            hits.extend(_analyze_r_leakage(raw, rel, repo_meta, is_rmd=(ext == ".rmd")))
    return hits


# ---------------------------------------------------------------------------
# 4. Detector 2: batch_v11/code_hardcoded_override_or_p_hacking
# ---------------------------------------------------------------------------

_METRIC_VAR_RX = re.compile(
    r"^(?:test_|val_|cv_|final_|mean_|best_|model_|roc_)?(?:auc|auroc|roc_auc|acc|accuracy|f1|f1_score|"
    r"sens|sensitivity|spec|specificity|precision|recall|r2|r_squared|pval|p_val|p_value|pvalues|p_values|"
    r"scores|metrics|aucs|accs|f1s)(?:_\w+)?$",
    re.IGNORECASE,
)

_METRIC_COMPUTE_FUNCS = frozenset(
    {
        "roc_auc_score",
        "accuracy_score",
        "balanced_accuracy_score",
        "f1_score",
        "precision_score",
        "recall_score",
        "r2_score",
        "mean_squared_error",
        "mean_absolute_error",
        "auc",
        "average_precision_score",
        "matthews_corrcoef",
        "cohen_kappa_score",
        "cross_val_score",
        "ttest_ind",
        "ttest_rel",
        "ttest_1samp",
        "mannwhitneyu",
        "wilcoxon",
        "pearsonr",
        "spearmanr",
        "kendalltau",
        "chi2_contingency",
        "fisher_exact",
        "f_oneway",
        "kruskal",
        "ranksums",
        "score",
    }
)

_SEED_VAR_RX = re.compile(r"^(?:random_?state|seed|rng_?seed|split_?seed|rs|r_state|trial_seed)$", re.IGNORECASE)
_SEED_CALL_NAMES = frozenset({"seed", "manual_seed", "manual_seed_all", "set_seed", "set_random_seed", "seed_everything"})
_JUSTIFICATION_COMMENT_RX = re.compile(
    r"(?:header|footer|title|unit|metadata|total|summary|blank|empty|missing|na\b|nan\b|null|"
    r"duplicate|dup\b|qc\b|quality|failed|corrupt|artifact|control|baseline|reference|excluded|"
    r"consent|protocol|criteria|outlier|threshold|note|per\s+methods|table|demo|example|test\s+row)",
    re.IGNORECASE,
)


def _is_non_init_numeric_literal(node: ast.AST) -> tuple[bool, Any]:
    """Return (True, value) for hardcoded non-sentinel numeric literals or literal arrays/dicts."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        val = float(node.value)
        # Exclude common initializers / sentinels: 0, 0.0, 1, 1.0, -1, 100
        if val in (0.0, 1.0, -1.0, 100.0):
            return False, None
        return True, val
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
        if isinstance(node.operand.value, (int, float)):
            val = -float(node.operand.value)
            if val in (-1.0, -100.0, 0.0):
                return False, None
            return True, val
    if isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) >= 2:
        vals: list[float] = []
        for e in node.elts:
            if isinstance(e, ast.Constant) and isinstance(e.value, (int, float)) and not isinstance(e.value, bool):
                vals.append(float(e.value))
            else:
                return False, None
        if any(v not in (0.0, 1.0, -1.0) for v in vals):
            return True, vals
    return False, None


def _analyze_python_override_and_phacking(
    source: str,
    file_path: str,
    repo_meta: dict[str, Any],
) -> list[dict[str, Any]]:
    tree = _parse_python_quiet(source)
    if tree is None:
        return []
    lines = source.splitlines()
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()

    # Check if the file reports metrics / statistical tests / saves figures
    file_has_metric_eval = False
    file_has_figure_save = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            cn = _call_name(node.func) or ""
            if cn in _METRIC_COMPUTE_FUNCS or cn in ("classification_report", "confusion_matrix", "roc_curve"):
                file_has_metric_eval = True
            if cn in ("savefig", "to_csv", "to_excel", "plot", "bar", "barplot", "boxplot", "violinplot"):
                file_has_figure_save = True

    def _emit(
        subtype: str,
        line_start: int,
        line_end: int,
        summary: str,
        details: dict[str, Any],
        score: float = 0.95,
    ) -> None:
        key = (subtype, line_start)
        if key in seen:
            return
        seen.add(key)
        hits.append(
            {
                "rule": "code_hardcoded_override_or_p_hacking",
                "module": "repo_code_v11",
                "scanner_name": "batch_v11/code_hardcoded_override_or_p_hacking",
                "score": score,
                "severity": "critical" if subtype != "silent_hardcoded_sample_drop" else "high",
                "summary": summary,
                "manipulation_subtype": subtype,
                "file_path": file_path,
                "line_start": line_start,
                "line_end": line_end,
                "code_snippet": _snippet(lines, line_start, line_end),
                **repo_meta,
                **details,
            }
        )

    def _check_scope(stmts: list[ast.stmt]) -> None:
        computed_metrics: dict[str, tuple[str, int]] = {}  # var -> (func_name, line)
        seed_loops_accum: dict[str, tuple[str, int, int]] = {}  # list_var -> (seed_var, loop_line, end_line)

        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            lineno = getattr(stmt, "lineno", 1)
            end_lineno = getattr(stmt, "end_lineno", lineno) or lineno

            # --- A. Hardcoded override or additive fudge of a computed metric / p-value ---
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                tgt = stmt.targets[0]
                rhs = stmt.value

                # Case A1: Track computed metric/p-value variables
                if isinstance(rhs, ast.Call):
                    fn = _call_name(rhs.func) or ""
                    if fn in _METRIC_COMPUTE_FUNCS:
                        for name_node in ast.walk(tgt):
                            if isinstance(name_node, ast.Name) and _METRIC_VAR_RX.match(name_node.id):
                                computed_metrics[name_node.id] = (fn, lineno)
                        # Check for `best_seed = seeds[np.argmax(scores)]` after a seed loop!
                        if (
                            isinstance(tgt, ast.Name)
                            and re.search(r"best.*(?:seed|state|rs)", tgt.id, re.IGNORECASE)
                            and any(
                                isinstance(c, ast.Call) and (_call_name(c.func) in ("argmax", "argmin", "max", "min"))
                                for c in ast.walk(rhs)
                            )
                        ):
                            for acc_var, (svar, l_start, l_end) in seed_loops_accum.items():
                                if any(isinstance(n, ast.Name) and n.id == acc_var for n in ast.walk(rhs)):
                                    _emit(
                                        "seed_or_random_state_cherry_picking",
                                        l_start,
                                        end_lineno,
                                        f"Seed cherry-picking: selects `{tgt.id}` via argmax/argmin over `{acc_var}` across random seeds `{svar}`",
                                        {"seed_var": svar, "accumulator": acc_var, "select_line": lineno},
                                        score=0.96,
                                    )

                # Also check subscripted argmax: `best_seed = seeds[np.argmax(aucs)]` where RHS is Subscript
                if (
                    isinstance(tgt, ast.Name)
                    and re.search(r"best.*(?:seed|state|rs)", tgt.id, re.IGNORECASE)
                    and isinstance(rhs, ast.Subscript)
                    and any(
                        isinstance(c, ast.Call) and (_call_name(c.func) in ("argmax", "argmin"))
                        for c in ast.walk(rhs.slice)
                    )
                ):
                    for acc_var, (svar, l_start, l_end) in seed_loops_accum.items():
                        if any(isinstance(n, ast.Name) and n.id == acc_var for n in ast.walk(rhs.slice)):
                            _emit(
                                "seed_or_random_state_cherry_picking",
                                l_start,
                                end_lineno,
                                f"Seed cherry-picking: selects `{tgt.id}` via argmax/argmin of `{acc_var}` over random seeds `{svar}`",
                                {"seed_var": svar, "accumulator": acc_var, "select_line": lineno},
                                score=0.96,
                            )

                # Case A2: Overwriting computed variable with hardcoded literal
                if isinstance(tgt, ast.Name) and tgt.id in computed_metrics:
                    is_lit, val = _is_non_init_numeric_literal(rhs)
                    if is_lit:
                        orig_fn, orig_line = computed_metrics[tgt.id]
                        _emit(
                            "metric_or_pvalue_hardcoded_override",
                            orig_line,
                            end_lineno,
                            f"Computed metric `{tgt.id}` (from `{orig_fn}` at line {orig_line}) "
                            f"overwritten with hardcoded literal `{val}` at line {lineno}",
                            {
                                "variable": tgt.id,
                                "computed_by": orig_fn,
                                "computed_line": orig_line,
                                "override_line": lineno,
                                "override_value": val,
                            },
                            score=0.98,
                        )
                    # Check additive/subtractive fudge: `auc = auc + 0.05`
                    elif isinstance(rhs, ast.BinOp) and isinstance(rhs.op, (ast.Add, ast.Sub)):
                        left_is_same = isinstance(rhs.left, ast.Name) and rhs.left.id == tgt.id
                        right_is_lit, val = _is_non_init_numeric_literal(rhs.right)
                        if left_is_same and right_is_lit:
                            orig_fn, orig_line = computed_metrics[tgt.id]
                            op_sym = "+" if isinstance(rhs.op, ast.Add) else "-"
                            _emit(
                                "metric_or_pvalue_hardcoded_override",
                                orig_line,
                                end_lineno,
                                f"Computed metric `{tgt.id}` (from `{orig_fn}` at line {orig_line}) "
                                f"adjusted by hardcoded constant `{op_sym} {val}` at line {lineno}",
                                {
                                    "variable": tgt.id,
                                    "computed_by": orig_fn,
                                    "computed_line": orig_line,
                                    "override_line": lineno,
                                    "fudge_delta": val if op_sym == "+" else -val,
                                },
                                score=0.97,
                            )

                # Case A3: Subscript overwrite of computed array/dict: `scores[2] = 0.94` or `metrics["auc"] = 0.95`
                elif isinstance(tgt, ast.Subscript) and isinstance(tgt.value, ast.Name) and tgt.value.id in computed_metrics:
                    is_lit, val = _is_non_init_numeric_literal(rhs)
                    if is_lit:
                        orig_fn, orig_line = computed_metrics[tgt.value.id]
                        _emit(
                            "metric_or_pvalue_hardcoded_override",
                            orig_line,
                            end_lineno,
                            f"Element of computed `{tgt.value.id}` (from `{orig_fn}` at line {orig_line}) "
                            f"overwritten with hardcoded literal `{val}` at line {lineno}",
                            {
                                "variable": tgt.value.id,
                                "computed_by": orig_fn,
                                "computed_line": orig_line,
                                "override_line": lineno,
                                "override_value": val,
                            },
                            score=0.97,
                        )

            # Case A4: Augmented assignment fudge `auc += 0.05`
            elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                if stmt.target.id in computed_metrics and isinstance(stmt.op, (ast.Add, ast.Sub)):
                    is_lit, val = _is_non_init_numeric_literal(stmt.value)
                    if is_lit:
                        orig_fn, orig_line = computed_metrics[stmt.target.id]
                        op_sym = "+=" if isinstance(stmt.op, ast.Add) else "-="
                        _emit(
                            "metric_or_pvalue_hardcoded_override",
                            orig_line,
                            end_lineno,
                            f"Computed metric `{stmt.target.id}` (from `{orig_fn}` at line {orig_line}) "
                            f"modified in-place via `{op_sym} {val}` at line {lineno}",
                            {
                                "variable": stmt.target.id,
                                "computed_by": orig_fn,
                                "computed_line": orig_line,
                                "override_line": lineno,
                            },
                            score=0.97,
                        )

            # --- B. Seed / random_state cherry-picking loop ---
            elif isinstance(stmt, ast.For) and isinstance(stmt.target, ast.Name):
                loop_var = stmt.target.id
                uses_seed_var = bool(_SEED_VAR_RX.match(loop_var))
                passes_as_seed = False
                has_metric_eval = False
                selects_best_seed = False
                breaks_on_metric_or_p = False
                appended_lists: list[str] = []

                for sub in ast.walk(stmt):
                    if isinstance(sub, ast.Call):
                        fn = _call_name(sub.func) or ""
                        if fn in _METRIC_COMPUTE_FUNCS:
                            has_metric_eval = True
                        if fn in _SEED_CALL_NAMES and sub.args:
                            if any(isinstance(n, ast.Name) and n.id == loop_var for n in ast.walk(sub.args[0])):
                                passes_as_seed = True
                        for kw in sub.keywords:
                            if kw.arg in ("random_state", "seed", "rng"):
                                if any(isinstance(n, ast.Name) and n.id == loop_var for n in ast.walk(kw.value)):
                                    passes_as_seed = True
                        if isinstance(sub.func, ast.Attribute) and sub.func.attr == "append":
                            if isinstance(sub.func.value, ast.Name):
                                appended_lists.append(sub.func.value.id)

                if uses_seed_var or passes_as_seed:
                    for acc in appended_lists:
                        seed_loops_accum[acc] = (loop_var, lineno, end_lineno)

                    # Inspect `if` statements inside the seed loop
                    for sub in ast.walk(stmt):
                        if not isinstance(sub, ast.If):
                            continue
                        test_names = {n.id.lower() for n in ast.walk(sub.test) if isinstance(n, ast.Name)}
                        test_has_metric = any(
                            re.search(r"(?:auc|acc|f1|score|r2|sens|spec|pval|p_val|p_value|^p$)", nm)
                            for nm in test_names
                        )
                        if not test_has_metric:
                            continue
                        # Check if body stores best_seed / best_state OR breaks when metric/p threshold met
                        for body_node in ast.walk(ast.Module(body=sub.body, type_ignores=[])):
                            if isinstance(body_node, ast.Break):
                                breaks_on_metric_or_p = True
                            if isinstance(body_node, ast.Assign):
                                for t in body_node.targets:
                                    if isinstance(t, ast.Name) and re.search(
                                        r"best.*(?:seed|state|rs)|selected.*seed|good.*seed",
                                        t.id,
                                        re.IGNORECASE,
                                    ):
                                        selects_best_seed = True
                                    if (
                                        isinstance(body_node.value, ast.Name)
                                        and body_node.value.id == loop_var
                                        and isinstance(t, ast.Name)
                                        and re.search(r"best|win|opt|final|chosen|good", t.id, re.IGNORECASE)
                                    ):
                                        selects_best_seed = True
                            if isinstance(body_node, ast.Call):
                                if (
                                    isinstance(body_node.func, ast.Attribute)
                                    and body_node.func.attr == "append"
                                    and body_node.args
                                    and isinstance(body_node.args[0], ast.Name)
                                    and body_node.args[0].id == loop_var
                                ):
                                    selects_best_seed = True

                    if has_metric_eval and (selects_best_seed or breaks_on_metric_or_p):
                        reason = (
                            "breaks/stops loop upon hitting significance or metric threshold"
                            if breaks_on_metric_or_p
                            else "tracks/selects best random seed on evaluated metric"
                        )
                        _emit(
                            "seed_or_random_state_cherry_picking",
                            lineno,
                            end_lineno,
                            f"Seed cherry-picking loop over `{loop_var}` (lines {lineno}-{end_lineno}): {reason}",
                            {
                                "seed_var": loop_var,
                                "breaks_on_threshold": breaks_on_metric_or_p,
                                "selects_best_seed": selects_best_seed,
                            },
                            score=0.96,
                        )

            # --- C. Silent hardcoded sample / row deletion in metric/figure scripts ---
            if file_has_metric_eval:
                for sub in ast.walk(stmt):
                    if not (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "drop"):
                        continue
                    # Ignore column drops (`columns=...` or `axis=1` / `axis="columns"`)
                    is_col_drop = False
                    index_node: ast.AST | None = None
                    for kw in sub.keywords:
                        if kw.arg == "columns":
                            is_col_drop = True
                        elif kw.arg == "axis" and isinstance(kw.value, ast.Constant) and kw.value.value in (1, "columns"):
                            is_col_drop = True
                        elif kw.arg in ("index", "labels"):
                            index_node = kw.value
                    if is_col_drop:
                        continue
                    if index_node is None and sub.args:
                        index_node = sub.args[0]
                    if not isinstance(index_node, (ast.List, ast.Tuple)):
                        continue
                    elts = index_node.elts
                    if not (1 <= len(elts) <= 20):
                        continue
                    if not all(
                        isinstance(e, ast.Constant) and isinstance(e.value, (int, str)) and not isinstance(e.value, bool)
                        for e in elts
                    ):
                        continue
                    vals = [e.value for e in elts if isinstance(e, ast.Constant)]
                    # Ignore trivial header/footer drops like `[0]`, `[0, 1]`
                    if all(isinstance(v, int) and v in (0, 1) for v in vals):
                        continue
                    # Require >= 2 hardcoded sample indices/IDs OR a specific interior integer row >= 2
                    if len(vals) == 1 and not (isinstance(vals[0], int) and vals[0] >= 2):
                        continue
                    # Check inline + preceding 2 lines for comment justification
                    call_ln = getattr(sub, "lineno", lineno)
                    comment_window = "\n".join(lines[max(0, call_ln - 3) : call_ln])
                    has_comment = "#" in comment_window and bool(
                        _JUSTIFICATION_COMMENT_RX.search(
                            " ".join(ln.split("#", 1)[1] for ln in lines[max(0, call_ln - 3) : call_ln] if "#" in ln)
                        )
                    )
                    if not has_comment:
                        _emit(
                            "silent_hardcoded_sample_drop",
                            call_ln,
                            getattr(sub, "end_lineno", call_ln) or call_ln,
                            f"Silent hardcoded sample/row drop `.drop({vals})` without comment justification "
                            f"in {'figure/metric' if file_has_figure_save else 'metric-reporting'} script",
                            {
                                "dropped_indices": vals,
                                "has_figure_save": file_has_figure_save,
                            },
                            score=0.90 if file_has_figure_save else 0.87,
                        )

            # Recurse into non-except `if`/`with` bodies (skip `except` fallbacks for override detection!)
            if isinstance(stmt, ast.If):
                _check_scope(stmt.body)
                if stmt.orelse:
                    _check_scope(stmt.orelse)
            elif isinstance(stmt, ast.With):
                _check_scope(stmt.body)

    _check_scope(tree.body)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _check_scope(node.body)

    return hits


_R_METRIC_COMPUTE_RX = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9_.]*)\s*(?:<-|=)\s*.*?\b(?:t\.test|wilcox\.test|cor\.test|chisq\.test|"
    r"fisher\.test|roc|auc|confusionMatrix)\s*\(",
)
_R_HARD_OVERRIDE_RX = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9_.]*)\s*(?:<-|=)\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*$"
)
_R_NEGATIVE_INDEX_DROP_RX = re.compile(
    r"\[\s*-\s*c\(\s*(\d+(?:\s*,\s*\d+)+)\s*\)\s*(?:,\s*)?\]"
)


def _analyze_r_override_and_phacking(
    raw_text: str,
    file_path: str,
    repo_meta: dict[str, Any],
    *,
    is_rmd: bool = False,
) -> list[dict[str, Any]]:
    lines_all = raw_text.splitlines()
    numbered = _extract_rmd_r_chunks(raw_text) if is_rmd else list(enumerate(lines_all, 1))
    full_code = "\n".join(line for _, line in numbered)
    has_stat_eval = bool(re.search(r"\b(?:t\.test|wilcox\.test|cor\.test|roc|auc|p\.value|confusionMatrix)\b", full_code))
    hits: list[dict[str, Any]] = []
    computed: dict[str, int] = {}

    for idx, (lineno, raw_line) in enumerate(numbered):
        code = raw_line.split("#", 1)[0].strip()
        if not code:
            continue

        m_comp = _R_METRIC_COMPUTE_RX.match(code)
        if m_comp:
            var = m_comp.group(1)
            if _METRIC_VAR_RX.match(var.replace(".", "_")):
                computed[var] = lineno
            continue

        m_over = _R_HARD_OVERRIDE_RX.match(code)
        if m_over:
            var, val_s = m_over.group(1), m_over.group(2)
            val = float(val_s)
            if var in computed and val not in (0.0, 1.0, -1.0, 100.0):
                hits.append(
                    {
                        "rule": "code_hardcoded_override_or_p_hacking",
                        "module": "repo_code_v11",
                        "scanner_name": "batch_v11/code_hardcoded_override_or_p_hacking",
                        "score": 0.96,
                        "severity": "critical",
                        "summary": f"R computed metric `{var}` (line {computed[var]}) overwritten with hardcoded literal `{val}` at line {lineno}",
                        "manipulation_subtype": "metric_or_pvalue_hardcoded_override",
                        "variable": var,
                        "computed_line": computed[var],
                        "override_line": lineno,
                        "override_value": val,
                        "file_path": file_path,
                        "line_start": computed[var],
                        "line_end": lineno,
                        "code_snippet": _snippet(lines_all, computed[var], lineno),
                        **repo_meta,
                    }
                )

        # R seed cherry-picking loop
        if re.search(r"\bfor\s*\(\s*(?:seed|rs|s)\s+in\b", code, re.IGNORECASE):
            window_lines = numbered[idx : min(len(numbered), idx + 35)]
            window_text = "\n".join(ln for _, ln in window_lines)
            if (
                re.search(r"\bset\.seed\s*\(", window_text)
                and re.search(r"\b(?:auc|roc|t\.test|wilcox\.test|p\.value|accuracy)\b", window_text, re.IGNORECASE)
                and re.search(
                    r"(?:if\s*\([^)]*(?:p\.value|pval|p_val|auc|acc)[^)]*(?:<|>)[^)]*\)[^{]*\bbreak\b|"
                    r"best_?(?:seed|rs)\s*(?:<-|=))",
                    window_text,
                    re.IGNORECASE,
                )
            ):
                end_ln = window_lines[-1][0]
                hits.append(
                    {
                        "rule": "code_hardcoded_override_or_p_hacking",
                        "module": "repo_code_v11",
                        "scanner_name": "batch_v11/code_hardcoded_override_or_p_hacking",
                        "score": 0.95,
                        "severity": "critical",
                        "summary": f"R seed cherry-picking loop starting at line {lineno}",
                        "manipulation_subtype": "seed_or_random_state_cherry_picking",
                        "file_path": file_path,
                        "line_start": lineno,
                        "line_end": end_ln,
                        "code_snippet": _snippet(lines_all, lineno, min(end_ln, lineno + 12)),
                        **repo_meta,
                    }
                )

        # R silent hardcoded row deletion `df[-c(12, 45, 78), ]`
        if has_stat_eval:
            m_drop = _R_NEGATIVE_INDEX_DROP_RX.search(code)
            if m_drop:
                indices = [int(x.strip()) for x in m_drop.group(1).split(",")]
                if not all(v in (1, 2) for v in indices):
                    comment_slice = lines_all[max(0, lineno - 3) : lineno]
                    has_comment = any(
                        "#" in ln and _JUSTIFICATION_COMMENT_RX.search(ln.split("#", 1)[1])
                        for ln in comment_slice
                    )
                    if not has_comment:
                        hits.append(
                            {
                                "rule": "code_hardcoded_override_or_p_hacking",
                                "module": "repo_code_v11",
                                "scanner_name": "batch_v11/code_hardcoded_override_or_p_hacking",
                                "score": 0.88,
                                "severity": "high",
                                "summary": f"R silent hardcoded row/sample drop `[-c({m_drop.group(1)})]` without justification comment in metric-reporting script",
                                "manipulation_subtype": "silent_hardcoded_sample_drop",
                                "dropped_indices": indices,
                                "file_path": file_path,
                                "line_start": lineno,
                                "line_end": lineno,
                                "code_snippet": _snippet(lines_all, lineno, lineno),
                                **repo_meta,
                            }
                        )

    return hits


def detect_hardcoded_override_or_p_hacking(
    repo_dir: Path,
    files: list[str],
    repo_meta: dict[str, Any],
) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for rel in sorted(files):
        path = repo_dir / rel
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if ext == ".py":
            hits.extend(_analyze_python_override_and_phacking(raw, rel, repo_meta))
        elif ext == ".ipynb":
            extracted = _extract_notebook_python(raw)
            if extracted:
                hits.extend(_analyze_python_override_and_phacking(extracted[0], rel, repo_meta))
        elif ext in (".r", ".rmd"):
            hits.extend(_analyze_r_override_and_phacking(raw, rel, repo_meta, is_rmd=(ext == ".rmd")))
    return hits


# ---------------------------------------------------------------------------
# 5. Detector 3: batch_v11/code_notebook_output_contradicts_paper
# ---------------------------------------------------------------------------

_NUM_PAT = r"(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"

_METRIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "auc": re.compile(
        rf"\b(?:ROC[\s_-]*AUC|AUROC|AUC|C-index|c_index)\b[^0-9\n]{{0,24}}?({_NUM_PAT})(\s*%)?",
        re.IGNORECASE,
    ),
    "accuracy": re.compile(
        rf"\b(?:test[\s_-]+|val(?:idation)?[\s_-]+|overall[\s_-]+|classification[\s_-]+|balanced[\s_-]+)?(?:accuracy|acc)\b"
        rf"\s*(?:score)?\s*(?:of|was|is|=|:)\s*({_NUM_PAT})(\s*%)?",
        re.IGNORECASE,
    ),
    "sensitivity": re.compile(
        rf"\b(?:sensitivity)\b\s*(?:of|was|is|=|:)\s*({_NUM_PAT})(\s*%)?",
        re.IGNORECASE,
    ),
    "specificity": re.compile(
        rf"\b(?:specificity)\b\s*(?:of|was|is|=|:)\s*({_NUM_PAT})(\s*%)?",
        re.IGNORECASE,
    ),
    "f1": re.compile(
        rf"\b(?:F1[\s_-]*score|macro[\s_-]*F1|weighted[\s_-]*F1|F1)\b\s*(?:of|was|is|=|:)\s*({_NUM_PAT})(\s*%)?",
        re.IGNORECASE,
    ),
    "r2": re.compile(
        rf"\b(?:R\^?2|R²|R-squared)\b\s*(?:of|was|is|=|:)\s*(-?{_NUM_PAT})(\s*%)?",
        re.IGNORECASE,
    ),
}

_PVAL_RX = re.compile(
    r"\b(?:p[\s_-]*value|p[\s_-]*val|p)\s*([=<>≤≥])\s*"
    r"(?:(\d+(?:\.\d+)?)\s*[×x*]\s*10\s*\^?\s*([+-–−-]?\d+)|(\d*(?:\.\d+)?(?:[eE][+-]?\d+)?))",
    re.IGNORECASE,
)

_SAMPLE_N_NB_RX = re.compile(
    r"\b(?:total[\s_-]+(?:samples?|patients?|subjects?|cohort)|n_samples|dataset[\s_-]+size|cohort[\s_-]+size)\s*(?:=|:)\s*(\d{2,7})\b",
    re.IGNORECASE,
)

_SAMPLE_N_PAPER_RX = re.compile(
    r"(?:\b(?:total\s+of|cohort\s+of|dataset\s+of|comprising|included|enrolled)\s+(\d{2,3}(?:,\d{3})*|\d{2,7})\s+"
    r"(?:patients?|subjects?|samples?|individuals?|participants?|cases?|images?|records?)\b|"
    r"\(\s*[nN]\s*=\s*(\d{2,3}(?:,\d{3})*|\d{2,7})\s*\))",
    re.IGNORECASE,
)

_BASELINE_OR_TOY_RX = re.compile(
    r"\b(?:dummy|baseline|random\s+classifier|untrained|chance\s+level|ablation|synthetic|toy\s+data|mock|demo|sanity\s+check|epoch\s+[01]\b)\b",
    re.IGNORECASE,
)

_ASSUMPTION_TEST_RX = re.compile(
    r"\b(?:shapiro|ks_?test|kolmogorov|levene|bartlett|normaltest|anderson|jarque_?bera|"
    r"hosmer|goodness[\s_-]+of[\s_-]+fit|adfuller|kpss|durbin|normality|homoscedasticity|stationarity)\b",
    re.IGNORECASE,
)


def _normalize_bounded_metric(metric: str, raw_val: str, has_pct: bool) -> float | None:
    try:
        v = float(raw_val)
    except ValueError:
        return None
    if not math.isfinite(v):
        return None
    if has_pct:
        if 0.0 <= v <= 100.0:
            return v / 100.0
        return None
    if metric == "r2":
        if -1.0 <= v <= 1.0:
            return v
        return None
    # Bounded [0, 1] metrics (also allow 50..100 if percentage sign omitted? No, require % for > 1.0 to prevent FPs like "AUC 2021")
    if 0.0 <= v <= 1.0:
        return v
    return None


def _parse_pvalue(op: str, mantissa: str | None, exp: str | None, plain: str | None) -> tuple[str, float] | None:
    try:
        if mantissa and exp:
            e = int(exp.replace("–", "-").replace("−", "-"))
            val = float(mantissa) * (10.0**e)
        elif plain:
            val = float(plain)
        else:
            return None
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(val) or not (0.0 <= val <= 1.0):
        return None
    op_norm = "<" if op in ("<", "≤") else (">" if op in (">", "≥") else "=")
    return op_norm, val


def _classify_split_context(text: str) -> str:
    low = text.lower()
    if re.search(r"\b(?:test|holdout|external|unseen|evaluation)\b", low):
        return "test"
    if re.search(r"\b(?:val|validation|cross[\s_-]?val|cv|fold|oob)\b", low):
        return "cv"
    if re.search(r"\b(?:train|training)\b", low):
        return "train"
    return "unknown"


def extract_metrics_from_text(
    text: str,
    *,
    source_context: str = "",
    is_paper: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Extract structured metrics (`auc`, `accuracy`, `sensitivity`, `specificity`, `f1`, `r2`, `p_value`, `sample_n`)."""
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if not text:
        return out

    combined_ctx = (source_context + "\n" + text)[:2000]
    is_toy = bool(_BASELINE_OR_TOY_RX.search(combined_ctx)) and not is_paper

    for line in text.splitlines():
        s = line.strip()
        if not s or len(s) > 4000:
            continue
        split_ctx = _classify_split_context(s + " " + source_context[-300:])
        line_toy = is_toy or (bool(_BASELINE_OR_TOY_RX.search(s)) and not is_paper)

        for metric, rx in _METRIC_PATTERNS.items():
            for m in rx.finditer(s):
                # Reject ranges like "AUC > 0.5" or "AUC < 0.7" in paper methods definitions
                prefix = s[max(0, m.start() - 10) : m.end()]
                if is_paper and re.search(r"[<>≤≥]\s*$", prefix[: -len(m.group(1))]):
                    continue
                val = _normalize_bounded_metric(metric, m.group(1), bool(m.group(2)))
                if val is None:
                    continue
                # Reject degenerate 0.0 / 1.0 in paper prose (e.g. "AUC ranges from 0.5 to 1.0")
                if is_paper and val in (0.0, 0.5, 1.0) and re.search(r"\b(?:range|from|between|chance|random)\b", s, re.IGNORECASE):
                    continue
                out[metric].append(
                    {
                        "value": round(val, 6),
                        "raw": m.group(0)[:120],
                        "line": s[:240],
                        "split": split_ctx,
                        "is_baseline_or_toy": line_toy,
                    }
                )

        # P-values (skip assumption/normality tests!)
        if not _ASSUMPTION_TEST_RX.search(s) and not _ASSUMPTION_TEST_RX.search(source_context[-250:]):
            for m in _PVAL_RX.finditer(s):
                parsed = _parse_pvalue(m.group(1), m.group(2), m.group(3), m.group(4))
                if parsed is None:
                    continue
                op, val = parsed
                # Ignore threshold definitions like "p < 0.05 was considered significant" in Methods
                if is_paper and re.search(
                    r"(?:consider\w*|defin\w*|threshold|cutoff|significan\w*\s+level|alpha\s*=)",
                    s[max(0, m.start() - 45) : min(len(s), m.end() + 55)],
                    re.IGNORECASE,
                ):
                    continue
                out["p_value"].append(
                    {
                        "op": op,
                        "value": val,
                        "raw": m.group(0)[:80],
                        "line": s[:240],
                        "split": split_ctx,
                        "is_baseline_or_toy": line_toy,
                    }
                )

        # Sample count N
        if is_paper:
            for m in _SAMPLE_N_PAPER_RX.finditer(s):
                raw_n = (m.group(1) or m.group(2) or "").replace(",", "")
                if raw_n.isdigit() and 10 <= int(raw_n) <= 50_000_000:
                    out["sample_n"].append({"value": int(raw_n), "raw": m.group(0)[:100], "line": s[:240]})
        else:
            for m in _SAMPLE_N_NB_RX.finditer(s):
                raw_n = m.group(1)
                if raw_n.isdigit() and 10 <= int(raw_n) <= 50_000_000:
                    out["sample_n"].append(
                        {
                            "value": int(raw_n),
                            "raw": m.group(0)[:100],
                            "line": s[:240],
                            "is_baseline_or_toy": line_toy,
                        }
                    )

    return out


def extract_paper_metrics(jats_xml: str | bytes | None) -> dict[str, list[dict[str, Any]]]:
    """Extract reported metrics from JATS XML (Abstract + Body, strictly excluding `<ref-list>`)."""
    if not jats_xml:
        return {}
    raw_bytes = jats_xml.encode("utf-8", errors="ignore") if isinstance(jats_xml, str) else jats_xml
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True, huge_tree=True)
    try:
        root = etree.fromstring(raw_bytes, parser=parser)
    except etree.XMLSyntaxError:
        return extract_metrics_from_text(raw_bytes.decode("utf-8", errors="ignore"), is_paper=True)

    if root is None:
        return extract_metrics_from_text(raw_bytes.decode("utf-8", errors="ignore"), is_paper=True)

    paragraphs: list[str] = []
    for el in root.iter():
        if _in_ref_list(el):
            continue
        tag = _local_tag(el)
        if tag in ("p", "abstract", "td", "caption"):
            # Avoid double-counting nested <p> inside <abstract>
            if tag == "abstract" and any(_local_tag(c) == "p" for c in el.iterdescendants()):
                continue
            txt = " ".join("".join(el.itertext()).split())
            if txt:
                paragraphs.append(txt)
    return extract_metrics_from_text("\n".join(paragraphs), is_paper=True)


def _strip_html(raw_html: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"</(?:tr|p|div|li|br|h[1-6])>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(?:td|th)>", " | ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    return html_lib.unescape(text)


def extract_notebook_saved_metrics(ipynb_text: str) -> list[dict[str, Any]]:
    """Parse saved `.ipynb` outputs (zero execution!) and extract metrics per cell."""
    try:
        nb = json.loads(ipynb_text)
    except (ValueError, TypeError):
        return []
    cells = nb.get("cells")
    if not isinstance(cells, list):
        return []

    records: list[dict[str, Any]] = []
    for idx, cell in enumerate(cells):
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        outputs = cell.get("outputs")
        if not isinstance(outputs, list) or not outputs:
            continue
        src = cell.get("source", "")
        if isinstance(src, list):
            src = "".join(src)
        out_chunks: list[str] = []
        for out in outputs:
            if not isinstance(out, dict):
                continue
            otype = out.get("output_type")
            if otype == "stream":
                txt = out.get("text", "")
                out_chunks.append("".join(txt) if isinstance(txt, list) else str(txt))
            elif otype in ("execute_result", "display_data"):
                data = out.get("data") or {}
                if "text/plain" in data:
                    tp = data["text/plain"]
                    out_chunks.append("".join(tp) if isinstance(tp, list) else str(tp))
                if "text/html" in data and not data.get("text/plain"):
                    th = data["text/html"]
                    out_chunks.append(_strip_html("".join(th) if isinstance(th, list) else str(th)))
        out_text = "\n".join(out_chunks).strip()
        if not out_text:
            continue
        metrics = extract_metrics_from_text(out_text, source_context=src, is_paper=False)
        if metrics:
            records.append(
                {
                    "cell_index": idx,
                    "source_excerpt": src[:500],
                    "output_excerpt": out_text[:800],
                    "metrics": metrics,
                }
            )
    return records


def compare_extracted_metrics_vs_paper(
    observed_records: list[dict[str, Any]],
    paper_metrics: dict[str, list[dict[str, Any]]],
    *,
    rule: str,
    file_path: str,
    repo_meta: dict[str, Any],
    origin_label: str = "notebook",
    min_gap: float = 0.08,
) -> list[dict[str, Any]]:
    """Compare observed notebook/sandbox metrics against paper metrics with strict anti-FP guards."""
    if not observed_records or not paper_metrics:
        return []

    hits: list[dict[str, Any]] = []

    # Aggregate non-baseline observed metrics by type
    obs_by_metric: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in observed_records:
        for mtype, entries in rec["metrics"].items():
            for entry in entries:
                if entry.get("is_baseline_or_toy"):
                    continue
                obs_by_metric[mtype].append(
                    {
                        **entry,
                        "cell_index": rec.get("cell_index"),
                        "output_excerpt": rec.get("output_excerpt", "")[:500],
                    }
                )

    # 1) Bounded ML metrics (`auc`, `accuracy`, `sensitivity`, `specificity`, `f1`, `r2`)
    for mtype in ("auc", "accuracy", "sensitivity", "specificity", "f1", "r2"):
        obs_all = obs_by_metric.get(mtype) or []
        pap_all = paper_metrics.get(mtype) or []
        if not obs_all or not pap_all:
            continue

        # Prefer test/cv entries; fall back to unknown only if no test/cv entries exist
        eval_obs = [e for e in obs_all if e.get("split") in ("test", "cv")]
        if not eval_obs:
            eval_obs = [e for e in obs_all if e.get("split") != "train"]
        if not eval_obs:
            continue

        obs_vals = [e["value"] for e in eval_obs]
        pap_vals = [e["value"] for e in pap_all]

        # ANTI-FP GUARD: if ANY observed value matches ANY paper value within 0.05, assume multi-model notebook -> no contradiction!
        if any(abs(ov - pv) <= 0.05 for ov in obs_vals for pv in pap_vals):
            continue

        obs_max = max(obs_vals)
        pap_min = min(pap_vals)
        pap_max = max(pap_vals)

        # Stark paper inflation: even the notebook's BEST test/CV metric is >= min_gap below the paper's LOWEST reported metric!
        if pap_min - obs_max >= min_gap:
            best_obs = max(eval_obs, key=lambda e: e["value"])
            lowest_pap = min(pap_all, key=lambda e: e["value"])
            gap = round(pap_min - obs_max, 4)
            hits.append(
                {
                    "rule": rule,
                    "module": "repo_code_v11",
                    "scanner_name": f"batch_v11/{rule}",
                    "score": min(0.99, 0.90 + min(0.09, gap * 0.5)),
                    "severity": "critical" if gap >= 0.12 else "high",
                    "summary": (
                        f"{origin_label.title()} best {mtype.upper()} ({obs_max:.3f}) starkly contradicts "
                        f"paper reported {mtype.upper()} ({pap_min:.3f}; gap {gap:+.3f})"
                    ),
                    "contradiction_type": f"{mtype}_inflation",
                    "metric": mtype,
                    "observed_best": obs_max,
                    "observed_all": sorted(set(round(v, 4) for v in obs_vals))[:10],
                    "paper_min": pap_min,
                    "paper_max": pap_max,
                    "paper_all": sorted(set(round(v, 4) for v in pap_vals))[:10],
                    "gap": gap,
                    "file_path": file_path,
                    "line_start": best_obs.get("cell_index") or 1,
                    "line_end": best_obs.get("cell_index") or 1,
                    "code_snippet": best_obs.get("output_excerpt", best_obs["line"]),
                    "notebook_output": best_obs["line"],
                    "paper_excerpt": lowest_pap["line"],
                    **repo_meta,
                }
            )
        # Stark downward contradiction (notebook much higher than paper, e.g. paper reports 0.65 while single test cell prints 0.92)
        elif obs_max - pap_max >= max(min_gap, 0.10) and min(obs_vals) - pap_max >= min_gap:
            best_obs = max(eval_obs, key=lambda e: e["value"])
            highest_pap = max(pap_all, key=lambda e: e["value"])
            gap = round(obs_max - pap_max, 4)
            hits.append(
                {
                    "rule": rule,
                    "module": "repo_code_v11",
                    "scanner_name": f"batch_v11/{rule}",
                    "score": 0.91,
                    "severity": "high",
                    "summary": (
                        f"{origin_label.title()} {mtype.upper()} ({obs_max:.3f}) contradicts "
                        f"paper reported {mtype.upper()} ({pap_max:.3f}; diff {gap:+.3f})"
                    ),
                    "contradiction_type": f"{mtype}_mismatch",
                    "metric": mtype,
                    "observed_best": obs_max,
                    "paper_max": pap_max,
                    "gap": gap,
                    "file_path": file_path,
                    "line_start": best_obs.get("cell_index") or 1,
                    "line_end": best_obs.get("cell_index") or 1,
                    "code_snippet": best_obs.get("output_excerpt", best_obs["line"]),
                    "notebook_output": best_obs["line"],
                    "paper_excerpt": highest_pap["line"],
                    **repo_meta,
                }
            )

    # 2) P-value significance reversal: notebook shows ONLY non-significant p >= 0.10 while paper claims p < 0.05
    obs_p = obs_by_metric.get("p_value") or []
    pap_p = paper_metrics.get("p_value") or []
    if obs_p and pap_p:
        obs_sig = [p for p in obs_p if p["value"] < 0.05]
        obs_nonsig = [p for p in obs_p if p["op"] in ("=", ">") and p["value"] >= 0.10]
        pap_sig = [p for p in pap_p if p["value"] < 0.05]
        pap_nonsig_matching = [
            p for p in pap_p if any(abs(p["value"] - o["value"]) <= 0.05 for o in obs_nonsig)
        ]
        if not obs_sig and obs_nonsig and pap_sig and not pap_nonsig_matching:
            rep_obs = min(obs_nonsig, key=lambda e: e["value"])
            rep_pap = min(pap_sig, key=lambda e: e["value"])
            hits.append(
                {
                    "rule": rule,
                    "module": "repo_code_v11",
                    "scanner_name": f"batch_v11/{rule}",
                    "score": 0.94,
                    "severity": "critical",
                    "summary": (
                        f"{origin_label.title()} reports non-significant p-value ({rep_obs['raw']}) "
                        f"with zero p<0.05 outputs, contradicting paper claim ({rep_pap['raw']})"
                    ),
                    "contradiction_type": "pvalue_significance_flip",
                    "metric": "p_value",
                    "observed_pvalue": rep_obs["value"],
                    "paper_pvalue": rep_pap["value"],
                    "file_path": file_path,
                    "line_start": rep_obs.get("cell_index") or 1,
                    "line_end": rep_obs.get("cell_index") or 1,
                    "code_snippet": rep_obs.get("output_excerpt", rep_obs["line"]),
                    "notebook_output": rep_obs["line"],
                    "paper_excerpt": rep_pap["line"],
                    **repo_meta,
                }
            )

    # 3) Sample count N mismatch (accounting for standard train/test split proportions!)
    obs_n = obs_by_metric.get("sample_n") or []
    pap_n = paper_metrics.get("sample_n") or []
    if obs_n and pap_n:
        pap_n_vals = [e["value"] for e in pap_n]
        split_ratios = (1.0, 0.8, 0.75, 0.7, 0.5, 0.3, 0.25, 0.2)
        matched_any = False
        for o in obs_n:
            ov = o["value"]
            for pv in pap_n_vals:
                if any(abs(ov - pv * r) / max(1.0, pv * r) <= 0.02 for r in split_ratios):
                    matched_any = True
                    break
            if matched_any:
                break
        if not matched_any:
            max_obs = max(obs_n, key=lambda e: e["value"])
            nearest_pap = min(pap_n, key=lambda e: abs(e["value"] - max_obs["value"]))
            rel_diff = abs(max_obs["value"] - nearest_pap["value"]) / max(1, nearest_pap["value"])
            if rel_diff > 0.20:
                hits.append(
                    {
                        "rule": rule,
                        "module": "repo_code_v11",
                        "scanner_name": f"batch_v11/{rule}",
                        "score": 0.89,
                        "severity": "high",
                        "summary": (
                            f"{origin_label.title()} total sample count (N={max_obs['value']}) contradicts "
                            f"paper reported N={nearest_pap['value']} ({rel_diff * 100:.1f}% difference)"
                        ),
                        "contradiction_type": "sample_n_mismatch",
                        "metric": "sample_n",
                        "observed_n": max_obs["value"],
                        "paper_n": nearest_pap["value"],
                        "relative_diff": round(rel_diff, 4),
                        "file_path": file_path,
                        "line_start": max_obs.get("cell_index") or 1,
                        "line_end": max_obs.get("cell_index") or 1,
                        "code_snippet": max_obs.get("output_excerpt", max_obs["line"]),
                        "notebook_output": max_obs["line"],
                        "paper_excerpt": nearest_pap["line"],
                        **repo_meta,
                    }
                )

    return hits


def detect_notebook_output_contradicts_paper(
    repo_dir: Path,
    files: list[str],
    paper_metrics: dict[str, list[dict[str, Any]]],
    repo_meta: dict[str, Any],
) -> list[dict[str, Any]]:
    if not paper_metrics:
        return []
    hits: list[dict[str, Any]] = []
    for rel in sorted(files):
        if not rel.lower().endswith(".ipynb"):
            continue
        path = repo_dir / rel
        if not path.is_file():
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        records = extract_notebook_saved_metrics(raw)
        if not records:
            continue
        hits.extend(
            compare_extracted_metrics_vs_paper(
                records,
                paper_metrics,
                rule="code_notebook_output_contradicts_paper",
                file_path=rel,
                repo_meta=repo_meta,
                origin_label="notebook",
            )
        )
    return hits


# ---------------------------------------------------------------------------
# 6. Detector 4: batch_v11/code_sandbox_repro_mismatch
# ---------------------------------------------------------------------------

ALLOWED_SANDBOX_MODULES = frozenset(
    {
        "math",
        "statistics",
        "random",
        "csv",
        "json",
        "collections",
        "itertools",
        "functools",
        "operator",
        "re",
        "string",
        "decimal",
        "fractions",
        "datetime",
        "time",
        "typing",
        "dataclasses",
        "enum",
        "copy",
        "bisect",
        "heapq",
        "array",
        "numbers",
        "warnings",
        "pathlib",
        "io",
        "numpy",
        "scipy",
        "pandas",
        "sklearn",
        "statsmodels",
        "matplotlib",
        "seaborn",
        "patsy",
        "xgboost",
        "lightgbm",
        "imblearn",
    }
)

FORBIDDEN_SANDBOX_MODULES = frozenset(
    {
        "os",
        "sys",
        "subprocess",
        "socket",
        "http",
        "urllib",
        "requests",
        "httpx",
        "aiohttp",
        "ftplib",
        "smtplib",
        "telnetlib",
        "xmlrpc",
        "ssl",
        "ctypes",
        "cffi",
        "multiprocessing",
        "concurrent",
        "threading",
        "pty",
        "fcntl",
        "signal",
        "shutil",
        "tempfile",
        "importlib",
        "builtins",
        "pickle",
        "marshal",
        "shelve",
        "webbrowser",
        "pip",
        "ensurepip",
        "venv",
        "code",
        "codeop",
        "compileall",
        "runpy",
        "inspect",
        "gc",
        "resource",
        "posix",
        "nt",
        "glob",
        "argparse",
        "click",
        "typer",
    }
)

FORBIDDEN_BUILTINS = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "breakpoint",
        "input",
    }
)

_DATA_REF_RX = re.compile(r"""['"]([^'"\n]+\.(?:csv|tsv))['"]""", re.IGNORECASE)


def is_safe_for_sandbox(script_path: Path, repo_dir: Path) -> tuple[bool, str]:
    """Static AST security & self-containment gate before sandboxed subprocess execution."""
    if script_path.suffix.lower() != ".py" or not script_path.is_file():
        return False, "not_python_file"
    try:
        size = script_path.stat().st_size
        if size == 0 or size > 512 * 1024:
            return False, "script_size_out_of_bounds"
        source = script_path.read_text(encoding="utf-8", errors="replace")
        tree = _parse_python_quiet(source)
        if tree is None:
            return False, "parse_error"
    except OSError:
        return False, "parse_error"

    # Must reference at least one local .csv/.tsv file bundled in repo_dir
    refs = _DATA_REF_RX.findall(source)
    if not refs:
        return False, "no_bundled_csv_tsv_reference"

    # Check total data size in repo <= 10 MB and at least one referenced data file exists
    data_files = [
        p for p in repo_dir.rglob("*") if p.is_file() and not p.is_symlink() and p.suffix.lower() in DATA_EXTENSIONS
    ]
    if not data_files:
        return False, "no_data_files_in_repo"
    if sum(p.stat().st_size for p in data_files) > MAX_SANDBOX_DATA_BYTES:
        return False, "data_exceeds_10mb"

    data_names = {p.name for p in data_files}
    data_rels = {p.relative_to(repo_dir).as_posix() for p in data_files}
    if not any(r.lstrip("./") in data_rels or Path(r).name in data_names for r in refs):
        return False, "referenced_data_file_missing"

    # Strict AST allowlist for imports & blocklist for dangerous builtins/paths
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in FORBIDDEN_SANDBOX_MODULES or top not in ALLOWED_SANDBOX_MODULES:
                    return False, f"disallowed_import:{top}"
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                return False, "relative_import"
            top = (node.module or "").split(".")[0]
            if top in FORBIDDEN_SANDBOX_MODULES or top not in ALLOWED_SANDBOX_MODULES:
                return False, f"disallowed_import:{top}"
        elif isinstance(node, ast.Call):
            fn = _call_name(node.func)
            if fn in FORBIDDEN_BUILTINS:
                return False, f"forbidden_call:{fn}"
            if fn == "open":
                # Only allow read-mode open() inside sandbox
                mode = "r"
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                    mode = node.args[1].value
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        mode = kw.value.value
                if any(ch in mode for ch in ("w", "a", "x", "+")):
                    return False, "write_open_disallowed"
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                if node.attr not in ("__name__", "__main__"):
                    return False, f"dunder_attr:{node.attr}"
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value
            if ".." in val or re.match(r"^/(?:etc|home|root|var|proc|sys|usr|tmp)/", val):
                return False, "unsafe_path_literal"
            if re.search(r"https?://", val):
                return False, "network_url_literal"

    return True, "safe"


_SANDBOX_HARNESS = r"""
import os, socket, sys, pathlib

def _blocked(*args, **kwargs):
    raise PermissionError("Network access is strictly disabled in sandbox")

socket.socket = _blocked
socket.create_connection = _blocked
socket.getaddrinfo = _blocked

script_path = sys.argv[1]
code = pathlib.Path(script_path).read_text(encoding="utf-8")
globs = {"__name__": "__main__", "__file__": script_path}
exec(compile(code, script_path, "exec"), globs)
"""


def run_in_sandbox(
    script_path: Path,
    repo_dir: Path,
    *,
    timeout_sec: int = 20,
    memory_limit_bytes: int = 1024**3,
    cpu_limit_sec: int = 15,
) -> dict[str, Any]:
    """Execute a verified-safe script in an isolated temp sandbox with read-only data & no network."""
    sandbox_root = Path(tempfile.mkdtemp(prefix="v11_sandbox_"))
    input_dir = sandbox_root / "input"
    work_dir = sandbox_root / "work"
    input_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        # Copy script and small CSV/TSV files into read-only input_dir, then symlink into work_dir
        rel_script = script_path.relative_to(repo_dir)
        ro_script = input_dir / rel_script
        ro_script.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(script_path, ro_script)

        for data_file in repo_dir.rglob("*"):
            if not data_file.is_file() or data_file.is_symlink():
                continue
            if data_file.suffix.lower() not in DATA_EXTENSIONS:
                continue
            rel = data_file.relative_to(repo_dir)
            ro_data = input_dir / rel
            ro_data.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(data_file, ro_data)

        # Make all input files read-only (0o444) and directories read+exec only (0o555)
        for p in sorted(input_dir.rglob("*"), reverse=True):
            os.chmod(p, 0o444 if p.is_file() else 0o555)
        os.chmod(input_dir, 0o555)

        # Symlink data files into work_dir (preserving relative layout AND flat basename if script is in subdir)
        for ro_item in input_dir.rglob("*"):
            if not ro_item.is_file():
                continue
            rel = ro_item.relative_to(input_dir)
            link_path = work_dir / rel
            link_path.parent.mkdir(parents=True, exist_ok=True)
            if not link_path.exists():
                os.symlink(ro_item, link_path)

        harness_path = work_dir / "_v11_sandbox_harness.py"
        harness_path.write_text(_SANDBOX_HARNESS, encoding="utf-8")

        run_cwd = (work_dir / rel_script.parent).resolve()
        target_script_arg = str(ro_script)

        # Stripped environment — ZERO secrets, ZERO tokens, single-threaded BLAS so RLIMIT_AS=1GB succeeds
        clean_env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(work_dir),
            "TMPDIR": str(work_dir),
            "MPLBACKEND": "Agg",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "NUMEXPR_NUM_THREADS": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONUNBUFFERED": "1",
        }

        def _apply_rlimits() -> None:
            resource.setrlimit(resource.RLIMIT_AS, (memory_limit_bytes, memory_limit_bytes))
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit_sec, cpu_limit_sec))
            resource.setrlimit(resource.RLIMIT_FSIZE, (10 * 1024 * 1024, 10 * 1024 * 1024))

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(harness_path), target_script_arg],
                cwd=str(run_cwd),
                env=clean_env,
                preexec_fn=_apply_rlimits,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            elapsed = round(time.monotonic() - t0, 3)
            return {
                "status": "ok" if proc.returncode == 0 else "error",
                "returncode": proc.returncode,
                "stdout": proc.stdout[:12000],
                "stderr": proc.stderr[:4000],
                "elapsed_sec": elapsed,
            }
        except subprocess.TimeoutExpired as exc:
            return {
                "status": "timeout",
                "returncode": -1,
                "stdout": (exc.stdout or "")[:4000] if isinstance(exc.stdout, str) else "",
                "stderr": "Sandbox timeout exceeded",
                "elapsed_sec": timeout_sec,
            }
    finally:
        # Restore write permissions on input_dir before recursive cleanup
        try:
            os.chmod(input_dir, 0o700)
            for p in input_dir.rglob("*"):
                try:
                    os.chmod(p, 0o700 if p.is_dir() else 0o600)
                except OSError:
                    pass
        except OSError:
            pass
        shutil.rmtree(sandbox_root, ignore_errors=True)


_DETERMINISTIC_REPRO_ERRORS = (
    "AssertionError",
    "ZeroDivisionError",
    "KeyError",
    "IndexError",
    "ValueError",
    "NameError",
    "TypeError",
)
_IGNORED_SANDBOX_ERRORS = (
    "ModuleNotFoundError",
    "ImportError",
    "FileNotFoundError",
    "MemoryError",
    "PermissionError",
)


def detect_sandbox_repro_mismatch(
    repo_dir: Path,
    files: list[str],
    paper_metrics: dict[str, list[dict[str, Any]]],
    repo_meta: dict[str, Any],
    *,
    notebook_metrics_by_type: dict[str, list[float]] | None = None,
    max_scripts: int = 6,
) -> list[dict[str, Any]]:
    """Run eligible self-contained scripts in an isolated sandbox and flag contradictions or fatal bugs."""
    hits: list[dict[str, Any]] = []
    executed = 0

    for rel in sorted(files):
        if executed >= max_scripts:
            break
        if not rel.lower().endswith(".py"):
            continue
        script_path = repo_dir / rel
        safe, _reason = is_safe_for_sandbox(script_path, repo_dir)
        if not safe:
            continue

        executed += 1
        res = run_in_sandbox(script_path, repo_dir)
        if res["status"] == "timeout":
            continue

        if res["status"] == "ok":
            stdout = res["stdout"]
            extracted = extract_metrics_from_text(stdout, source_context="", is_paper=False)
            if not extracted:
                continue

            # 1) Compare against paper metrics
            if paper_metrics:
                paper_hits = compare_extracted_metrics_vs_paper(
                    [{"cell_index": 1, "output_excerpt": stdout[:800], "metrics": extracted}],
                    paper_metrics,
                    rule="code_sandbox_repro_mismatch",
                    file_path=rel,
                    repo_meta=repo_meta,
                    origin_label="sandbox re-execution",
                    min_gap=0.08,
                )
                for h in paper_hits:
                    h["sandbox_output"] = stdout[:1500]
                    h["sandbox_elapsed_sec"] = res["elapsed_sec"]
                    hits.append(h)

            # 2) Compare against saved notebook outputs in the same repository
            if notebook_metrics_by_type:
                for mtype in ("auc", "accuracy", "sensitivity", "specificity", "f1", "r2"):
                    nb_vals = notebook_metrics_by_type.get(mtype) or []
                    sb_entries = extracted.get(mtype) or []
                    if not nb_vals or not sb_entries:
                        continue
                    sb_vals = [e["value"] for e in sb_entries]
                    if any(abs(sv - nv) <= 0.05 for sv in sb_vals for nv in nb_vals):
                        continue
                    sb_best = max(sb_vals)
                    nb_best = max(nb_vals)
                    gap = round(nb_best - sb_best, 4)
                    if abs(gap) >= 0.06:
                        hits.append(
                            {
                                "rule": "code_sandbox_repro_mismatch",
                                "module": "repo_code_v11",
                                "scanner_name": "batch_v11/code_sandbox_repro_mismatch",
                                "score": 0.96,
                                "severity": "critical" if abs(gap) >= 0.10 else "high",
                                "summary": (
                                    f"Sandboxed re-execution of `{rel}` produced {mtype.upper()}={sb_best:.3f}, "
                                    f"contradicting saved notebook output {nb_best:.3f} (diff {gap:+.3f})"
                                ),
                                "contradiction_type": "sandbox_vs_notebook_mismatch",
                                "metric": mtype,
                                "sandbox_best": sb_best,
                                "notebook_best": nb_best,
                                "gap": gap,
                                "file_path": rel,
                                "line_start": 1,
                                "line_end": 1,
                                "code_snippet": stdout[:1000],
                                "sandbox_output": stdout[:1500],
                                "sandbox_elapsed_sec": res["elapsed_sec"],
                                **repo_meta,
                            }
                        )
        else:
            stderr = res.get("stderr") or ""
            if any(ign in stderr for ign in _IGNORED_SANDBOX_ERRORS):
                continue
            matched_err = next((e for e in _DETERMINISTIC_REPRO_ERRORS if e in stderr), None)
            if matched_err:
                # Extract line number in target script from traceback if available
                tb_lines = re.findall(r'line (\d+), in ', stderr)
                err_line = int(tb_lines[-1]) if tb_lines else 1
                hits.append(
                    {
                        "rule": "code_sandbox_repro_mismatch",
                        "module": "repo_code_v11",
                        "scanner_name": "batch_v11/code_sandbox_repro_mismatch",
                        "score": 0.90 if matched_err == "AssertionError" else 0.85,
                        "severity": "high",
                        "summary": f"Self-contained script `{rel}` failed sandboxed re-execution with `{matched_err}`",
                        "contradiction_type": "sandbox_runtime_repro_failure",
                        "error_type": matched_err,
                        "file_path": rel,
                        "line_start": err_line,
                        "line_end": err_line,
                        "code_snippet": stderr[-1000:],
                        "sandbox_output": res.get("stdout", "")[:800],
                        "sandbox_stderr": stderr[-1500:],
                        "sandbox_elapsed_sec": res["elapsed_sec"],
                        **repo_meta,
                    }
                )

    return hits


# ---------------------------------------------------------------------------
# 7. End-to-End Repository Audit Entrypoint
# ---------------------------------------------------------------------------


def audit_repository(
    repo_dir: Path,
    files: list[str],
    *,
    repo_url: str,
    repo_provider: str = "github",
    repo_id: str = "",
    commit_sha: str | None = None,
    jats_xml: str | bytes | None = None,
    paper_metrics: dict[str, list[dict[str, Any]]] | None = None,
    enable_sandbox: bool = True,
) -> list[dict[str, Any]]:
    """Run all 4 Pillar-3 detectors on a local repository directory and return deduplicated hits."""
    repo_meta = {
        "repo_url": repo_url,
        "repo_provider": repo_provider,
        "repo_id": repo_id,
        "commit_sha": commit_sha,
    }
    if paper_metrics is None and jats_xml:
        paper_metrics = extract_paper_metrics(jats_xml)
    paper_metrics = paper_metrics or {}

    hits: list[dict[str, Any]] = []

    # 1) ML train/test data leakage
    hits.extend(detect_train_test_leakage(repo_dir, files, repo_meta))

    # 2) Hardcoded metric/p-value override, seed cherry-picking, silent sample drop
    hits.extend(detect_hardcoded_override_or_p_hacking(repo_dir, files, repo_meta))

    # 3) Saved notebook outputs vs paper metrics
    nb_hits = detect_notebook_output_contradicts_paper(repo_dir, files, paper_metrics, repo_meta)
    hits.extend(nb_hits)

    # Collect saved notebook numeric values to cross-check against sandbox re-execution
    nb_metrics_by_type: dict[str, list[float]] = defaultdict(list)
    for rel in files:
        if rel.lower().endswith(".ipynb"):
            p = repo_dir / rel
            if p.is_file():
                try:
                    recs = extract_notebook_saved_metrics(p.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    recs = []
                for rec in recs:
                    for mtype, entries in rec["metrics"].items():
                        if mtype in ("auc", "accuracy", "sensitivity", "specificity", "f1", "r2"):
                            for e in entries:
                                if not e.get("is_baseline_or_toy"):
                                    nb_metrics_by_type[mtype].append(e["value"])

    # 4) Sandboxed re-execution of self-contained Python scripts
    if enable_sandbox:
        hits.extend(
            detect_sandbox_repro_mismatch(
                repo_dir,
                files,
                paper_metrics,
                repo_meta,
                notebook_metrics_by_type=nb_metrics_by_type,
            )
        )

    # Compute deterministic fingerprint for each hit and deduplicate
    deduped: list[dict[str, Any]] = []
    seen_fps: set[str] = set()
    for hit in hits:
        fp_payload = {
            "rule": hit["rule"],
            "repo_url": hit.get("repo_url"),
            "file_path": hit.get("file_path"),
            "line_start": hit.get("line_start"),
            "subtype": hit.get("leakage_subtype")
            or hit.get("manipulation_subtype")
            or hit.get("contradiction_type"),
            "metric": hit.get("metric"),
        }
        fp = hashlib.sha256(json.dumps(fp_payload, sort_keys=True).encode("utf-8")).hexdigest()
        if fp in seen_fps:
            continue
        seen_fps.add(fp)
        hit["fingerprint"] = fp
        deduped.append(hit)

    return deduped
