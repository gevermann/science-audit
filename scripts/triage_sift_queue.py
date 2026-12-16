"""Render priority SIFT leads for private review. --dry-run only lists ranked leads."""

import argparse
import base64
import json
import math
import os
import re
import sys
import tempfile
import textwrap
from pathlib import Path

import cv2 as cv
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from batch_scanner.fetch import XML, Package
from batch_scanner.review import captions
from scripts.audit_db import connect

VLM_PROMPT = (
    "Review the central panels and captions as evidence only. Compare condition "
    "labels. Allow disclosed same samples, grayscale and merged channels. If "
    "labels or correspondence are unclear choose uncertain. Do not infer intent."
)
DEFAULT_OPENROUTER_MODEL = "google/gemini-3.1-flash-lite"

CLASSES = [
    "suspicious_duplication",
    "benign_channel_merge",
    "benign_same_sample",
    "uncertain",
]


def asset(name):
    return re.sub(r"^\d+-", "", Path(name).name)


def corners(box):
    w, h = box[2:]
    return np.float32([[0, 0], [w, 0], [w, h], [0, h]])


def priority(hit):
    """Homography maps panel B into A, including any reflection."""
    a, b = hit["a"], hit["b"]
    mat = np.asarray(hit["matrix"], dtype=float)
    shift = float(np.max(abs(mat[:2, 2])))
    rotation = abs(math.degrees(math.atan2(mat[1, 0], mat[0, 0])))
    baseline = bool(hit.get("mirror") or shift > 10)
    if asset(a[0]) == asset(b[0]) or not (baseline or rotation > 10):
        return None
    projected = cv.perspectiveTransform(corners(b[1])[None], mat)[0]
    area = 0.0
    if cv.isContourConvex(projected):
        area = max(0.0, cv.intersectConvexConvex(corners(a[1]), projected)[0])
    support = hit["zncc"] - hit.get("null", 0)
    score = support * math.log1p(hit["inliers"]) * math.log1p(area)
    # Small translations between channel views often reflect registration.
    if (
        not hit.get("mirror")
        and rotation < 5
        and shift <= 20
        and len(set(hit.get("channels", []))) > 1
    ):
        score *= 0.25
    return {
        "priority": score,
        "overlap_px": round(area),
        "shift": shift,
        "rotation": rotation,
        "rotation_only": not baseline,
    }


def queue():
    with connect() as db:
        db.read_only = True
        rows = db.execute("""SELECT id,paper_id,evidence_json FROM scanner_hits
            WHERE scanner_name='batch_v3/sift_overlap' AND status='new'
            AND evidence_json#>>'{a,0}' <> evidence_json#>>'{b,0}' ORDER BY id""").fetchall()
    return sorted(
        (dict(row, **rank) for row in rows if (rank := priority(row["evidence_json"]))),
        key=lambda r: r["priority"],
        reverse=True,
    )


def render(images, hit, labels):
    panels = []
    canvas = Image.new("RGB", (1500, 750), "white")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=18)
    for i, (im, key) in enumerate(zip(images, ("a", "b"), strict=True)):
        name, (x, y, w, h) = hit[key]
        if (
            min(x, y) < 0
            or min(w, h) <= 0
            or x + w > im.shape[1]
            or y + h > im.shape[0]
        ):
            raise ValueError("panel outside source")
        panels.append(im[y : y + h, x : x + w])
        pad = max(48, int(max(w, h) * 0.35))
        context = im[max(0, y - pad) : y + h + pad, max(0, x - pad) : x + w + pad]
        paste(canvas, context, i)
        draw.text(
            (500 * i + 10, 12),
            f"{key.upper()}  {asset(name)[:42]}",
            fill="black",
            font=font,
        )
        caption = labels.get(asset(name)) or labels.get(
            Path(asset(name)).stem, "Caption unavailable"
        )
        draw.multiline_text(
            (15, 530 + 105 * i),
            textwrap.fill(f"{key.upper()}  {caption}", 125, max_lines=4),
            font=font,
            fill="black",
        )
    left, right = panels
    size = left.shape[:2][::-1]
    mat = np.asarray(hit["matrix"], float)
    aligned = cv.warpPerspective(right, mat, size)
    diff = cv.absdiff(left, aligned)
    valid = cv.warpPerspective(np.full(right.shape[:2], 255, "B"), mat, size)
    diff[valid != 255] = 255
    paste(canvas, diff, 2)
    draw.text(
        (1010, 12),
        "Aligned absolute difference (overlap only)",
        font=font,
        fill="black",
    )
    return canvas


