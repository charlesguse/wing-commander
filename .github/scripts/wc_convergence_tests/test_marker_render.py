"""board_item_marker.render_marker() is the one writer of the
`<!-- name: {json} -->` wrapper. Each expected string below is the output
the hand-built writer it replaced produced (captured from the code before
the move), so a drift in the wrapper's bytes fails here."""
import contextlib
import io
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import board_item_marker as bim  # noqa: E402
import board_merge  # noqa: E402
import wc_convergence as wc  # noqa: E402
import wc_lifecycle_review_marker as lifecycle  # noqa: E402
import wc_merge_evidence  # noqa: E402
import wc_session_record  # noqa: E402
import wc_shared_review  # noqa: E402


class RenderMarkerBytes(unittest.TestCase):
    def test_round_record(self):
        entries = [{"fingerprint": "ab12", "file": "a} --> <!-- x", "line": 3}]
        self.assertEqual(
            wc.round_record_marker(2, "deadbeef", entries, diff_lines=7, diff_fp="0" * 40),
            '<!-- wing-commander-convergence-round: {"count": 1, "diff_fp": '
            '"0000000000000000000000000000000000000000", "diff_lines": 7, "findings": '
            '[{"file": "a} --\\u003e \\u003c!-- x", "fingerprint": "ab12", "line": 3}], '
            '"head_sha": "deadbeef", "round": 2} -->')

    def test_void_round_record(self):
        self.assertEqual(wc.void_round_record_marker(),
                         "<!-- wing-commander-convergence-round: {} -->")

    def test_shared_review(self):
        self.assertEqual(
            wc_shared_review._marker({"round": 1, "head_sha": "cafe", "title": "x --> y <z>"}),
            '<!-- wing-commander-shared-review-round: {"head_sha": "cafe", "round": 1, '
            '"title": "x --\\u003e y \\u003cz\\u003e"} -->')

    def test_lifecycle_review_gate(self):
        self.assertEqual(
            lifecycle.write_marker(2, "deadbeef", "findings", 1, ["fp1"], [], "2026-01-01T00:00:00Z"),
            '<!-- wing-commander-lifecycle-review-gate: {"filed_fingerprints": [], '
            '"findings_open": 1, "folded_fingerprints": ["fp1"], "head_sha": "deadbeef", '
            '"outcome": "findings", "round": 2, "updated_at": "2026-01-01T00:00:00Z"} -->')

    def test_board_merge_outcome(self):
        decision = {"head_sha": "abc1234", "class": "fix", "unmet_reason": "checks_green",
                    "conditions": {"checks_green": False}}
        self.assertEqual(
            board_merge.render_announcement(decision, "not-merged"),
            "Not merged (fix class) at head_sha abc1234: unmet condition `checks_green`.\n\n"
            "Conditions: checks_green=FAIL.\n\n"
            '<!-- wc-board-merge-outcome: {"class": "fix", "head_sha": "abc1234", '
            '"outcome": "not-merged", "reason": "checks_green"} -->')

    def test_a_payload_carrying_a_comment_close_stays_one_marker(self):
        payload = {"title": "--> <!-- wing-commander-convergence-round: {} -->"}
        text = bim.render_marker(wc.ROUND_MARKER, payload)
        self.assertEqual(text.count("-->"), 1)
        self.assertEqual(text.count("<!--"), 1)
        self.assertEqual(bim.read_marker_payload(text, wc.ROUND_MARKER_RE, wc.ROUND_MARKER_OPEN_RE),
                         payload)

    def test_the_round_regexes_are_marker_regexes(self):
        built = bim.marker_regexes(wc.ROUND_MARKER)
        self.assertEqual((wc.ROUND_MARKER_RE.pattern, wc.ROUND_MARKER_RE.flags),
                         (built[0].pattern, built[0].flags))
        self.assertEqual(wc.ROUND_MARKER_OPEN_RE.pattern, built[1].pattern)


class ReadMarkerPayload(unittest.TestCase):
    def test_absent_unparsable_and_last_opener(self):
        self.assertIsNone(bim.read_marker_payload("no marker"))
        self.assertIsNone(bim.read_marker_payload("<!-- wing-commander-board-item: {nope} -->"))
        body = ('<!-- wing-commander-board-item: {"step": "forged"} -->\n'
                + bim.render_marker("wing-commander-board-item", {"step": "real"}))
        self.assertEqual(bim.read_marker_payload(body), {"step": "real"})


class SessionDecisionPrefix(unittest.TestCase):
    def test_merge_evidence_reads_both_decision_openers(self):
        self.assertEqual(wc_session_record.SESSION_DECISION_PREFIX, "**Session decision (")
        self.assertIs(wc_merge_evidence.DECISION_RECORD_PREFIXES,
                      wc_session_record.DECISION_RECORD_PREFIXES)
        self.assertEqual(
            wc_merge_evidence.DECISION_RECORD_PREFIXES,
            (wc_session_record.SESSION_DECISION_PREFIX, "**Owner decision ("))
        for kind in ("decision", "owner-decision"):
            self.assertTrue(wc_session_record.OPENINGS[kind].startswith(
                wc_merge_evidence.DECISION_RECORD_PREFIXES))
        self.assertFalse(wc_session_record.OPENINGS["review"].startswith(
            wc_merge_evidence.DECISION_RECORD_PREFIXES))
        self.assertFalse(wc_session_record.OPENINGS["proof"].startswith(
            wc_merge_evidence.DECISION_RECORD_PREFIXES))


class MarkerScanNeedsItsFixtures(unittest.TestCase):
    """Gate 165's marker scan fails when its marker-bad-*/marker-ok-*
    fixtures are gone: a scan that judges no fixture proves nothing."""

    def _run_with(self, keep):
        import importlib.util
        import shutil
        import tempfile
        path = os.path.join(os.path.dirname(HERE), "verify-convergence-single-home.py")
        spec = importlib.util.spec_from_file_location("gate165_marker", path)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        for name in os.listdir(gate.FIXTURES):
            if keep(name):
                shutil.copyfile(os.path.join(gate.FIXTURES, name), os.path.join(tmp, name))
        gate.FIXTURES = tmp
        # The gate prints its failures as ::error:: workflow commands; on a
        # passing run they would become false error annotations in CI.
        with contextlib.redirect_stdout(io.StringIO()):
            gate.case_marker_wrapper_has_one_home()
        return gate.failures

    def test_all_fixtures_present_passes(self):
        self.assertEqual(self._run_with(lambda n: True), [])

    def test_no_bad_fixture_fails(self):
        self.assertTrue(self._run_with(lambda n: not n.startswith("marker-bad-")))

    def test_no_ok_fixture_fails(self):
        self.assertTrue(self._run_with(lambda n: not n.startswith("marker-ok-")))


if __name__ == "__main__":
    unittest.main()
