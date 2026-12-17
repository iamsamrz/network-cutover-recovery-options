import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from recovery_options import assess, check_names, main, read_json

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class RecoveryOptionsTests(unittest.TestCase):
    def setUp(self):
        self.plan = read_json(EXAMPLES / "plan.json")
        self.progress = read_json(EXAMPLES / "progress-report.json")
        self.options = read_json(EXAMPLES / "options.json")

    def args(self):
        return ["--plan", str(EXAMPLES / "plan.json"), "--progress", str(EXAMPLES / "progress-report.json"),
                "--options", str(EXAMPLES / "options.json")]

    def test_two_site_comparison_in_both_formats(self):
        result = subprocess.run([sys.executable, str(ROOT / "recovery_options.py"), *self.args()],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        for fmt in ("json", "markdown"):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main([*self.args(), "--format", fmt]), 0)
            if fmt == "markdown":
                self.assertEqual(result.stdout, out.getvalue())
                self.assertIn("Latest rollback start: **2026-12-20T04:45:00+00:00**", result.stdout)
                self.assertIn("Current rollback slack in seconds: -300", result.stdout)
                self.assertIn("parallel-validation · EXACT FIT", result.stdout)
                self.assertIn("Missing required check: site-b-routing-neighbor", result.stdout)
            else:
                report = json.loads(out.getvalue())
                self.assertEqual(report["latest_rollback_start"], "2026-12-20T04:45:00+00:00")
                self.assertEqual(report["seconds_until_latest_rollback_start"], 1500)
                self.assertEqual(report["current"]["rollback_slack_seconds"], -300)
                parallel, skip = report["options"]
                self.assertEqual((parallel["status"], parallel["rollback_slack_seconds"]), ("exact_fit", 0))
                self.assertEqual(parallel["projected_finish"], "2026-12-20T04:45:00+00:00")
                self.assertEqual({row["start"] for row in parallel["parallel_lanes"]}, {"2026-12-20T04:35:00+00:00"})
                self.assertEqual(parallel["changed_finishes"][0]["task"], "joint-validation")
                self.assertEqual((skip["status"], skip["missing_checks"]),
                                 ("ineligible", ["site-b-routing-neighbor"]))
