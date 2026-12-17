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

    def test_completed_work_cannot_be_replaced(self):
        self.options["required_checks"]["prechecks"] = self.options["required_checks"]["joint-validation"]
        self.options["options"][0]["task"] = "prechecks"
        results = assess(self.plan, self.progress, self.options)["options"]
        self.assertEqual(results[0]["status"], "ineligible")
        self.assertTrue(results[0]["task_already_started"])
        with tempfile.TemporaryDirectory() as directory:
            options = Path(directory) / "options.json"
            options.write_text(json.dumps(self.options))
            args = self.args()
            args[-1] = str(options)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(args), 0)
            self.assertIn("The target task has already started.", out.getvalue())

    def test_faster_option_can_leave_positive_slack(self):
        self.options["options"][0]["lanes"][1]["minutes"] = 9
        report = assess(self.plan, self.progress, self.options)
        self.assertEqual(report["options"][0]["status"], "fits")
        self.assertEqual(report["options"][0]["rollback_slack_seconds"], 60)

    def test_invalid_options(self):
        for updates in [
            {"required_checks": []}, {"required_checks": {"unknown": []}},
            {"options": [{"id": "x", "task": "site-a-uplink", "lanes": []}]},
            {"options": []}, {"options": [{"id": "", "task": "joint-validation", "lanes": []}]},
        ]:
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                assess(self.plan, self.progress, {**self.options, **updates})
        for checks in ({}, [3], [""], ["same", "same"]):
            with self.subTest(checks=checks), self.assertRaises(ValueError):
                check_names(checks)

    def test_inconsistent_plan_or_progress(self):
        for changes in [
            {"rollback_deadline": "2026-12-20T04:46:00Z"}, {"timeline": self.progress["timeline"][:1]},
            {"projected_finish": "2026-12-20T04:51:00Z"}, {"rollback_slack_seconds": 0},
            {"rollback_slack_seconds": False}, {"status": "on_track"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                assess(self.plan, {**self.progress, **changes}, self.options)
        for changes in [
            {"status": "unknown"}, {"status": "completed"}, {"start": "2026-12-20T04:21:00Z"},
            {"finish": "2026-12-20T04:19:59Z"}, {"finish": "2026-12-20T04:04:59Z"},
            {"start": "2026-12-20T04:04:59Z"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                bad = copy.deepcopy(self.progress)
                bad["timeline"][1].update(changes)
                assess(self.plan, bad, self.options)
        for dependencies in ([3], ["unknown"], {}):
            with self.subTest(dependencies=dependencies), self.assertRaises(ValueError):
                bad = copy.deepcopy(self.plan)
                bad["tasks"][1]["depends_on"] = dependencies
                assess(bad, self.progress, self.options)
        bad = copy.deepcopy(self.progress)
        bad["timeline"][-1]["finish"] = "2026-12-20T04:51:00Z"
        with self.assertRaisesRegex(ValueError, "queued task"):
            assess(self.plan, bad, self.options)

    def test_invalid_input_and_cycles_write_no_report(self):
        bad = copy.deepcopy(self.plan)
        bad["tasks"][0]["depends_on"] = ["joint-validation"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            args = self.args()
            args[1] = str(path)
            for value, expected in [
                ('{"x":1,"x":2}', "duplicate JSON key"), (json.dumps(bad), "cycle"),
                (json.dumps({**self.plan, "window_end": None}), "UTC offset"),
                (json.dumps({**self.plan, "window_end": "2026-12-20T04:00:00"}), "UTC offset"),
                (json.dumps({**self.plan, "rollback_minutes": 0}), "positive whole minutes"),
            ]:
                with self.subTest(expected=expected):
                    path.write_text(value)
                    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as error:
                        self.assertEqual(main(args), 2)
                    self.assertIn(expected, error.getvalue())
                    self.assertEqual(out.getvalue(), "")
