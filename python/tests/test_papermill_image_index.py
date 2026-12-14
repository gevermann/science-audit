import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners import papermill_image_index_scanner as idx


def field(seed):
    rng = np.random.default_rng(seed)
    g = np.float32(rng.normal(150, 22, (236, 290)))
    for _ in range(325):
        xy = tuple(rng.integers((0, 0), g.shape[::-1]))
        cv.ellipse(
            g,
            xy,
            tuple(rng.integers(2, 10, 2)),
            int(rng.integers(180)),
            0,
            360,
            int(rng.integers(42, 220)),
            -1,
        )
    return cv.GaussianBlur(g, (5, 5), 0.95).clip(0, 255).astype("uint8")


def diagrams():
    g = np.full((300, 300), 255, "uint8")
    yield g.copy()
    for i in range(5):
        cv.rectangle(
            g, (25 + i * 52, 260), (60 + i * 52, 200 - 40 * i), 70 + i * 30, -1
        )
    cv.line(g, (12, 260), (295, 260), 0, 2)
    cv.line(g, (12, 260), (12, 10), 0, 2)
    yield g
    g = np.full_like(g, 245)
    for i in range(6):
        cv.rectangle(g, (20, 12 + i * 47), (265, 39 + i * 47), 80, 2)
        cv.putText(
            g,
            "sample 1: n = 12",
            (40, 32 + i * 47),
            cv.FONT_HERSHEY_SIMPLEX,
            0.6,
            0,
            1,
            cv.LINE_AA,
        )
        cv.arrowedLine(g, (150, 39 + i * 47), (150, 59 + i * 47), 50, 2)
    yield g


class Index(unittest.TestCase):
    def test_cross_paper(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            files = []

            def add(n, im):
                path = dest / f"{len(files)}.png"
                self.assertTrue(cv.imwrite(str(path), im))
                files.append(
                    idx.Raster(
                        f"PMC{n}",
                        str(path),
                        hashlib.sha256(path.read_bytes()).hexdigest(),
                    )
                )

            transforms = [
                lambda x: x,
                np.fliplr,
                np.rot90,
                lambda x: np.rot90(x, 2),
                lambda x: x[46:204, 55:250],
                lambda x: cv.convertScaleAbs(x, alpha=1.22, beta=-24),
            ]
            expected = set()
            for n, transform in enumerate(transforms):
                im = field(n)
                add(2 * n, im)
                add(2 * n + 1, transform(im))
                expected.add((2 * n, 2 * n + 1))
            for i in range(30, 58):
                add(i, field(i))
            add(58, field(58))
            add(58, np.fliplr(field(58)))
            add(59, field(59))
            add(60, field(59))
            for i, im in enumerate(diagrams()):
                add(70 + i * 2, im)
                add(71 + i * 2, im)
            result = idx.scan(files, {("PMC59", "PMC60")}, dest, 2)
            actual = set()
            for h in result["hits"]:
                pair = tuple(int(x["paper"][3:]) for x in h["papers"])
                actual.add(pair)
                self.assertGreaterEqual(h["ncc"], 0.72)
                self.assertGreaterEqual(h["delta"], 0.45)
                self.assertAlmostEqual(
                    h["delta"], h["ncc"] - max(map(abs, h["controls"].values()))
                )
                self.assertTrue(Path(h["overlay_path"]).is_file())
                if pair == (8, 9):
                    self.assertIn("rootsift", h["retrieval"])
                if pair == (2, 3):
                    self.assertTrue(h["horizontal_flip"])
            self.assertEqual(expected, actual)

    def test_diagrams(self):
        for g in diagrams():
            self.assertFalse(list(idx.regions(g)))

    def test_d4_and_crops(self):
        g = field(77)
        bits = idx.hashes(g)
        self.assertEqual(bits.shape, (5, 8, 2))
        self.assertEqual(len(set(map(tuple, bits[0]))), 8)
        for t in (g, np.fliplr(g)):
            for i in range(4):
                self.assertIn(
                    (0, 1),
                    set(idx.hash_pairs(np.stack([bits, idx.hashes(np.rot90(t, i))]))),
                )
        self.assertIn(
            (0, 1), set(idx.hash_pairs(np.stack([bits, idx.hashes(g[:158, :194])])))
        )

    def test_exclusions(self):
        with sqlite3.connect(":memory:") as db:
            for table, k in [("findings", 2), ("scanner_hits", 3)]:
                db.execute(
                    f"create table {table}(paper_id,title,summary,evidence_json)"
                )
                db.execute(
                    f"insert into {table} values (?,?,?,?)",
                    ("PMC1", "", "", f'{{"path":"PMC{k}.1/fig.jpg"}}'),
                )
            self.assertEqual(idx.known_pairs(db), {("PMC1", "PMC2"), ("PMC1", "PMC3")})

    def test_separate_adjacent_fields(self):
        pair = np.hstack((field(301), np.full((236, 2), 255, "uint8"), field(302)))
        self.assertEqual(len(list(idx.regions(pair))), 2)

    def test_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (
                path / "PMC10.xml"
            ).write_text("""<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>
            <article-id pub-id-type="pmc">10</article-id>
            <title-group><article-title>Example</article-title></title-group>
            <contrib-group><contrib contrib-type="author"><name><surname>Doe</surname><given-names>Jo</given-names></name></contrib></contrib-group>
            <aff><institution>ABC Institute</institution></aff>
            </article-meta></front><body><fig><label>Figure 2</label><caption><p>Control <b>field</b></p></caption><graphic xlink:href="fig2"/></fig></body></article>""")
            item = idx.metadata(idx.Raster("PMC10", str(path / "fig2.jpg"), ""))
            self.assertEqual(
                item["figures"], [{"label": "Figure 2", "caption": "Control field"}]
            )
            self.assertEqual(item["authors"], ["Jo Doe"])
            shared = idx.relationship(item, dict(item, authors=["JO DOE"]))
            self.assertEqual(shared["author_overlap"], 1)
            self.assertEqual(shared["classification"], "shared_author_cross_paper")
            distinct = idx.relationship(item, dict(item, authors=["Jane Smith"]))
            self.assertEqual(distinct["author_overlap"], 0)
            self.assertEqual(
                distinct["classification"], "unrelated_authors_mill_signal"
            )
            self.assertEqual(distinct["shared_institutions"], ["abcinstitute"])
            self.assertIsNone(idx.relationship(item, {})["author_overlap"])

    def test_control_rejects_periodic_texture(self):
        tile = field(22)[:13, :13]
        g = np.tile(tile, (12, 12))
        mask = np.ones_like(g)
        f = idx.photo.Figure("repeat", g, mask, {})
        source = np.float32([[1, 1], [154, 1], [154, 154], [1, 154]])
        self.assertIsNone(
            idx.photo.confirm(f, f, np.eye(2, 3), (0, 0, 156, 156), source)
        )

    def test_scale_guard(self):
        points = np.float32(
            [[i, j] for i in range(0, 151, 50) for j in range(0, 151, 50)]
        )
        for scale in (0.4, 2.1):
            self.assertFalse(list(idx.photo.fits(points, points * scale, False, False)))

    def test_caption_veto(self):
        for c in (
            "CONSORT diagram. Eligibility",
            "A proposed model of proliferation",
            "Schematic of the mechanism",
        ):
            self.assertEqual(idx.non_assay([{"figures": [{"caption": c}]}]), "diagram")
        self.assertIsNone(
            idx.non_assay(
                [{"figures": [{"caption": "A Transwell assay. B Schematic diagram."}]}]
            )
        )