def paste(canvas, bgr, index):
    tile = Image.fromarray(cv.cvtColor(bgr, cv.COLOR_BGR2RGB))
    tile.thumbnail((480, 460))
    canvas.paste(
        tile, (index * 500 + (500 - tile.width) // 2, 50 + (460 - tile.height) // 2)
    )


def evidence(row):
    hit = row["evidence_json"]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        Package(folder).fetch({"pmcid": row["paper_id"]}, fetch_publisher_books=False)
        files = list(folder.iterdir())
        labels = captions(p.read_bytes() for p in files if p.suffix.lower() in XML)
        images = []
        for key in ("a", "b"):
            name = hit[key][0]
            matches = [p for p in files if p.name == name] or [
                p for p in files if asset(p.name) == asset(name)
            ]
            if len(matches) != 1:
                raise ValueError(f"Missing or ambiguous asset {name}")
            image = cv.imread(str(matches[0]))
            if image is None:
                raise ValueError("Unreadable asset")
            images.append(image)
        return render(images, hit, labels)


def classify(path, key, *, provider="gemini", model=DEFAULT_OPENROUTER_MODEL):
    b64 = base64.b64encode(path.read_bytes()).decode()
    if provider == "openrouter":
        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "HTTP-Referer": "https://audit.science",
                "X-Title": "Audit Science SIFT Triage",
            },
            timeout=60,
            json={
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": VLM_PROMPT},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{b64}"},
                            },
                        ],
                    }
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "sift_triage",
                        "strict": True,
                        "schema": {
                            "type": "object",
                            "properties": {
                                "classification": {"type": "string", "enum": CLASSES}
                            },
                            "required": ["classification"],
                            "additionalProperties": False,
                        },
                    },
                },
            },
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        result = json.loads(content)
    else:
        response = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-lite:generateContent",
            headers={"x-goog-api-key": key},
            timeout=60,
            json={
                "contents": [
                    {
                        "parts": [
                            {"text": VLM_PROMPT},
                            {"inlineData": {"mimeType": "image/png", "data": b64}},
                        ]
                    }
                ],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "responseJsonSchema": {
                        "type": "object",
                        "properties": {
                            "classification": {"type": "string", "enum": CLASSES}
                        },
                        "required": ["classification"],
                        "additionalProperties": False,
                    },
                },
            },
        )
        response.raise_for_status()
        result = json.loads(
            response.json()["candidates"][0]["content"]["parts"][0]["text"]
        )
    if set(result) != {"classification"} or result["classification"] not in CLASSES:
        raise ValueError("Invalid triage response")
    return result["classification"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data_tmp/sift_triage"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--vlm-triage", action="store_true")
    parser.add_argument("--vlm-model", default=DEFAULT_OPENROUTER_MODEL)
    args = parser.parse_args()
    provider, key = None, None
    if args.vlm_triage:
        if or_key := os.getenv("OPENROUTER_API_KEY"):
            provider, key = "openrouter", or_key
        elif gem_key := os.getenv("GEMINI_API_KEY"):
            provider, key = "gemini", gem_key
    rows = queue()
    print(
        f"{len(rows)} priority including {sum(r['rotation_only'] for r in rows)} rotation-only",
        file=sys.stderr,
    )
    failed = False
    for row in rows[: args.limit]:
        if not args.dry_run:
            try:
                args.output.mkdir(parents=True, exist_ok=True)
                path = args.output / f"{row['id']}.png"
                evidence(row).save(path)
                row["png"] = str(path)
                if key:
                    row["classification"] = classify(
                        path, key, provider=provider, model=args.vlm_model
                    )
            except Exception as exc:  # noqa: BLE001 - isolate optional model or individual paper failures
                failed = True
                row["error"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(row), flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
