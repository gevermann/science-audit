"""Frozen synthetic checks. Run with python -B -m unittest tests.test_crosspaper_tabhash_v2_ethics."""

import unittest

from tools.scanners import crosspaper_tabhash_v2_ethics_scanner as s

MEANS = [f"{i + 12}.3 ± {i + 1}.4" for i in range(6)]
INTERVALS = [f"{i + 2}.34 ({i + 1}.03–{i + 3}.87)" for i in range(6)]
DECIMALS = [f"{i + 3}.{i + 28}" for i in range(10)]


def table(values=MEANS, caption="Outcomes", header="Mean ± SD", second="", extra=""):
    rows = "".join(
        f"<tr><td>Variable {i}</td>{extra}<td>{v}</td>"
        + (f"<td>{v}</td>" if second else "")
        + "</tr>"
        for i, v in enumerate(values)
    )
    return f"<table-wrap><caption>{caption}</caption><table><thead><tr><th>Item</th><th>{header}</th><th>{second}</th></tr></thead><tbody>{rows}</tbody></table></table-wrap>"


def paper(
    i, tab="", text="", title="", kind="research-article", author="", site="", ref=""
):
    xml = f"""<article><front><article-meta><title-group><article-title>{title or "Study " + i}</article-title></title-group>
    <contrib-group><contrib contrib-type="author"><name><surname>{author or i}</surname><given-names>L</given-names></name></contrib></contrib-group>
    <aff>{site or i} University</aff></article-meta></front>
    <body><p>{text}</p>{tab}</body><back><ref-list><ref><pub-id>{ref}</pub-id></ref></ref-list></back></article>"""
    return s.features(
        s.parse(xml.encode()),
        {"id": i, "pmid": "", "doi": "10.1111/" + i.lower(), "kind": kind},
    )


