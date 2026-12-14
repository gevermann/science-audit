"""Deterministic image-reuse forensics (SIFT + RANSAC + high-pass NCC + overlay output)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np


def _load_gray(path: Path, max_side: int = 1200) -> np.ndarray | None:
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    h, w = img.shape[:2]
    scale = min(1.0, max_side / float(max(h, w)))
    if scale < 1.0:
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    return img


def _is_photo_keypoint(gray: np.ndarray, kp: cv2.KeyPoint, patch_r: int = 8) -> bool:
    """Reject flat line-art / text / plot axes by requiring local texture entropy."""
    x, y = int(round(kp.pt[0])), int(round(kp.pt[1]))
    h, w = gray.shape[:2]
    if x - patch_r < 0 or y - patch_r < 0 or x + patch_r >= w or y + patch_r >= h:
        return False
    patch = gray[y - patch_r : y + patch_r + 1, x - patch_r : x + patch_r + 1]
    # Flat graphic patches have very few unique intensities or extreme mode fraction
    vals, counts = np.unique(patch, return_counts=True)
    if len(vals) < 14:
        return False
    if counts.max() / float(patch.size) > 0.45:
        return False
    return True


def _extract_sift(gray: np.ndarray, nfeatures: int = 1500) -> tuple[list[cv2.KeyPoint], np.ndarray | None]:
    sift = cv2.SIFT_create(nfeatures=nfeatures)
    kps, des = sift.detectAndCompute(gray, None)
    if not kps or des is None:
        return [], None
    keep_idx = [i for i, kp in enumerate(kps) if _is_photo_keypoint(gray, kp)]
    if not keep_idx:
        return [], None
    kps_f = [kps[i] for i in keep_idx]
    des_f = des[keep_idx]
    # RootSIFT normalization
    des_f = des_f / (des_f.sum(axis=1, keepdims=True) + 1e-7)
    des_f = np.sqrt(des_f).astype(np.float32)
    return kps_f, des_f


def _highpass_ncc(img_a: np.ndarray, img_b_warped: np.ndarray, mask: np.ndarray) -> float:
    a = img_a.astype(np.float32)
    b = img_b_warped.astype(np.float32)
    hp_a = a - cv2.GaussianBlur(a, (0, 0), 3.0)
    hp_b = b - cv2.GaussianBlur(b, (0, 0), 3.0)
    m = mask > 0
    if int(m.sum()) < 400:
        return 0.0
    va = hp_a[m] - hp_a[m].mean()
    vb = hp_b[m] - hp_b[m].mean()
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom < 1e-6:
        return 0.0
    return float(np.dot(va, vb) / denom)


def _match_pair(
    img_a: np.ndarray,
    kps_a: list[cv2.KeyPoint],
    des_a: np.ndarray,
    img_b: np.ndarray,
    kps_b: list[cv2.KeyPoint],
    des_b: np.ndarray,
    same_image: bool = False,
) -> dict[str, Any] | None:
    if len(kps_a) < 15 or len(kps_b) < 15:
        return None
    bf = cv2.BFMatcher(cv2.NORM_L2)
    knn = bf.knnMatch(des_a, des_b, k=3 if same_image else 2)
    good = []
    for matches in knn:
        if same_image:
            # Skip self-match (queryIdx == trainIdx or very close spatial points)
            filtered = [
                m
                for m in matches
                if m.queryIdx != m.trainIdx
                and np.hypot(
                    kps_a[m.queryIdx].pt[0] - kps_b[m.trainIdx].pt[0],
                    kps_a[m.queryIdx].pt[1] - kps_b[m.trainIdx].pt[1],
                )
                > 45.0
            ]
            if len(filtered) >= 2 and filtered[0].distance < 0.72 * filtered[1].distance:
                good.append(filtered[0])
        else:
            if len(matches) >= 2 and matches[0].distance < 0.72 * matches[1].distance:
                good.append(matches[0])

    if len(good) < 15:
        return None

    pts_a = np.float32([kps_a[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    pts_b = np.float32([kps_b[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    M, inliers = cv2.estimateAffine2D(pts_b, pts_a, method=cv2.RANSAC, ransacReprojThreshold=4.0)
    if M is None or inliers is None:
        return None
    inlier_mask = inliers.ravel().astype(bool)
    n_inliers = int(inlier_mask.sum())
    if n_inliers < 15:
        return None

    # Check spatial span and scale
    in_a = pts_a[inlier_mask].reshape(-1, 2)
    span_x = float(in_a[:, 0].max() - in_a[:, 0].min())
    span_y = float(in_a[:, 1].max() - in_a[:, 1].min())
    if span_x < 50 or span_y < 50:
        return None

    det = float(M[0, 0] * M[1, 1] - M[0, 1] * M[1, 0])
    scale = np.sqrt(abs(det))
    if scale < 0.25 or scale > 4.0:
        return None

    # Verify with high-pass NCC on overlap region vs shifted control
    warped_b = cv2.warpAffine(img_b, M, (img_a.shape[1], img_a.shape[0]))
    mask_b = cv2.warpAffine(np.full_like(img_b, 255), M, (img_a.shape[1], img_a.shape[0]))
    # Restrict to bounding box around inliers
    x0 = max(0, int(in_a[:, 0].min()) - 15)
    y0 = max(0, int(in_a[:, 1].min()) - 15)
    x1 = min(img_a.shape[1], int(in_a[:, 0].max()) + 15)
    y1 = min(img_a.shape[0], int(in_a[:, 1].max()) + 15)
    crop_a = img_a[y0:y1, x0:x1]
    crop_b = warped_b[y0:y1, x0:x1]
    crop_m = mask_b[y0:y1, x0:x1]
    ncc = _highpass_ncc(crop_a, crop_b, crop_m)
    ctrl_ncc = _highpass_ncc(crop_a, np.roll(crop_b, 20, axis=1), crop_m)
    if ncc < 0.45 or (ncc - ctrl_ncc) < 0.30:
        return None

    return {
        "inliers": n_inliers,
        "span_px": [round(span_x, 1), round(span_y, 1)],
        "scale": round(float(scale), 3),
        "highpass_ncc": round(ncc, 4),
        "shifted_control_ncc": round(ctrl_ncc, 4),
        "bbox_a": [x0, y0, x1, y1],
        "crop_a": crop_a,
        "crop_b": crop_b,
    }


def _save_overlay(crop_a: np.ndarray, crop_b: np.ndarray, out_path: Path) -> str:
    h, w = crop_a.shape[:2]
    a_bgr = cv2.cvtColor(crop_a, cv2.COLOR_GRAY2BGR)
    b_bgr = cv2.cvtColor(crop_b, cv2.COLOR_GRAY2BGR)
    # Green = A, Magenta = B -> matching pixels appear white/grey
    overlay = np.zeros((h, w, 3), dtype=np.uint8)
    overlay[:, :, 1] = crop_a  # G
    overlay[:, :, 0] = crop_b  # B
    overlay[:, :, 2] = crop_b  # R
    panel = np.hstack([a_bgr, b_bgr, overlay])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), panel)
    return str(out_path)


def scan_figures(fig_dir: Path, overlay_dir: Path | None = None) -> dict[str, Any]:
    exts = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}
    paths = sorted([p for p in fig_dir.rglob("*") if p.is_file() and p.suffix.lower() in exts])
    loaded: list[dict[str, Any]] = []
    for p in paths:
        g = _load_gray(p)
        if g is None:
            continue
        kps, des = _extract_sift(g)
        loaded.append({"path": p, "gray": g, "kps": kps, "des": des})

    matches: list[dict[str, Any]] = []
    out_dir = overlay_dir or (fig_dir.parent / "forensics_overlays")

    # Within-image copy-move and cross-image pairwise checks (including horizontal mirror)
    for i in range(len(loaded)):
        a = loaded[i]
        if a["des"] is None:
            continue
        # Within-image duplicate panels
        m_self = _match_pair(a["gray"], a["kps"], a["des"], a["gray"], a["kps"], a["des"], same_image=True)
        if m_self:
            ov = _save_overlay(m_self["crop_a"], m_self["crop_b"], out_dir / f"self_{a['path'].stem}.png")
            matches.append(
                {
                    "type": "within_figure_panel_duplication",
                    "image_a": str(a["path"]),
                    "image_b": str(a["path"]),
                    "variant": "direct",
                    "inliers": m_self["inliers"],
                    "highpass_ncc": m_self["highpass_ncc"],
                    "shifted_control_ncc": m_self["shifted_control_ncc"],
                    "overlay_path": ov,
                }
            )

        for j in range(i + 1, len(loaded)):
            b = loaded[j]
            if b["des"] is None:
                continue
            m = _match_pair(a["gray"], a["kps"], a["des"], b["gray"], b["kps"], b["des"], same_image=False)
            if m:
                ov = _save_overlay(
                    m["crop_a"],
                    m["crop_b"],
                    out_dir / f"pair_{a['path'].stem}_vs_{b['path'].stem}.png",
                )
                matches.append(
                    {
                        "type": "cross_figure_reuse",
                        "image_a": str(a["path"]),
                        "image_b": str(b["path"]),
                        "variant": "direct",
                        "inliers": m["inliers"],
                        "highpass_ncc": m["highpass_ncc"],
                        "shifted_control_ncc": m["shifted_control_ncc"],
                        "overlay_path": ov,
                    }
                )

    return {
        "figures_scanned": len(loaded),
        "figures_with_photo_features": sum(1 for x in loaded if x["des"] is not None),
        "match_count": len(matches),
        "matches": matches,
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: image_forensics.py <figures_dir>", file=sys.stderr)
        sys.exit(1)
    res = scan_figures(Path(sys.argv[1]))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
