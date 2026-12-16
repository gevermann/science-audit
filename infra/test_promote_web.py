import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import promote_web as release


@patch.dict(os.environ, {
    "GCP_PROJECT": "example", "GCP_REGION": "us-central1", "BUILD_ID": "current",
    "TRIGGER_ID": "trigger", "BRANCH_NAME": "main", "COMMIT_SHA": "a" * 40,
})
class Promotion(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        digest = "us-central1-docker.pkg.dev/example/audit-science-web/site@sha256:" + "b" * 64
        stack.enter_context(patch.object(release.Path, "read_text", return_value=digest))
        self.build = stack.enter_context(patch.object(release, "gcloud", return_value="current"))
        self.check = stack.enter_context(patch.object(release, "check_site"))
        self.run = stack.enter_context(patch.object(release, "run", side_effect=[
            '{"status":{"traffic":[{"tag":"check-current","url":"https://preview.example","revisionName":"candidate"}]}}',
            "candidate", "",
        ]))

    def test_newer_push_before_deploy(self):
        self.build.return_value = "new"
        with self.assertRaises(SystemExit):
            release.main()
        self.run.assert_not_called()

    def test_newer_push_during_checks(self):
        self.build.side_effect = ["current", "new"]
        with self.assertRaises(SystemExit):
            release.main()
        self.assert_cleanup_only()

    def test_failed_check(self):
        self.check.side_effect = RuntimeError("broken feed")
        with self.assertRaisesRegex(RuntimeError, "broken feed"):
            release.main()
        self.assert_cleanup_only()

    def assert_cleanup_only(self):
        self.assertEqual(self.run.call_args.args, (
            "services", "update-traffic", "academicreview", "--remove-tags", "check-current"
        ))

    def test_success_targets_verified_revision(self):
        release.main()
        self.check.assert_called_once_with("https://preview.example")
        self.assertIn("--no-traffic", self.run.call_args_list[0].args)
        self.assertIn("candidate=100", self.run.call_args.args)
