"""The not-converging stop read from a `final` PR's shared round records
(specs/151-gate-shared-reviewer-memory, FR-008, FR-010).
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_convergence_shared_final.py'
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import wc_convergence as wc  # noqa: E402

# Heads no repository has: the git-derived signals are unknowable, so the
# count, recurrence and recorded-growth signals are what is read.
HEADS = ["%040x" % (0xabc000 + n) for n in range(1, 8)]


def f(fid, status, line=1, in_scope=True, file="a.py"):
    return {"id": fid, "status": status, "in_scope": in_scope, "file": file, "line": line}


def rec(n, open_=(), closed=(), **extra):
    r = {"round": n, "head_sha": HEADS[n - 1], "open_set": list(open_), "findings": list(closed)}
    r.update(extra)
    return r


def decide(records, fold_checked=()):
    return wc.evaluate_shared(records, "HEAD", HERE, fold_checked)


class SharedFinalRounds(unittest.TestCase):
    def test_repeats_are_not_counted(self):
        # One finding reworded every round keeps its id: count 1, 0, 0.
        records = [rec(1, [f("F1-1", "upheld")]), rec(2, [f("F1-1", "upheld")]), rec(3, [f("F1-1", "upheld")])]
        rounds, recur = wc.shared_final_rounds(records)
        self.assertEqual([r["count"] for r in rounds], [1, 0, 0])
        self.assertEqual(recur, [[], [], []])
        self.assertFalse(decide(records)["stop"])

    def test_new_upheld_findings_each_round_trip_the_stop(self):
        records = [rec(1, [f("F1-1", "upheld")]),
                   rec(2, [f("F1-1", "upheld"), f("F2-1", "upheld", 5)]),
                   rec(3, [f("F1-1", "upheld"), f("F2-1", "upheld", 5), f("F3-1", "upheld", 9)])]
        got = decide(records)
        self.assertIn("count-not-falling", got["tripped"])
        self.assertTrue(got["stop"])

    def test_dismissed_then_reopened_counts_as_new(self):
        records = [rec(1, [], [f("F1-1", "dismissed")]), rec(2, [f("F1-1", "reopened")])]
        rounds, recur = wc.shared_final_rounds(records)
        self.assertEqual([r["count"] for r in rounds], [0, 1])
        self.assertEqual(recur, [[], []])

    def test_resolved_then_reopened_is_a_recurrence(self):
        records = [rec(1, [f("F1-1", "upheld")]), rec(2, [], [f("F1-1", "resolved")]),
                   rec(3, [f("F1-1", "reopened")])]
        rounds, recur = wc.shared_final_rounds(records)
        self.assertEqual(recur[2], ["F1-1"])
        got = decide(records)
        self.assertIn("recurrence", got["tripped"])

    def test_folded_then_still_open_is_a_recurrence(self):
        records = [rec(1, [f("F1-1", "upheld")]), rec(2, [f("F1-1", "upheld")]), rec(3, [f("F1-1", "upheld")])]
        rounds, recur = wc.shared_final_rounds(records, fold_checked={"F1-1"})
        self.assertEqual(recur, [[], ["F1-1"], ["F1-1"]])
        self.assertIn("recurrence", decide(records, {"F1-1"})["tripped"])

    def test_out_of_scope_findings_are_not_counted(self):
        rounds, _ = wc.shared_final_rounds([rec(1, [f("F1-1", "upheld", in_scope=False)])])
        self.assertEqual(rounds[0]["count"], 0)

    def test_attribution_reads_the_counted_findings(self):
        records = [rec(1, [f("F1-1", "upheld", 3)]), rec(2, [f("F1-1", "upheld", 3), f("F2-1", "upheld", 7)])]
        rounds, _ = wc.shared_final_rounds(records)
        self.assertEqual([e["fingerprint"] for e in rounds[1]["findings"]], ["F2-1"])
        self.assertEqual(rounds[1]["findings"][0]["line"], 7)

    def test_round_numbers_are_shared_rounds_only(self):
        # A PR with old-gate rounds before the move still starts at 1, so
        # the stop cannot trip before the third shared round.
        records = [rec(1, [f("F1-1", "upheld")], premove_rounds=2, fresh_memory=True),
                   rec(2, [f("F1-1", "upheld"), f("F2-1", "upheld", 4)])]
        rounds, _ = wc.shared_final_rounds(records)
        self.assertEqual([r["round"] for r in rounds], [1, 2])
        self.assertFalse(decide(records)["stop"])

    def test_incomplete_round_is_left_out_of_the_history(self):
        # MF-004: 4 -> incomplete -> 2 is not count-not-falling; the
        # incomplete round is no zero-count row, and the result is the same
        # as the history without it.
        first = [f("F1-%d" % n, "upheld", n) for n in range(1, 5)]
        resolved = [f("F1-%d" % n, "resolved", n) for n in range(1, 5)]
        r1 = rec(1, first)
        r2 = rec(2, first, verdict="incomplete")
        r3 = rec(3, [f("F3-1", "upheld", 20), f("F3-2", "upheld", 30)], resolved)
        rounds, _ = wc.shared_final_rounds([r1, r2, r3])
        self.assertEqual([(r["round"], r["count"]) for r in rounds], [(1, 4), (2, 2)])
        got, without = decide([r1, r2, r3]), decide([r1, r3])
        self.assertNotIn("count-not-falling", got["tripped"])
        self.assertFalse(got["stop"])
        self.assertEqual((got["stop"], got["tripped"], got["reason"]),
                         (without["stop"], without["tripped"], without["reason"]))

    def test_open_findings_skip_an_incomplete_latest_round(self):
        # Rounds 1-2 reviewed, round 3 incomplete: the hand-off lists round
        # 2's open findings, not round 3's empty open_set.
        records = [rec(1, [f("F1-1", "upheld")]), rec(2, [f("F1-1", "upheld"), f("F2-1", "upheld", 5)]),
                   rec(3, [], verdict="incomplete")]
        got = decide(records)
        self.assertEqual(sorted(o["fingerprint"] for o in got["open_findings"]), ["F1-1", "F2-1"])

    def test_two_records_of_one_round_are_one_round_the_newer(self):
        # T055: a re-run posts round 1 again; it is one round 1, the newer
        # record's, never rounds 1 and 2.
        older = rec(1, [f("F1-1", "upheld")])
        newer = rec(1, [f("F1-1", "upheld"), f("F1-2", "upheld", 4)])
        rounds, recur = wc.shared_final_rounds([older, newer])
        self.assertEqual([(r["round"], r["count"]) for r in rounds], [(1, 2)])
        self.assertEqual(sorted(e["fingerprint"] for e in rounds[0]["findings"]), ["F1-1", "F1-2"])
        self.assertEqual(recur, [[]])

    def test_budget_counts_a_re_posted_round_once(self):
        # T055: two confirmed records of round 1 use one of FINAL_BUDGET.
        import wc_shared_review as sr
        records = [rec(1, premove_rounds=0), rec(1, premove_rounds=0), rec(2)]
        self.assertEqual(sr.final_budget_used(records), 2)

    def test_growth_reads_the_recorded_diff_lines(self):
        records = [rec(1, [f("F1-1", "upheld")], diff_lines=100),
                   rec(2, [f("F1-1", "upheld")], diff_lines=120),
                   rec(3, [f("F1-1", "upheld")], diff_lines=200)]
        got = decide(records)
        self.assertIn("growth", got["tripped"])
        self.assertTrue(got["growth_recorded"])

    def test_rearm_reads_the_stored_fingerprint_with_head_moved_fallback(self):
        records = [rec(3, diff_fp="empty")]
        # The current head's fingerprint cannot be computed for an unknown
        # head: falls back to "head moved" (eligible).
        self.assertTrue(wc.rearmed_after_stop(records, 3, "HEAD", HEADS[0], HERE))
        # A record with no fingerprint falls back too.
        self.assertTrue(wc.rearmed_after_stop([rec(3)], 3, "HEAD", HEADS[0], HERE))
        # The same diff as at the stop is not re-armed.
        self.assertFalse(wc.rearmed_after_stop([rec(3, diff_fp=wc.diff_fingerprint("HEAD", "HEAD", HERE))],
                                                3, "HEAD", "HEAD", HERE))

    def test_shared_records_are_never_read_as_old_gate_records(self):
        body = "<!-- wing-commander-shared-review-round {\"round\": 1, \"head_sha\": \"x\", \"findings\": []} -->"
        comment = {"body": body, "user": {"login": "app[bot]", "type": "Bot"}}
        self.assertEqual(wc.read_round_records([comment], "app[bot]"), [])

    def test_no_records_is_no_stop(self):
        self.assertFalse(decide([])["stop"])


if __name__ == "__main__":
    unittest.main()
