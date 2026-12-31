"""Drive .github/actions/_shared/publish-guard-decide.sh, the combination
wing-commander-publish-guard runs (specs/145-contain-implement-retry-chain
FR-010): every guard is fail-closed, and a missing verdict is a failure.
"""
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SCRIPT = os.path.join(ROOT, ".github", "actions", "_shared", "publish-guard-decide.sh")


def decide(**env):
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out")
        summary = os.path.join(tmp, "summary")
        full = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "GITHUB_OUTPUT": out, "GITHUB_STEP_SUMMARY": summary}
        full.update(env)
        proc = subprocess.run(["bash", SCRIPT], env=full, capture_output=True, text=True)
        with open(out, encoding="utf-8") as fh:
            pairs = dict(line.split("=", 1) for line in fh.read().splitlines() if "=" in line)
        return proc.returncode, pairs


class PublishGuardDecide(unittest.TestCase):
    def test_all_clear_with_pass_verdict_proceeds(self):
        rc, out = decide(IS_OPEN="true", PAUSED="false", VERDICT_OUTCOME="pass")
        self.assertEqual(rc, 0)
        self.assertEqual(out["proceed"], "true")

    def test_closed_lifecycle_stands_down(self):
        _, out = decide(IS_OPEN="false", VERDICT_OUTCOME="pass")
        self.assertEqual(out["proceed"], "false")
        self.assertIn("closed", out["reason"])

    def test_unread_lifecycle_stands_down(self):
        _, out = decide(IS_OPEN="", VERDICT_OUTCOME="pass")
        self.assertEqual(out["proceed"], "false")
        self.assertIn("could not be read", out["reason"])

    def test_kill_switch_stands_down(self):
        _, out = decide(IS_OPEN="true", PAUSED="true", VERDICT_OUTCOME="pass")
        self.assertEqual(out["proceed"], "false")
        self.assertIn("kill switch", out["reason"])

    def test_missing_verdict_is_a_failure(self):
        _, out = decide(IS_OPEN="true", PAUSED="false", VERDICT_OUTCOME="")
        self.assertEqual(out["proceed"], "false")
        self.assertIn("missing verdict", out["reason"])

    def test_fail_and_cancelled_verdicts_stand_down(self):
        for outcome in ("fail", "cancelled"):
            _, out = decide(IS_OPEN="true", VERDICT_OUTCOME=outcome, VERDICT_REASON="why\nnext")
            self.assertEqual(out["proceed"], "false", outcome)
            self.assertNotIn("\n", out["reason"])

    def test_verdict_half_can_be_skipped(self):
        _, out = decide(IS_OPEN="true", REQUIRE_VERDICT="false", VERDICT_OUTCOME="")
        self.assertEqual(out["proceed"], "true")

    def test_require_verdict_defaults_on(self):
        _, out = decide(IS_OPEN="true")
        self.assertEqual(out["proceed"], "false")


if __name__ == "__main__":
    unittest.main()
