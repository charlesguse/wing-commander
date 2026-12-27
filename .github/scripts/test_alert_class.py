#!/usr/bin/env python3
"""Tests for alert_class.py (spec 150, T022/T027): class keys, ordering,
cap, settle transitions, fingerprint change."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_class as ac  # noqa: E402


def _alert(rule, file_, job, step, when, msg="m"):
    return {"rule_id": rule, "location": {"file": file_, "job": job,
                                          "step": step},
            "created_at": when, "message": msg}


class Group(unittest.TestCase):
    def test_groups_by_rule_and_location(self):
        cs = ac.group([_alert("r", "f", "j", "s", "2026-01-02"),
                       _alert("r", "f", "j", "s", "2026-01-05"),
                       _alert("r", "f", "j", None, "2026-01-03")])
        self.assertEqual(sorted(c["count"] for c in cs), [1, 2])
        big = [c for c in cs if c["count"] == 2][0]
        self.assertEqual(big["oldest_created_at"], "2026-01-02")

    def test_step_without_job_is_dropped(self):
        loc = ac.class_location({"file": "f", "job": None, "step": "s"})
        self.assertIsNone(loc["step"])

    def test_no_alert_number_in_any_value(self):
        c = ac.group([_alert("r", "f", "j", "s", "2026-01-02")])[0]
        self.assertEqual(set(c), {"class_key", "rule_id", "location", "count",
                                  "message", "oldest_created_at",
                                  "fingerprint"})

    def test_fingerprint_changes_with_count(self):
        a = ac.group([_alert("r", "f", "j", "s", "2026-01-02")])[0]
        b = ac.group([_alert("r", "f", "j", "s", "2026-01-02"),
                      _alert("r", "f", "j", "s", "2026-01-09")])[0]
        self.assertEqual(a["class_key"], b["class_key"])
        self.assertNotEqual(a["fingerprint"], b["fingerprint"])


class Select(unittest.TestCase):
    def _classes(self, n):
        return ac.group([_alert("r", "f{0}".format(i), "j", "s",
                                "2026-01-{0:02d}".format(30 - i))
                         for i in range(n)])

    def test_closed_draft_under_old_fingerprint_keeps_newer_entry(self):
        c = self._classes(1)[0]
        rec = {"classes": [{"class_key": c["class_key"],
                            "fingerprint": c["fingerprint"], "state": "failed",
                            "failures": 1, "settled_at": "", "reason": ""}]}
        _, _, out = ac.select([c], rec, closed_drafts=[
            (c["class_key"], "0" * 16)])
        self.assertEqual(out["classes"], rec["classes"])

    def test_closed_retry_draft_settles_keeping_failure_count(self):
        # T-MF14: a failed entry under the newest fingerprint whose retry
        # draft the owner closed is settled (count kept), not retried again.
        c = self._classes(1)[0]
        rec = {"classes": [{"class_key": c["class_key"],
                            "fingerprint": c["fingerprint"], "state": "failed",
                            "failures": 1, "settled_at": "", "reason": ""}]}
        sel, skipped, out = ac.select([c], rec, closed_drafts=[
            (c["class_key"], c["fingerprint"])])
        self.assertEqual(sel, [])
        self.assertEqual(skipped["settled"], 1)
        self.assertEqual(len(out["classes"]), 1)
        self.assertEqual(out["classes"][0]["state"], "settled")
        self.assertEqual(out["classes"][0]["failures"], 1)
        self.assertEqual(out["classes"][0]["reason"], "closed")

    def test_old_closed_draft_lets_newest_fingerprint_reach_two_and_settle(self):
        # T-MF14: across runs, a closed draft under an older fingerprint
        # never resets the newest fingerprint's failure count.
        c = self._classes(1)[0]
        key, fp = c["class_key"], c["fingerprint"]
        rec = ac.empty_record()
        for _ in range(2):
            rec = ac.prune(rec, [c])
            sel, _, rec = ac.select([c], rec, closed_drafts=[(key, "0" * 16)])
            self.assertEqual([s["class_key"] for s in sel], [key])
            rec = ac.apply_outcome(rec, key, fp, "failure")
        self.assertEqual(rec["classes"], [{
            "class_key": key, "fingerprint": fp, "state": "settled",
            "failures": 2, "settled_at": "", "reason": "failures"}])
        sel, skipped, _ = ac.select([c], ac.prune(rec, [c]),
                                    closed_drafts=[(key, "0" * 16)])
        self.assertEqual(sel, [])
        self.assertEqual(skipped["settled"], 1)

    def test_cap_of_ten(self):
        sel, skipped, _ = ac.select(self._classes(12), ac.empty_record())
        self.assertEqual(len(sel), 10)
        self.assertEqual(skipped["cap"], 2)

    def test_oldest_first(self):
        sel, _, _ = ac.select(self._classes(3), ac.empty_record())
        times = [c["oldest_created_at"] for c in sel]
        self.assertEqual(times, sorted(times))

    def test_open_proposal_skipped(self):
        cs = self._classes(2)
        sel, skipped, _ = ac.select(cs, ac.empty_record(), open_proposals=[
            (cs[0]["class_key"], cs[0]["fingerprint"])])
        self.assertEqual(len(sel), 1)
        self.assertEqual(skipped["open_proposal"], 1)

    def test_open_proposal_matches_key_and_fingerprint(self):
        # T-MF84/86 (i): same key and fingerprint skips the class; (ii) the
        # same key under a stale fingerprint does not block the changed
        # class.
        c = self._classes(1)[0]
        key, fp = c["class_key"], c["fingerprint"]
        sel, skipped, _ = ac.select([c], ac.empty_record(),
                                    open_proposals=[(key, fp)])
        self.assertEqual((sel, skipped["open_proposal"]), ([], 1))
        sel, skipped, _ = ac.select([c], ac.empty_record(),
                                    open_proposals=[(key, "0" * 16)])
        self.assertEqual([s["class_key"] for s in sel], [key])
        self.assertEqual(skipped["open_proposal"], 0)

    def test_open_proposals_read_once(self):
        # T-MF85: the open-proposal set is built once before the loop, so a
        # one-pass iterable still skips every class it names.
        cs = self._classes(3)
        sel, skipped, _ = ac.select(cs, ac.empty_record(), open_proposals=iter(
            [(c["class_key"], c["fingerprint"]) for c in cs]))
        self.assertEqual((sel, skipped["open_proposal"]), ([], 3))

    def test_settled_skipped_until_fingerprint_changes(self):
        c = self._classes(1)[0]
        rec = ac.apply_outcome(ac.empty_record(), c["class_key"],
                               c["fingerprint"], "settle:shape", "t")
        sel, skipped, _ = ac.select([c], rec)
        self.assertEqual((sel, skipped["settled"]), ([], 1))
        changed = dict(c, fingerprint="other")
        sel, skipped, _ = ac.select([changed], rec)
        self.assertEqual(len(sel), 1)

    def test_retry_ranks_after_never_seen(self):
        old, new = self._classes(2)[::-1]
        # `old` has the later date here; make `first` retry despite oldest
        rec = ac.apply_outcome(ac.empty_record(), old["class_key"],
                               old["fingerprint"], "failure")
        sel, _, _ = ac.select([old, new], rec)
        self.assertEqual(sel[0]["class_key"], new["class_key"])
        self.assertEqual(sel[1]["class_key"], old["class_key"])

    def test_closed_draft_recorded_settled(self):
        c = self._classes(1)[0]
        sel, skipped, rec = ac.select([c], ac.empty_record(),
                                      closed_drafts=[(c["class_key"],
                                                      c["fingerprint"])])
        self.assertEqual(sel, [])
        self.assertEqual(rec["classes"][0]["reason"], "closed")


class Transitions(unittest.TestCase):
    def test_first_failure_failed_second_settled(self):
        r = ac.apply_outcome(ac.empty_record(), "k", "f", "failure", "t")
        self.assertEqual((r["classes"][0]["state"],
                          r["classes"][0]["failures"]), ("failed", 1))
        r = ac.apply_outcome(r, "k", "f", "failure", "t2")
        self.assertEqual((r["classes"][0]["state"],
                          r["classes"][0]["reason"]), ("settled", "failures"))
        self.assertEqual(len(r["classes"]), 1)

    def test_shape_refusal_settles_at_once(self):
        r = ac.apply_outcome(ac.empty_record(), "k", "f", "settle:shape", "t")
        self.assertEqual(r["classes"][0]["state"], "settled")

    def test_unknown_outcome_changes_nothing(self):
        r = ac.apply_outcome(ac.empty_record(), "k", "f", "published")
        self.assertEqual(r, ac.empty_record())

    def test_new_fingerprint_drops_old_entry(self):
        r = ac.apply_outcome(ac.empty_record(), "k", "f1", "settle:shape")
        r = ac.apply_outcome(r, "k", "f2", "failure")
        self.assertEqual([e["fingerprint"] for e in r["classes"]], ["f2"])

    def test_prune_removes_vanished_classes(self):
        r = ac.apply_outcome(ac.empty_record(), "k", "f", "settle:shape")
        self.assertEqual(ac.prune(r, []), ac.empty_record())

    def test_damaged_record_is_empty(self):
        self.assertEqual(ac.read_record({"classes": "x"}), ac.empty_record())
        self.assertEqual(ac.read_record([]), ac.empty_record())

    GOOD = {"class_key": "k", "fingerprint": "f", "state": "failed",
            "failures": 1, "settled_at": "", "reason": ""}

    def test_malformed_entries_are_dropped_and_reported(self):
        # T-MF120: failures must be a non-negative int (never a bool, a
        # float or a string); settled_at and reason must be strings.
        bads = [dict(self.GOOD, failures=v) for v in (True, -1, 1.0, "1")]
        bads += [dict(self.GOOD, settled_at=0), dict(self.GOOD, reason=None)]
        for bad in bads:
            dropped = []
            r = ac.read_record({"classes": [bad, self.GOOD]}, dropped)
            self.assertEqual(r, {"classes": [self.GOOD]}, bad)
            self.assertEqual(dropped, ["record entry 0 is malformed"], bad)
        dropped = []
        self.assertEqual(ac.read_record({"classes": [self.GOOD]}, dropped),
                         {"classes": [self.GOOD]})
        self.assertEqual(dropped, [])

    def test_failure_leaves_a_settled_class_unchanged(self):
        # T-MF121: a failure never rewrites a settled class's reason or
        # settled_at, whatever settled it.
        for reason in ("owner", "closed", "workflow-held", "failures"):
            entry = {"class_key": "k", "fingerprint": "f", "state": "settled",
                     "failures": 0, "settled_at": "t0", "reason": reason}
            rec = {"classes": [entry]}
            r = ac.apply_outcome(rec, "k", "f", "failure", "t9")
            self.assertEqual(r, {"classes": [entry]}, reason)

    def test_settle_leaves_a_settled_class_unchanged(self):
        # T-MF131: a settle:<reason> outcome on a settled class keeps its
        # original reason and settled_at too.
        for reason in ac.REASONS:
            entry = {"class_key": "k", "fingerprint": "f", "state": "settled",
                     "failures": 1, "settled_at": "t0", "reason": reason}
            for other in ac.REASONS:
                r = ac.apply_outcome({"classes": [entry]}, "k", "f",
                                     "settle:" + other, "t9")
                self.assertEqual(r, {"classes": [entry]}, (reason, other))

    def test_damaged_top_level_is_reported(self):
        # T-MF129: a wrong top level is named, so a caller can fail closed.
        for bad in ({"classes": "x"}, [], None, {"classes": [], "x": 1}):
            dropped = []
            self.assertEqual(ac.read_record(bad, dropped), ac.empty_record())
            self.assertEqual(dropped, [ac.RECORD_UNREADABLE], bad)


if __name__ == "__main__":
    unittest.main()
