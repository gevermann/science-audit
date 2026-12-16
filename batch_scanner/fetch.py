"""Fetch one version of one PMC article into bounded, ephemeral storage."""

import os
import re
import shutil
import tarfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from urllib.parse import quote, urlparse

import requests
from defusedxml import ElementTree as ET
from lxml import etree
from lxml import html as markup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"
EU = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
FIGURES = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
XML = {".xml", ".nxml"}
BOOKS = {".xlsx", ".csv", ".tsv"}
ASSETS = FIGURES | XML | BOOKS | {".pdf"}
LIMIT = 512 << 20
PUBLISHER_BOOK_MAX_FILES = 24
PUBLISHER_BOOK_MAX_BYTES = int(os.getenv("PUBLISHER_BOOK_MAX_BYTES", str(60 << 20)))
ALLOWED_PUBLISHER_HOSTS = (
    "static-content.springer.com",
    "cdn.elifesciences.org",
    "journals.plos.org",
    "ndownloader.figshare.com",
    "figshare.com",
    "zenodo.org",
    "datadryad.org",
    "osf.io",
)
SPRINGER_ESM_RX = re.compile(
    r"https://static-content\.springer\.com/esm/[^\"'\s<>]+?\.(?:xlsx|csv|tsv|zip)(?:\?[^\"'\s<>]*)?",
    re.IGNORECASE,
)
ELIFE_BOOK_RX = re.compile(
    r"https://cdn\.elifesciences\.org/articles/[^\"'\s<>]+?\.(?:xlsx|csv|tsv|zip)(?:\?[^\"'\s<>]*)?",
    re.IGNORECASE,
)
XML_BOOK_URL_RX = re.compile(
    r"https://[A-Za-z0-9.-]+/[^\"'\s<>]+?\.(?:xlsx|csv|tsv|zip)(?:\?[^\"'\s<>]*)?",
    re.IGNORECASE,
)


