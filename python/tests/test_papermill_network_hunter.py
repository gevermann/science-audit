import hashlib
import tempfile
import unittest
from pathlib import Path

import cv2 as cv
import numpy as np

from tests.test_papermill_image_index import diagrams, field
from tools.scanners import papermill_network_hunter as hunter


class NetworkHunter(unittest.TestCase):
    def test_frozen_projections_and_postings(self):
        d = np.random.default_rng(27).integers(0, 70, (500, 128), dtype=np.uint8)
        d = np.vstack([d, hunter.v1.reflected(d)])
        expected, sig = hunter.v2.binary_index(d, hunter.TABLES)
        params = hunter.train(d)
        keys, s = hunter.encode(d[500:], *params)
        np.testing.assert_array_equal(keys, expected[:, 500:])
        np.testing.assert_array_equal(s, sig[500:])
        owner = np.repeat(np.arange(2), 500)
        for key in expected[:2]:
            packed = (key.astype("u8") << 32) | np.arange(len(key), dtype="u8")
            shards = {i: np.sort(x) for i, x in enumerate(np.split(packed, 2))}
            actual = hunter.probe(shards, 1, sig, d, owner)
            reference = np.concatenate(list(hunter.v2.postings(key, sig, d, owner)))
            np.testing.assert_array_equal(np.sort(actual), np.sort(reference))

    def test_append_reload_and_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def raster(n, g):
                path = root / f"{n}.png"
                self.assertTrue(cv.imwrite(str(path), g))
                return hunter.v1.Raster(
                    f"PMC{n}", str(path), hashlib.sha256(path.read_bytes()).hexdigest()
                )

            idx = hunter.Index(root / "index")
            base = [raster(i, field(i)) for i in range(8)]
            self.assertEqual(idx.append(base, 2), 0)
            self.assertIsNone(idx.append(base))
            new = [
                raster(8, np.fliplr(field(0))),
                raster(9, field(9)),
                raster(10, np.rot90(field(9))),
            ]
            new.extend(raster(i, field(i)) for i in range(11, 20))
            for i, g in enumerate(diagrams()):
                new.extend([raster(20 + 2 * i, g), raster(21 + 2 * i, g)])
            self.assertEqual(idx.append(new + new, 2), 1)
            self.assertEqual(idx.files, base + new)
            fresh = hunter.Index(idx.path)
            self.assertEqual(idx.stats(), fresh.stats())
            q = idx.query(1)
            replay = fresh.query(1)
            self.assertEqual([r[:3] for r in q], [r[:3] for r in replay])
            for a, b in zip(q, replay, strict=True):
                np.testing.assert_array_equal(a[3:], b[3:])
            hits = hunter.verify(fresh, replay, root, 2)
            pairs = {tuple(sorted(r["paper"] for r in h["papers"])) for h in hits}
            self.assertEqual(pairs, {("PMC0", "PMC8"), ("PMC10", "PMC9")})
            self.assertTrue(all(Path(h["overlay_path"]).exists() for h in hits))
            self.assertEqual(idx.append([raster(100, np.zeros((100, 100), "u1"))]), 2)
            self.assertEqual(idx.query(2), [])
            self.assertEqual(
                [r[:3] for r in q], [r[:3] for r in hunter.Index(idx.path).query(1)]
            )

    def test_components_and_missing_metadata(self):
        a = {"authors": ["Jun Zhang"], "journal": "J", "year": "2018"}
        b = {"authors": ["Jun ZHANG", "A. Li"], "journal": "J", "year": 2019}
        c = {"authors": ["Qian Zhang"], "journal": "K", "year": 2019}
        self.assertEqual(
            hunter.v1.relationship(a, b)["classification"], "shared_author_cross_paper"
        )
        self.assertEqual(
            hunter.v1.relationship(a, c)["classification"],
            "unrelated_authors_mill_signal",
        )
        self.assertIsNone(hunter.v1.relationship(a, {})["author_overlap"])
        edges = [{"pmcid_A": x, "pmcid_B": y} for x, y in ("ab", "ba", "bc", "de")]
        clusters = hunter.components(edges, {"a": a, "b": b, "c": c})
        self.assertEqual([r["papers"] for r in clusters], [list("abc"), list("de")])
        self.assertEqual(len(clusters[0]["observations"]), 3)
        self.assertEqual(clusters[0]["author_overlap"][0], [1, 1, 0])
        self.assertEqual(clusters[0]["same_year"][1], [False, True, True])
        self.assertEqual(clusters[0]["same_journal"][1], [True, True, False])
        self.assertIsNone(clusters[1]["author_overlap"][0][1])

    def test_reported_edge_without_bylines(self):
        edge = {"pmcid_A": "A", "pmcid_B": "B", "author_overlap": 0}
        self.assertEqual(
            hunter.components([edge], {})[0]["author_overlap"], [[None, 0], [0, None]]
        )
        with self.assertRaises(ValueError):
            hunter.components([edge, {**edge, "author_overlap": 1}], {})

    def test_heavy_bucket_spans_runs(self):
        desc = np.zeros((14, 128), dtype="u1")
        sig = np.zeros(14, dtype="u8")
        owner = np.arange(14)
        rows = np.arange(14, dtype="u8")
        shards = {0: rows[:6], 1: rows[6:12], 2: rows[12:]}
        self.assertEqual(len(hunter.probe(shards, 2, sig, desc, owner)), 0)
        shards[2] = rows[12:13]
        self.assertEqual(len(hunter.probe(shards, 2, sig, desc, owner)), 12)
