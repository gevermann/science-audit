"""Offline planted and negative controls. Run via unittest from project root."""

import unittest
from typing import ClassVar
from unittest.mock import patch

from tools.scanners import accession_ethics_retraction_scanner as s


def paper(site, title="Lung cancer", quote="IRB approved KY2019-042", trial=""):
    return {
        "affs": [site],
        "title": title,
        "approvals": {"KY2019-042": quote},
        "authors": [],
        "trials": [trial] if trial else [],
    }


class Ethics(unittest.TestCase):
    def test_extraction(self):
        for code in [
            "KY2019-042",
            "IRB-2018-0123",
            "2020-A-015",
            "S2019-088-01",
            "DWLL-2020-014",
            "IRB00001052-13074",
        ]:
            with self.subTest(code=code):
                self.assertEqual(
                    list(s.approvals(f"Ethics committee approval no. {code}.")), [code]
                )
        self.assertEqual(
            list(s.approvals("IACUC approved DWLL–2020–014")), ["DWLL-2020-014"]
        )

    def test_generic(self):
        for code in [
            "2020",
            "001",
            "1234",
            "Helsinki",
            "grant no. KY2019-042",
            "TCGA-2020-014",
            "NCT01234567",
            "2010/63/EU",
            "IRB00002556",
            "UKB123456",
            "R01CA123456",
        ]:
            with self.subTest(code=code):
                self.assertFalse(list(s.approvals("Ethics committee approval " + code)))
        self.assertFalse(list(s.approvals("Supported by grant KY2019-042.")))

    def test_positive(self):
        for pair in [
            (paper("Alpha Hospital"), paper("Bravo Hospital")),
            (paper("Alpha"), paper("Alpha", "Breast cancer")),
            (
                paper("Alpha"),
                paper("Alpha", quote="IACUC approved for mice KY2019-042"),
            ),
            (
                paper("Alpha", quote="Animal ethics for rats"),
                paper("Alpha", quote="Animal ethics for mice"),
            ),
        ]:
            self.assertEqual(
                len(list(s.ethics_edges(dict(zip(["PMC1", "PMC2"], pair))))), 1
            )

    def test_negative(self):
        for pair in [
            (paper("Alpha"), paper("Alpha")),
            (paper("Alpha"), paper("Bravo", title="Biobank analysis")),
            (paper("Alpha", trial="NCT00001234"), paper("Bravo", trial="NCT00001234")),
            (paper("Alpha"), paper("Bravo", title="Follow-up study")),
            (paper("Alpha"), paper("Bravo", quote="Multicenter study")),
        ]:
            self.assertFalse(list(s.ethics_edges(dict(zip(["PMC1", "PMC2"], pair)))))


