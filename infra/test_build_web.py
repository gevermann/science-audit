"""Exercise input invalidation without a Docker daemon."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class WebCache(unittest.TestCase):
    def test_changes_invalidate_only_their_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("Dockerfile", ".dockerignore", "Cargo.toml", "Cargo.lock",
                         "crates/api/src/overview.sql", "crates/core/src/lib.rs",
                         "crates/scanners/Cargo.toml", "web/package.json",
                         "web/pnpm-lock.yaml", "web/src/Home.tsx"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            docker = root / "docker"
            docker.write_text('#!/bin/bash\nif [[ $1 == pull ]]; then echo "$2"; fi\n')
            docker.chmod(0o755)

            def keys():
                result = subprocess.check_output(
                    ["bash", Path(__file__).with_name("build_web.sh").resolve(), "test", "a" * 40],
                    cwd=root, env=dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}"), text=True,
                )
                return [s for s in result.splitlines() if s.startswith("test/")]

            api, web = keys()
            (root / "web/src/Home.tsx").write_text("new page")
            self.assertEqual(keys(), [api, web])
            (root / "crates/api/src/overview.sql").write_text("new query")
            changed_api, same_web = keys()
            self.assertNotEqual(changed_api, api)
            self.assertEqual(same_web, web)
            (root / "web/pnpm-lock.yaml").write_text("new dependency")
            same_api, changed_web = keys()
            self.assertEqual(same_api, changed_api)
            self.assertNotEqual(changed_web, web)
