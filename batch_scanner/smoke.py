"""Offline image check. Exercise the packaged Rust binary without touching the queue."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .worker import scan, scanner_name


def main():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        ref = root / "ref.fa"
        ref.write_text(">test\nACGT\n")
        os.environ["GENCODE"] = str(ref)
        rows = ["−0.5 (−12.0 to 10.2)", "1,196 (76.0)", "0.72 [1.20, 1.80]"]
        (root / "check.xml").write_text(
            "<article><table><tr><th>OR (95% CI)</th></tr>"
            + "".join(f"<tr><td>{value}</td></tr>" for value in rows)
            + "</table><table><tr><th>N</th><th>Cases</th><th>Sensitivity (95% CI)</th>"
            "<th>Specificity</th><th>Accuracy</th></tr>"
            "<tr><td>1000</td><td>100</td><td>80 (77.52-82.48)</td><td>90</td><td>99</td></tr>"
            "<tr><td>1000</td><td>200</td><td>90 (88.14-91.86)</td><td>80</td><td>85</td></tr>"
            "</table><table><tr><th>Dice</th><th>IoU</th><th>Precision</th><th>Recall</th><th>F1</th></tr>"
            "<tr><td>0.71</td><td>0.90</td><td>0.80</td><td>0.60</td><td>0.95</td></tr></table>"
            "<p>t(42) = 0.12, p = 0.001</p>"
            "<p>Region A F(3, 35) = 6.28, p = 0.08; Region B F(3, 35) = 6.28, p = 0.34.</p></article>"
        )
        hits = {hit["rule"]: hit for hit in scan(root)}
        if (
            hits.pop("diagnostic_ci_full_n")["match_count"] != 2
            or hits.pop("accuracy_outside_sens_spec")["margin_pp"] != 9
        ):
            raise RuntimeError("unexpected diagnostic findings")
        for rule in ("statcheck_p", "iou_exceeds_dice", "f1_exceeds_harmonic_bound"):
            if scanner_name(hits.pop(rule)) != "batch_v4/" + rule:
                raise RuntimeError("unexpected v4 lead")
        if scanner_name(hits.pop("repeated_stat_collision")) != "batch_v5/repeated_stat_collision":
            raise RuntimeError("unexpected v5 lead")
        (hit,) = hits.values()
        if (
            hit["rule"] != "effect_outside_ci"
            or hit["evidence"]["row"] != 4
            or "match_count" in hit
        ):
            raise RuntimeError("unexpected CI findings")
        print("Batch v3, v4, and v5 offline scan passed")


if __name__ == "__main__":
    main()
