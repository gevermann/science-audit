import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import cv2 as cv
import numpy as np

from tests.test_papermill_image_index import diagrams, field
from tools.scanners import papermill_image_index_v2_scanner as v2


class ImageIndexV2(unittest.TestCase):
    def test_plant_and_decoys(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            files = []

            def add(n, g):
                p = folder / f"{len(files)}.png"
                self.assertTrue(cv.imwrite(str(p), g))
                files.append(
                    v2.v1.Raster(
                        f"PMC{n}", str(p), hashlib.sha256(p.read_bytes()).hexdigest()
                    )
                )

            def composite(g):
                crop = cv.resize(np.fliplr(g[65:147, 92:202]), (187, 132))
                t = field(800)
                t[34:166, 48:235] = np.uint8(0.67 * crop + 37)
                return t

            expected = set()
            for i, transform in enumerate(
                (
                    lambda g: g,
                    np.fliplr,
                    np.rot90,
                    lambda g: np.rot90(g, 2),
                    lambda g: g[46:204, 55:250],
                    lambda g: cv.convertScaleAbs(g, alpha=1.22, beta=-24),
                    composite,
                )
            ):
                g = field(i)
                add(2 * i, g)
                add(2 * i + 1, transform(g))
                expected.add((2 * i, 2 * i + 1))
            for i in range(30, 58):
                add(i, field(i))
            add(58, field(58))
            add(58, np.fliplr(field(58)))
            for i, g in enumerate(diagrams()):
                add(70 + i * 2, g)
                add(71 + i * 2, g)
            result = v2.scan(files, folder, 2)
            actual = set()
            for h in result["hits"]:
                pair = tuple(sorted(int(r["paper"][3:]) for r in h["papers"]))
                actual.add(pair)
                self.assertGreaterEqual(h["ncc"], 0.72)
                self.assertGreaterEqual(h["delta"], 0.45)
                self.assertAlmostEqual(
                    h["delta"], h["ncc"] - max(map(abs, h["controls"].values()))
                )
                self.assertTrue(Path(h["overlay_path"]).exists())
                self.assertEqual(h["horizontal_flip"], pair in {(2, 3), (12, 13)})
            self.assertEqual(actual, expected)

    def test_geometry(self):
        p = np.float32([[x, y] for x in range(0, 151, 30) for y in range(0, 151, 30)])
        for scale in (0.4, 2.3):
            self.assertFalse(list(v2.fits(p, p * scale, False)))
        self.assertFalse(list(v2.fits(p, p * np.float32([1, 1.3]), False)))
        self.assertFalse(list(v2.fits(p, p * np.float32([-1, 1]), False)))
        self.assertTrue(list(v2.fits(p, p * np.float32([-1, 1]), True)))

    def test_reflected_keys(self):
        d = np.random.default_rng(11).integers(0, 70, (500, 128), dtype=np.uint8)
        keys, _ = v2.binary_index(np.vstack([d, v2.v1.reflected(d)]), 4)
        np.testing.assert_array_equal(keys[:, :500] >> 1, keys[:, 500:] >> 1)

    def test_archived_cases(self):
        path = v2.OUT / "cases.json"
        if not path.exists():
            self.skipTest("local PMC fixtures absent")
        cases = {
            k: [v2.v1.Raster(**r) for r in pair]
            for k, pair in json.loads(path.read_text()).items()
        }
        files = list(dict.fromkeys(r for pair in cases.values() for r in pair))
        with tempfile.TemporaryDirectory() as tmp:
            result = v2.scan(files, Path(tmp), 3)
            from data.sweeps.papermill_image_index_v2_w11.gate import recover

            matches = recover(result["hits"])
            self.assertEqual(set(matches), {"260", "261", "270", "306", "348", "349"})
            self.assertTrue(all(matches.values()), matches)
