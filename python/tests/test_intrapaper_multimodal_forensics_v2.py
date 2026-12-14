"""Seeded correspondence tests. These are image transforms, not assay models."""

import unittest

import cv2 as cv
import numpy as np

from tools.scanners.intrapaper_multimodal_forensics_v2_scanner import Figure, scan


def cells(seed):
    rng = np.random.default_rng(seed)
    im = rng.normal(14, 9, (248, 280)).astype(np.float32)
    for x, y in rng.integers((0, 0), (280, 248), size=(620, 2)):
        cv.ellipse(
            im,
            (int(x), int(y)),
            (6, 3),
            int(rng.integers(180)),
            0,
            360,
            float(rng.integers(42, 242)),
            -1,
        )
    return cv.GaussianBlur(im, (5, 5), 0.95).clip(0, 255).astype(np.uint8)


def tint(im, bgr):
    return (im[..., None] * np.array(bgr)).clip(0, 255).astype(np.uint8)


def bright(seed):
    return 241 - tint(cells(seed), (0.62, 0.91, 0.48))


def rot(im, angle, scale=1):
    h, w = im.shape[:2]
    return cv.warpAffine(
        im,
        cv.getRotationMatrix2D((w / 2, h / 2), angle, scale),
        (w, h),
        flags=cv.INTER_CUBIC,
    )


def compare(a, b):
    return scan([Figure("a", a), Figure("b", b)])


class Multimodal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv.setNumThreads(1)

    def test_recolor(self):
        a = cells(3)
        for name, b, flip in [
            ("quarter", np.rot90(a), False),
            ("mirror", a[:, ::-1], True),
            ("crop", a[22:202, 44:215], False),
            ("combined", np.rot90(a[:, ::-1])[20:218, 32:217], True),
        ]:
            with self.subTest(name=name):
                hits = compare(tint(a, (0, 1, 0)), tint(b, (0, 0, 1)))
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["flip"], flip)
                self.assertGreater(hits[0]["channels"]["G/R"]["ncc"], 0.95)
                self.assertLess(hits[0]["max_abs_control"], 0.24)

    def test_brightfield(self):
        a = bright(4)
        for name, b in [
            ("rotation", rot(a, 27)),
            ("scaled", rot(a, 14, 0.84)),
            ("mirror", a[:, ::-1]),
            ("crop", a[40:190, 33:225]),
        ]:
            with self.subTest(name=name):
                hits = compare(a, b)
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["detector"], "V1")
                self.assertGreater(hits[0]["channels"]["gray/gray"]["ncc"], 0.85)

    def test_copy_move(self):
        for angle in [0, 31, 90]:
            with self.subTest(angle=angle):
                im = bright(5)
                im[131:231, 163:263] = rot(im[8:108, 9:109], angle)
                hits = scan([Figure("panel", im)])
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["detector"], "V2")
                self.assertGreaterEqual(hits[0]["inliers"], 10)

    def test_independent(self):
        self.assertFalse(compare(bright(11), bright(12)))
        self.assertFalse(
            compare(tint(cells(23), (0, 1, 0)), tint(cells(24), (0, 0, 1)))
        )

    def test_annotations(self):
        for kind in ["axes", "grid", "letters", "scale"]:
            im = np.full((244, 280, 3), 245, np.uint8)
            for x in range(20, 242, 20):
                if kind == "letters":
                    cv.putText(
                        im,
                        "AB  C  XYZ",
                        (x // 2, x),
                        0,
                        0.54,
                        (15, 15, 15),
                        1,
                        cv.LINE_AA,
                    )
                elif kind == "grid":
                    cv.line(im, (x, 0), (x, 240), (92, 92, 92), 2)
                    cv.line(im, (0, x), (270, x), (115, 115, 115), 2)
                elif kind == "scale":
                    cv.rectangle(im, (145, 199), (256, 207), (0, 0, 0), -1)
                else:
                    cv.line(im, (x, 185), (x, 193), (25, 25, 25), 2)
            cv.line(im, (10, 188), (270, 188), (0, 0, 0), 2)
            cv.line(im, (10, 188), (10, 10), (0, 0, 0), 2)
            with self.subTest(kind=kind):
                self.assertFalse(compare(im, im))

    def test_overlay(self):
        a = tint(cells(42), (0, 1, 0))
        merge = a + tint(cells(43), (0, 0, 1))
        self.assertFalse(compare(a, merge))
        same = np.hstack([a, np.full((248, 20, 3), 255, np.uint8), merge])
        self.assertFalse(scan([Figure("field", same, "Channel A and merged image")]))

    def test_label_gate(self):
        from tools.scanners.intrapaper_multimodal_forensics_v2_scanner import (
            PanelLabel,
            conflicting_labels,
        )

        a = bright(7)
        same = np.hstack([a, np.full((248, 20, 3), 255, np.uint8), a])
        (hit,) = scan([Figure("f", same, "DAPI and merged images")])
        self.assertEqual(hit["status"], "possible_same_field_channel_strip")
        left = PanelLabel("f", (0, 0, 280, 248), "control", "DAPI")
        right = (300, 0, 280, 248)
        for label in [
            PanelLabel("f", right, "control", "GFP"),
            PanelLabel("f", right, "other", "Merge"),
            PanelLabel("f", right, ""),
            PanelLabel("f", right, "other", shared_control=True),
            PanelLabel("f", (0, 0, 10, 10), "other"),
        ]:
            self.assertFalse(conflicting_labels(hit, left, label))
        self.assertTrue(
            conflicting_labels(hit, left, PanelLabel("f", right, "treated"))
        )

    def test_assay_textures(self):
        rng = np.random.default_rng(633)
        # Different object scales and backgrounds, with independent JPEG encoding.
        transwell = 245 - tint(cells(80), (0.33, 0.97, 0.60))
        plate = np.full_like(transwell, 232)
        cv.circle(plate, (140, 124), 115, (202, 191, 206), -1)
        for x, y in rng.integers([24, 10], [256, 238], size=(760, 2)):
            if (x - 140) ** 2 + (y - 124) ** 2 < 104**2:
                cv.circle(
                    plate,
                    (int(x), int(y)),
                    int(rng.integers(1, 5)),
                    (151, int(rng.integers(30, 142)), 131),
                    -1,
                )
        plate = cv.GaussianBlur(plate, (5, 5), 0.85)
        tumor = np.full_like(plate, 209)
        mask = np.zeros(tumor.shape[:2], np.uint8)
        cv.ellipse(mask, (142, 122), (98, 68), 37, 0, 360, 1, -1)
        tissue = tint(cells(93), (0.44, 0.57, 0.53)) + np.uint8([31, 26, 83])
        tumor[mask > 0] = tissue[mask > 0]
        for name, im in [("transwell", transwell), ("colony", plate), ("tumor", tumor)]:
            with self.subTest(name=name):
                encoded = cv.imencode(
                    ".jpg", im[:, ::-1][14:-19, 22:-15], [cv.IMWRITE_JPEG_QUALITY, 94]
                )[1]
                hits = compare(im, cv.imdecode(encoded, cv.IMREAD_COLOR))
                self.assertEqual(len(hits), 1)
                self.assertTrue(hits[0]["flip"])
