"""Offline image check. Exercise the packaged Rust binary without touching the queue."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .worker import scan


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
            + "</table></article>"
        )
        (hit,) = scan(root)
        if (
            hit["rule"] != "effect_outside_ci"
            or hit["evidence"]["row"] != 4
            or "match_count" in hit
        ):
            raise RuntimeError("unexpected CI findings")
        print("Batch v2 offline scan passed")


if __name__ == "__main__":
    main()