class Repository(unittest.TestCase):
    study: ClassVar[dict] = {
        "authors": ["lima"],
        "affs": ["Northside University"],
        "year": "2024",
    }
    record: ClassVar[dict] = {
        "taxon": "Mus musculus",
        "n_samples": 50,
        "pdat": "2017/12/15",
    }
    owner: ClassVar[dict] = {
        "authors": ["dane"],
        "institution": "Southside University",
        "submitted": "2016",
    }
    claim = "Our newly sequenced data were deposited under GSE12345."

    def hits(self, sentence, record=None, owner=None):
        return [
            x["kind"]
            for x in s.assertions("GSE12345", [sentence])
            if s.conflicts(x, record or self.record, self.study, owner)
        ]

    def test_positive(self):
        for quote in [
            "GSE12345 contains 51 samples.",
            "GSE12345 included 35 tumor samples and 16 normal samples.",
            "The trial (GSE12345) cohort: 207 total samples.",
            "We downloaded 1,100 samples from GSE12345.",
        ]:
            self.assertEqual(self.hits(quote), ["count"])
        self.assertEqual(
            self.hits("Human patient samples from GSE12345 were examined."), ["species"]
        )
        self.assertEqual(
            self.hits("GSE12345 contains rat samples.", {"taxon": "Homo sapiens"}),
            ["species"],
        )
        self.assertEqual(self.hits(self.claim, owner=self.owner), ["ownership"])

    def test_negative(self):
        for quote in [
            "GSE12345 contains 50 samples.",
            "GSE12345 included 14 tumor samples and 16 normal samples.",
            "GSE12345 with 20 samples.",
            "We used 51 samples from GSE12345 and GSE12346.",
            "GSE12345 contained 60 simulated samples.",
            "We downloaded GSE12345 from the public repository.",
            "GSE12345 includes 10 mouse samples.",
            "GSE12345 contains 90 cells.",
            "GSE12345 comprises human and mouse samples.",
        ]:
            self.assertEqual(self.hits(quote), [])
        self.assertFalse(
            self.hits(
                "GSE12345 contains human samples.",
                {"taxon": "Homo sapiens; Mus musculus"},
            )
        )
        for owner in [
            None,
            {**self.owner, "submitted": "2023"},
            {**self.owner, "authors": ["lima"]},
            {**self.owner, "institution": "Northside Hospital"},
            {**self.owner, "authors": []},
        ]:
            self.assertFalse(self.hits(self.claim, owner=owner))

    def test_inline_citation(self):
        xml = b'<article><front><article-meta/></front><body><p>GSE12345<xref ref-type="bibr">25</xref></p></body></article>'
        with patch.object(s, "raw_xml", return_value=xml):
            self.assertEqual(
                list(s.extract_one(("PMC1", "unused"))[1]["claims"]), ["GSE12345"]
            )


class Guideline(unittest.TestCase):
    def lookup(self, body, kind="Retracted Publication", index=None):
        raw = (
            "<article><body>"
            + body
            + '</body><back><ref-list><ref id="A"/><ref id="B"><pub-id pub-id-type="pmid">12345678</pub-id><pub-id pub-id-type="doi">10.1234/AbC</pub-id></ref><ref id="C"/></ref-list></back></article>'
        ).encode()
        refs = s.guideline_refs(s.parse(raw))
        with patch.object(s, "raw_xml", return_value=raw):
            rows = s.cited_retractions(
                "PMC1",
                {"refs": refs, "path": "demo", "year": "2020"},
                {"12345678": {"pubtype": [kind]}},
                index or {},
            )
            return [r for r in rows if r["possible_support"]]

    def test_positive(self):
        direct = '<p>We recommend therapy <xref ref-type="bibr" rid="B">2</xref>.</p>'
        self.assertTrue(self.lookup(direct))
        self.assertTrue(
            self.lookup(
                '<tr><td>We recommend therapy</td><td><xref ref-type="bibr" rid="B">2</xref></td></tr>'
            )
        )
        self.assertTrue(
            self.lookup(
                '<sec><title>Recommendation</title><p>We suggest against it.</p></sec><sec><title>Evidence summary</title><p>Three trials <xref ref-type="bibr" rid="A">1</xref>–<xref ref-type="bibr" rid="C">3</xref>.</p></sec>'
            )
        )
        for year, label in [
            ("2018", "predated"),
            ("2020", "same year, check dates"),
            ("2021", "postdated"),
        ]:
            result = self.lookup(
                direct, "Journal Article", {"10.1234/abc": {"date": year + "-05-01"}}
            )
            self.assertEqual(result[0]["chronology"], label)

    def test_negative(self):
        for lead in [
            "This trial was retracted and we recommend caution",
            "Described elsewhere",
            "We excluded this trial and recommend a review",
            "We suggest caution after withdrawal",
        ]:
            self.assertFalse(
                self.lookup(f'<p>{lead} <xref ref-type="bibr" rid="B">2</xref></p>')
            )
        for kind in [
            "Retraction Notice",
            "Retraction of Publication",
            "Randomized Controlled Trial",
        ]:
            self.assertFalse(
                self.lookup(
                    '<p>We recommend therapy <xref ref-type="bibr" rid="B">2</xref></p>',
                    kind,
                )
            )
        self.assertFalse(self.lookup("<p>We suggest therapy.</p>"))