class Package:
    def __init__(self, root):
        self.root = root
        self.remaining = LIMIT
        self.lock = Lock()
        self.session = requests.Session()
        self.session.mount(
            "https://",
            HTTPAdapter(
                max_retries=Retry(
                    total=2,
                    backoff_factor=0.5,
                    status_forcelist=[429, 500, 502, 503, 504],
                )
            ),
        )

    def copy(self, source, name):
        with (self.root / name).open("xb") as out:
            while chunk := source.read(1 << 18):
                with self.lock:
                    self.remaining -= len(chunk)
                    if self.remaining < 0:
                        raise ValueError("package limit")
                out.write(chunk)

    def download(self, url, name):
        with self.session.get(url, stream=True, timeout=(6, 30)) as r:
            r.raise_for_status()
            r.raw.decode_content = True
            self.copy(r.raw, name)

    def unpack(self, name, depth=0):
        if depth > 2:
            raise ValueError("archive depth")
        path = self.root / name
        iszip = name.lower().endswith(".zip")
        with zipfile.ZipFile(path) if iszip else tarfile.open(path, "r|gz") as archive:
            for i, item in enumerate(archive.infolist() if iszip else archive):
                if i >= 5000:
                    raise ValueError("archive limit")
                if not iszip and not item.isfile():
                    continue
                file = Path(item.filename if iszip else item.name)
                ext = file.suffix.lower()
                if ext not in ASSETS | {".zip"}:
                    continue
                dest = f"{path.stem[:35]}-{i}-{file.name[-130:]}"
                with archive.open(item) if iszip else archive.extractfile(item) as src:
                    self.copy(src, dest)
                if ext == ".zip":
                    self.unpack(dest, depth + 1)
        path.unlink()

    def s3(self, paper):
        pmc = paper["pmcid"]
        key = paper.get("s3_key") or ""
        if key.endswith((".tar.gz", ".tgz")):
            self.download(S3 + quote(key), "article.tgz")
            self.unpack("article.tgz")
            return
        # NIH's versioned layout stores siblings next to the article XML.
        prefix = key.split("/")[0]
        params = {
            "list-type": 2,
            "prefix": prefix + "/"
            if re.fullmatch(pmc + r"\.\d+", prefix)
            else pmc + ".",
        }
        versions = {}
        while True:
            with self.session.get(S3, params=params, timeout=15) as r:
                r.raise_for_status()
                root = ET.fromstring(r.content)
            for item in root.findall("{*}Contents"):
                k = item.findtext("{*}Key")
                match = re.match(pmc + r"\.(\d+)/", k)
                if match and Path(k).suffix.lower() in ASSETS | {".zip"}:
                    versions.setdefault(int(match[1]), []).append(
                        (k, int(item.findtext("{*}Size")))
                    )
            token = root.findtext("{*}NextContinuationToken")
            if not token:
                break
            params["continuation-token"] = token
        objects = versions[max(versions)]
        if sum(n for k, n in objects) > LIMIT:
            raise ValueError("package limit")

        def get(pair):
            i, (k, n) = pair
            name = f"{i}-{Path(k).name[-150:]}"
            self.download(S3 + quote(k), name)
            if (self.root / name).stat().st_size != n:
                raise ValueError("short object")
            if name.lower().endswith(".zip"):
                self.unpack(name)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(get, enumerate(objects)))

    def ftp(self, paper):
        path = urlparse(paper.get("ftp_path") or "").path.lstrip("/")
        if not path:
            with self.session.get(
                "https://www.ncbi.nlm.nih.gov/pmc/utils/oa/oa.fcgi",
                params={"id": paper["pmcid"]},
                timeout=15,
            ) as r:
                r.raise_for_status()
                link = ET.fromstring(r.content).find(".//link[@format='tgz']")
                if link is None:
                    raise ValueError("no package")
                path = urlparse(link.attrib["href"]).path.lstrip("/")
        self.download(
            "https://ftp.ncbi.nlm.nih.gov/"
            + ("" if path.startswith("pub/") else "pub/pmc/")
            + quote(path),
            "article.tgz",
        )
        self.unpack("article.tgz")

    def europe(self, paper):
        base = EU + paper["pmcid"] + "/"
        self.europe_xml(paper)
        try:
            self.download(base + "supplementaryFiles", "supp.zip")
            self.unpack("supp.zip")
        except requests.HTTPError as e:
            if e.response.status_code != 404:
                raise

    def s3_xml(self, paper):
        key = paper.get("s3_key") or ""
        if Path(key).suffix.lower() not in XML:
            raise ValueError("no XML key")
        self.download(S3 + quote(key), "article.xml")

    def europe_xml(self, paper):
        self.download(EU + paper["pmcid"] + "/fullTextXML", "article.xml")

    def _download_bounded(self, url, name, max_bytes=PUBLISHER_BOOK_MAX_BYTES):
        with self.session.get(
            url,
            stream=True,
            timeout=(5, 15),
            headers={"User-Agent": "ScienceAudit/2.0 (https://audit.science)"},
        ) as r:
            r.raise_for_status()
            cl = r.headers.get("Content-Length")
            if cl and cl.isdigit() and int(cl) > max_bytes:
                raise ValueError("publisher file too large")
            r.raw.decode_content = True
            written = 0
            target = self.root / name
            out = target.open("xb")
            try:
                with out:
                    while chunk := r.raw.read(1 << 18):
                        written += len(chunk)
                        if written > max_bytes:
                            raise ValueError("publisher file too large")
                        with self.lock:
                            self.remaining -= len(chunk)
                            if self.remaining < 0:
                                raise ValueError("package limit")
                        out.write(chunk)
            except Exception:
                target.unlink(missing_ok=True)
                raise

    def _discover_publisher_book_urls(
        self, paper, *, include_xml=True, strict=False, on_article=None
    ):
        """Find publicly downloadable publisher Source Data (.xlsx/.csv/.tsv) URLs."""
        urls = []
        seen = set()

        priority = set()

        def discover(text, pattern):
            for match in pattern.finditer(text):
                add_url(match[0])
            if not text.strip():
                return
            try:
                tree = markup.fromstring(text.encode("utf-8"))
            except etree.ParserError:
                return
            for a in tree.xpath("//a|//ext-link"):
                label = a.get("title", "") + " " + a.text_content()
                if re.search(r"source[ _-]+data", label, re.IGNORECASE):
                    href = a.get("href") or a.get("xlink:href", "")
                    if pattern.fullmatch(href):
                        add_url(href)
                        priority.add(href)

        def add_url(u):
            u = u.rstrip(").,;")
            host = (urlparse(u).hostname or "").lower()
            if u not in seen and any(
                host == h or host.endswith("." + h) for h in ALLOWED_PUBLISHER_HOSTS
            ):
                seen.add(u)
                urls.append(u)

        # 1) Direct spreadsheet URLs already embedded in fetched PMC XML
        for f in sorted(self.root.iterdir()) if include_xml else ():
            if f.suffix.lower() in XML:
                try:
                    txt = f.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                discover(txt, XML_BOOK_URL_RX)

        doi = (paper.get("doi") or "").strip()

        # 2) Springer Nature family (10.1038/...): public static-content.springer.com ESM links
        if doi.lower().startswith("10.1038/"):
            suffix = doi.split("/", 1)[1]
            article_url = f"https://www.nature.com/articles/{quote(suffix, safe='.-_')}"
            pattern = SPRINGER_ESM_RX
        elif doi.lower().startswith("10.7554/elife."):
            art_id = doi.split(".", 2)[-1].split(".")[0]
            article_url = f"https://elifesciences.org/articles/{quote(art_id, safe='')}"
            pattern = ELIFE_BOOK_RX
        else:
            article_url = None

        if article_url:
            try:
                r = self.session.get(
                    article_url,
                    timeout=(5, 12),
                    headers={
                        "User-Agent": "Mozilla/5.0 (compatible; ScienceAudit/2.0; +https://audit.science)"
                    },
                )
                r.raise_for_status()
                if len(r.content) > 4_000_000:
                    raise ValueError("article HTML too large")
                discover(r.text, pattern)
                if on_article:
                    on_article(r.text)
            except Exception:
                if strict:
                    raise

        urls.sort(key=lambda url: url not in priority)
        return urls[:PUBLISHER_BOOK_MAX_FILES]

    def download_tables(self, url, name, slots=PUBLISHER_BOOK_MAX_FILES):
        """Return local tables. Never use archive paths as destinations or recurse."""
        if slots <= 0 or Path(name).name != name:
            return []
        target = self.root / name
        self._download_bounded(url, name)
        if target.suffix.lower() != ".zip":
            return [target]
        tables = []
        try:
            with zipfile.ZipFile(target) as archive:
                if len(archive.filelist) > 5000:
                    return []
                for i, item in enumerate(archive.filelist):
                    path = Path(item.filename)
                    if len(tables) >= slots:
                        break
                    if (
                        path.suffix.lower() not in BOOKS
                        or path.is_absolute()
                        or ".." in path.parts
                        or chr(92) in item.filename
                        or item.flag_bits & 1
                        or item.is_dir()
                        or item.compress_type
                        not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        or item.file_size
                        > min(
                            PUBLISHER_BOOK_MAX_BYTES,
                            self.remaining,
                            200 * item.compress_size,
                        )
                    ):
                        continue
                    dest = self.root / f"{target.stem[:35]}-{i}-{path.name[-130:]}"
                    if dest.exists():
                        continue
                    try:
                        with archive.open(item) as src:
                            self.copy(src, dest.name)
                    except Exception:
                        dest.unlink(missing_ok=True)
                        raise
                    tables.append(dest)
            return tables
        except Exception:
            for table in tables:
                table.unlink(missing_ok=True)
            raise
        finally:
            target.unlink(missing_ok=True)

    def enrich_publisher_books(self, paper):
        """Best-effort fetch of public publisher Source Data spreadsheets missing from PMC."""
        existing_names = {
            re.sub(r"^\d+-", "", p.name).lower()
            for p in self.root.iterdir()
            if p.suffix.lower() in BOOKS
        }
        # Only hit publisher HTML if the PMC package has no spreadsheets yet (or NIHMS deposit).
        has_books = bool(existing_names)
        is_nihms = paper.get("corpus_source") == "nih_author_manuscript"
        if has_books and not is_nihms:
            return 0
        urls = self._discover_publisher_book_urls(paper)
        return len(self.fetch_tables(urls, existing_names))

    def fetch_tables(self, urls, existing_names=None, *, errors=None):
        existing_names = set(existing_names or ())
        downloaded = []
        for idx, url in enumerate(urls):
            if len(downloaded) >= PUBLISHER_BOOK_MAX_FILES:
                break
            raw_name = Path(urlparse(url).path).name[-130:]
            if not raw_name or Path(raw_name).suffix.lower() not in BOOKS | {".zip"}:
                continue
            if raw_name.lower() in existing_names:
                continue
            dest = f"pub{idx}-{raw_name}"
            try:
                downloaded.extend(
                    self.download_tables(
                        url, dest, PUBLISHER_BOOK_MAX_FILES - len(downloaded)
                    )
                )
                existing_names.add(raw_name.lower())

            except Exception as exc:  # noqa: BLE001 -- optional publisher asset
                if errors is not None:
                    errors.append({"url": url, "error": type(exc).__name__})
        return downloaded

    def fetch(self, paper, *, xml_only=False, fetch_publisher_books=True):
        errors = []
        try:
            providers = (
                (self.s3_xml, self.europe_xml)
                if xml_only
                else (self.s3, self.ftp, self.europe)
            )
            for provider in providers:
                try:
                    provider(paper)
                    if not any(
                        p.suffix.lower() in XML
                        or (not xml_only and p.suffix.lower() == ".pdf")
                        for p in self.root.iterdir()
                    ):
                        raise ValueError("no full text")
                    if not xml_only and fetch_publisher_books:
                        self.enrich_publisher_books(paper)
                    return provider.__name__
                except Exception as exc:  # noqa: BLE001 -- isolate malformed public inputs
                    errors.append(provider.__name__ + "=" + type(exc).__name__)
                    shutil.rmtree(self.root)
                    self.root.mkdir()
                    self.remaining = LIMIT
            raise FetchError(",".join(errors))
        finally:
            self.session.close()


class FetchError(Exception):
    pass


def fetch_publisher_assets_by_doi(doi, root):
    """Download public tables into a per-paper directory and return their paths."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    pkg = Package(root)
    try:
        return pkg.fetch_tables(
            pkg._discover_publisher_book_urls({"doi": doi}, include_xml=False)
        )
    finally:
        pkg.session.close()
