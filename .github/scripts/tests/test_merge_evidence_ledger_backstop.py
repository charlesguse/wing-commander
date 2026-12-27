"""The audit replay reads the backstop result the ledger recorded at merge
time (owner decision on #1528): a recorded breach is unmet, a recorded hold
is met, and a merge with no ledger record stays unchecked, as before."""
import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import wc_merge_evidence as wme  # noqa: E402

FIXTURES = os.path.join(HERE, "..", "fixtures", "merge-evidence")
A, B = "a" * 40, "b" * 40
MERGED_AT = "2026-11-10T12:00:00Z"
NOW = "2026-11-20T05:41:00Z"


def base():
    with open(os.path.join(FIXTURES, "_base.json"), encoding="utf-8") as fh:
        doc = json.load(fh)
    snap = copy.deepcopy(doc["bases"]["board-fix"])
    # The converged review at the head, as verify-merge-evidence.py's
    # `verdict_head` patch posts it, so every other condition is met.
    snap["issue_comments"] = [{"id": 1, "created_at": "2026-11-10T09:00:00Z",
                               "user": {"login": doc["bot_login"], "type": "Bot"},
                               "body": ("Review round 1 converged -- zero open in-scope findings on PR #10 "
                                        "(head {0}). Proceeding to readiness.\n\n"
                                        "<!-- wing-commander-board-item: {{\"step\": \"readiness\"}} -->").format(A)}]
    return snap, doc["bot_login"]


def ledger_with(*records):
    ledger = wme.empty_ledger()
    for record in records:
        wme.replace_record(ledger, record)
    return ledger


def record(backstop, computed_at="2026-11-10T11:07:00Z", head=A):
    out = {"pr": 10, "head": head, "computed_at": computed_at, "first_unmet": None, "complete": True}
    if backstop is not None:
        out["backstop"] = backstop
    return out


def replay(ledger):
    snap, bot = base()
    cut = wme.with_ledger_backstop(wme.cut_snapshot(snap, MERGED_AT), ledger, MERGED_AT)
    verdict = wme.evaluate(cut, bot, NOW)
    return {c["name"]: c for c in verdict["conditions"]}


class LedgerBackstopReplay(unittest.TestCase):
    def test_recorded_breach_is_unmet(self):
        got = replay(ledger_with(record({"holds": False, "head": A})))
        self.assertEqual(got["size_path_backstop"]["result"], "unmet")
        self.assertIn("does not hold", got["size_path_backstop"]["reason"])

    def test_recorded_at_another_head_is_unmet(self):
        got = replay(ledger_with(record({"holds": True, "head": B})))
        self.assertEqual(got["size_path_backstop"]["result"], "unmet")

    def test_recorded_hold_is_met(self):
        got = replay(ledger_with(record({"holds": True, "head": A})))
        self.assertEqual(got["size_path_backstop"]["result"], "met")

    def test_no_ledger_record_stays_unchecked(self):
        self.assertNotIn("size_path_backstop", replay(wme.empty_ledger()))

    def test_record_without_backstop_stays_unchecked(self):
        self.assertNotIn("size_path_backstop", replay(ledger_with(record(None))))

    def test_record_after_the_merge_is_not_read(self):
        late = record({"holds": False, "head": A}, computed_at="2026-11-10T12:07:00Z")
        self.assertNotIn("size_path_backstop", replay(ledger_with(late)))

    def test_snapshot_measurement_never_reaches_the_replay(self):
        # Only the ledger supplies the replay's backstop: a merged snapshot's
        # own fields are dropped by the as-of-merge cut.
        snap, _bot = base()
        snap.update(backstop_holds=False, backstop_head=B)
        cut = wme.cut_snapshot(snap, MERGED_AT)
        self.assertNotIn("backstop_holds", cut)
        self.assertNotIn("backstop_head", cut)


class RecordedBackstop(unittest.TestCase):
    BOT = {"login": "wc[bot]", "type": "Bot"}

    def comment(self, decision, at, user=None):
        body = "Readiness: all conditions hold on head_sha x.\n\ndecision: {0}\n\nNext.".format(json.dumps(decision))
        return {"user": user or self.BOT, "created_at": at, "body": body}

    def test_newest_app_decision_wins(self):
        comments = [self.comment({"head_sha": B, "backstop_holds": True}, "2026-11-10T10:00:00Z"),
                    self.comment({"head_sha": A, "backstop_holds": False}, "2026-11-10T11:00:00Z"),
                    self.comment({"head_sha": B, "backstop_holds": True}, "2026-11-10T11:30:00Z",
                                 user={"login": "wc[bot]", "type": "User"}),
                    {"user": self.BOT, "created_at": "2026-11-10T11:40:00Z", "body": "decision: {not json"}]
        self.assertEqual(wme.recorded_backstop(comments, "wc[bot]"), {"holds": False, "head": A})

    def test_none_without_a_readiness_decision(self):
        self.assertIsNone(wme.recorded_backstop([{"user": self.BOT, "created_at": "t", "body": "hello"}], "wc[bot]"))
        self.assertIsNone(wme.recorded_backstop(None, "wc[bot]"))

    def test_ledger_writer_records_it_on_board_fix_records(self):
        comments = [self.comment({"head_sha": A, "backstop_holds": True}, "2026-11-10T10:00:00Z")]
        snap = {"number": 10, "headRefOid": A, "comments": comments, "read_at": "2026-11-10T11:07:00Z"}
        made = {"pr": 10, "head": A, "kind": "board-fix", "computed_at": "2026-11-10T11:07:00Z"}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(wme, "check_rate_limit"), \
                mock.patch.object(wme, "download_ledger", return_value=None), \
                mock.patch.object(wme, "collect", return_value=[snap]), \
                mock.patch.object(wme, "evaluate", return_value=dict(made)), \
                mock.patch.object(wme, "validate_record", side_effect=lambda r: r):
            ledger = wme.run_verdicts("o/r", "wc[bot]", "main", os.path.join(tmp, "ledger.json"), "spec/",
                                      "spec-draft/")
        self.assertEqual(ledger["records"][wme.ledger_key(10, A)]["backstop"], {"holds": True, "head": A})
        self.assertEqual(wme.ledger_backstop(ledger, 10, A, MERGED_AT), {"holds": True, "head": A})


if __name__ == "__main__":
    unittest.main()