def cases():
    a, b = "North", "South"

    def twins(t, **kw):
        return [paper(a, t, **kw), paper(b, t, **kw)]

    for values in [MEANS, INTERVALS, DECIMALS]:
        yield "TH1", twins(table(values))
    yield (
        "TH1",
        [paper(a, table(DECIMALS)), paper(b, table(DECIMALS, extra="<td>NA</td>"))],
    )
    yield "TH1", twins(table(), author="Lane")
    yield (
        "TH2",
        [paper(a, table(header="Training cohort", second="External validation"))],
    )
    yield (
        "TH2",
        [paper(a, table(DECIMALS[:8], "Center A") + table(DECIMALS[:8], "Center B"))],
    )
    yield "TH2", [paper(a, table(caption="Training") + table(caption="Validation"))]
    yield (
        "TH2",
        [
            paper(
                a,
                table()
                .replace("<tbody>", "<tbody><tr><td>Year 1</td></tr>")
                .replace(
                    "</tbody>",
                    "<tr><td>Year 2</td></tr>"
                    + table().split("<tbody>")[1].split("</tbody>")[0]
                    + "</tbody>",
                ),
            )
        ],
    )
    code = "The ethics committee approved the study (approval no. ZX-2022-409)."
    yield (
        "TH3",
        [paper(a, text=code, title="Asthma"), paper(b, text=code, title="Glaucoma")],
    )
    yield (
        "TH3",
        [
            paper(a, text="IACUC approval ID AX-2020-551 for mice."),
            paper(
                b,
                text="IRB approval ID AX-2020-551 for human participants.",
                site=a,
                author=a,
            ),
        ],
    )
    yield (
        "TH3",
        [
            paper(a, text=code.replace("study", "lung cancer study")),
            paper(
                b, text=code.replace("study", "breast cancer study"), site=a, author=a
            ),
        ],
    )
    for name in [
        *s.DATASETS,
        "UK Biobank",
        "NCT01234567",
        "ISRCTN12345678",
        "IRCT20141127020108N5",
        "ALPHA trial",
        "trial (ALPHA)",
    ]:
        yield None, twins(table(), text=name)
    yield None, [paper(a, table()), paper(b, table(), ref="10.1111/north")]
    yield None, [paper(a, table()), paper(b, table(), kind="correction")]
    yield (
        None,
        [
            paper(a, table(), title="Treatment meta-analysis"),
            paper(b, table(), title="Independent meta-analysis"),
        ],
    )
    yield None, twins(table(caption="Included studies"))
    yield None, twins(table(DECIMALS, header="Concentration"))
    yield None, twins(table(DECIMALS, header="Reference range"))
    yield None, twins(table(DECIMALS, header="P-value"))
    yield None, twins(table(["0.05", "0.001", "1.00", "100.0", "2012.0"] * 4))
    yield None, twins(table(MEANS[:4]))
    yield None, twins(table(MEANS[:1] * 10))
    yield None, twins(table(DECIMALS[:9]))
    yield None, [paper(a, table(DECIMALS)), paper(b, table(DECIMALS[::-1]))]
    yield None, [paper(a, table() + table())]
    yield (
        None,
        [
            paper(
                a, table(DECIMALS[:7], header="Training", second="External Validation")
            )
        ],
    )
    yield None, twins("", text=code + " Umbrella biobank.", site=a, author=a)
    yield None, twins("", text=code + " Umbrella biobank.")
    yield None, twins("", text=code, site=a)
    yield None, twins("", text=code, author=a)
    yield "TH1", [paper(a, table(MEANS)), paper(b, table(MEANS[::-1]))]
    yield None, twins(table([f"{i} ({i + 11}.2)" for i in range(10)]))
    yield None, twins(table([f"{i + 11}.2 ({i})" for i in range(10)], header="% (n)"))
    yield None, twins("", text="Mice (Jax stock #000664) approved by our IACUC.")
    yield (
        None,
        [
            paper(a, text="Ethics approval No. KYLL-2020(KS)-0284."),
            paper(b, text="Ethics approval No. KYLL-2020(KJ)P-0099."),
        ],
    )
    yield None, [paper(a, table(caption="Groups") + table(caption="Years"))]
    yield (
        None,
        twins(
            table(caption="Baseline")
            .replace("Item", "Study")
            .replace("Variable", "Brown et al")
        ),
    )
    yield None, twins(table(DECIMALS, header="Dose"))
    yield None, twins(table(), kind="reprint")
    yield None, twins(table(), kind="erratum")
    for invalid in (
        "IORG0003571",
        "FWA123456",
        "ISSN123456",
        "NCT01234567",
        "ISBN223344",
        "2010/63/EU",
        "1964",
        "2013",
        "IRB-22",
        "ARRIVE2020",
        "10.1016/abcd",
        "grant no. XY-112233",
    ):
        yield None, twins("", text="Ethics approval no. " + invalid)


class TabHash(unittest.TestCase):
    def test_synthetic(self):
        for i, (expected, papers) in enumerate(cases()):
            with self.subTest(case=i):
                found = s.screen(papers, set())["hits"]
                self.assertEqual(
                    [h["detector"] for h in found], [expected] if expected else []
                )

    def test_author_and_coordinates(self):
        r = s.screen(
            [paper(i, table(), author="Lane") for i in ["North", "South"]], set()
        )["hits"][0]
        self.assertEqual(r["authors"], "shared_author")
        self.assertEqual(r["cells"][0][:4], [2, 2, 2, 2])

    def test_dedup(self):
        r = s.screen([paper(i, table()) for i in ["North", "South"]], {"10.1111/south"})
        self.assertEqual(r["hits"], [])
        self.assertEqual(r["stats"]["TH1_logged"], 1)

    def test_typography(self):
        self.assertEqual(s.numeric("4.3 (1.2)"), s.numeric("4.30 ± 1.20"))
        self.assertEqual(s.numeric("4.3 [−1.2, 6.5]"), (4.3, -1.2, 6.5))
        self.assertIsNone(s.numeric("3 (15.6%)"))
        self.assertIsNone(s.numeric("1.2"))
