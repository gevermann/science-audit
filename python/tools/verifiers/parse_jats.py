"""Parse PMC JATS XML into clean structured JSON (sections, tables, figures, supplements)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from lxml import etree


def _clean_text(elem: etree._Element | None) -> str:
    if elem is None:
        return ""
    text = "".join(elem.itertext())
    return re.sub(r"\s+", " ", text).strip()


def _parse_table(tw: etree._Element) -> dict[str, Any]:
    label = _clean_text(tw.find(".//label"))
    caption = _clean_text(tw.find(".//caption"))
    headers: list[list[str]] = []
    rows: list[list[str]] = []

    table = tw.find(".//table")
    if table is not None:
        for tr in table.findall(".//thead/tr"):
            headers.append([_clean_text(cell) for cell in tr.findall("./*")])
        for tr in table.findall(".//tbody/tr"):
            rows.append([_clean_text(cell) for cell in tr.findall("./*")])
        if not rows and not headers:
            for tr in table.findall(".//tr"):
                rows.append([_clean_text(cell) for cell in tr.findall("./*")])

    foot = _clean_text(tw.find(".//table-wrap-foot"))
    return {
        "id": tw.get("id", ""),
        "label": label,
        "caption": caption,
        "headers": headers,
        "rows": rows,
        "footnote": foot,
    }


def parse_jats_file(xml_path: Path) -> dict[str, Any]:
    parser = etree.XMLParser(recover=True, remove_comments=True)
    tree = etree.parse(str(xml_path), parser)
    root = tree.getroot()

    title = _clean_text(root.find(".//article-meta/title-group/article-title"))
    journal = _clean_text(root.find(".//journal-meta//journal-title"))
    doi = _clean_text(root.find(".//article-meta/article-id[@pub-id-type='doi']"))
    pmcid = _clean_text(root.find(".//article-meta/article-id[@pub-id-type='pmc']"))
    if pmcid and not pmcid.startswith("PMC"):
        pmcid = f"PMC{pmcid}"

    year_text = _clean_text(root.find(".//article-meta/pub-date/year"))
    year = int(year_text) if year_text.isdigit() else None

    authors: list[str] = []
    for contrib in root.findall(".//article-meta//contrib[@contrib-type='author']"):
        surname = _clean_text(contrib.find(".//name/surname"))
        given = _clean_text(contrib.find(".//name/given-names"))
        full = f"{given} {surname}".strip()
        if full:
            authors.append(full)

    abstract = _clean_text(root.find(".//article-meta/abstract"))

    sections: list[dict[str, str]] = []
    body = root.find(".//body")
    if body is not None:
        for sec in body.findall("./sec"):
            sec_title = _clean_text(sec.find("./title"))
            sec_text = _clean_text(sec)
            sections.append({"title": sec_title, "text": sec_text})
        if not sections:
            sections.append({"title": "Body", "text": _clean_text(body)})

    tables = [_parse_table(tw) for tw in root.findall(".//table-wrap")]

    figures: list[dict[str, str]] = []
    xlink_ns = "{http://www.w3.org/1999/xlink}href"
    for fig in root.findall(".//fig"):
        graphic = fig.find(".//graphic")
        figures.append(
            {
                "id": fig.get("id", ""),
                "label": _clean_text(fig.find("./label")),
                "caption": _clean_text(fig.find("./caption")),
                "href": graphic.get(xlink_ns, "") if graphic is not None else "",
            }
        )

    supplements: list[dict[str, str]] = []
    for sm in root.findall(".//supplementary-material"):
        media = sm.find(".//media")
        href = sm.get(xlink_ns, "") or (media.get(xlink_ns, "") if media is not None else "")
        supplements.append(
            {
                "id": sm.get("id", ""),
                "label": _clean_text(sm.find("./label")),
                "caption": _clean_text(sm.find("./caption")),
                "href": href,
            }
        )

    data_avail = ""
    for note in root.findall(".//notes"):
        ntype = (note.get("notes-type") or "").lower()
        ntitle = _clean_text(note.find("./title")).lower()
        if "data" in ntype or "data availability" in ntitle:
            data_avail = _clean_text(note)
            break

    return {
        "title": title,
        "journal": journal,
        "doi": doi,
        "pmcid": pmcid,
        "year": year,
        "authors": authors,
        "abstract": abstract,
        "data_availability": data_avail,
        "sections": sections,
        "tables": tables,
        "figures": figures,
        "supplements": supplements,
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: parse_jats.py <path/to/article.xml> [out.json]", file=sys.stderr)
        sys.exit(1)
    xml_path = Path(sys.argv[1])
    parsed = parse_jats_file(xml_path)
    if len(sys.argv) >= 3:
        Path(sys.argv[2]).write_text(json.dumps(parsed, indent=2))
    else:
        print(json.dumps(parsed, indent=2))


if __name__ == "__main__":
    main()
