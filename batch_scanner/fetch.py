"""Fetch one version of one PMC article into bounded, ephemeral storage."""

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
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"
EU = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
FIGURES = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
XML = {".xml", ".nxml"}
BOOKS = {".xlsx", ".csv"}
ASSETS = FIGURES | XML | BOOKS | {".pdf"}
LIMIT = 512 << 20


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

    def fetch(self, paper, *, xml_only=False):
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
