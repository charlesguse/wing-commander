"""A session fix PR that changes only description text merges on an
`undetermined` shared-reviewer round whose one gap is the check that fails
without the fix (owner decision 2026-12-13, the thread on #1635), and on
nothing looser: wc_text_only_change's proof and
wc_merge_evidence.text_only_exempt_round() decide it together."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import wc_merge_evidence as wme  # noqa: E402
import wc_shared_review  # noqa: E402
import wc_text_only_change as wtc  # noqa: E402

HEAD = "a" * 40
BASE_YAML = """\
on:
  workflow_call:
    inputs:
      # A load-bearing comment.
      sweep-workflow-paths:
        description: >
          A JSON array of workflow paths.
          Empty applies no restriction.
        type: string
        default: ""
jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - name: Echo
        run: echo hi
"""


def edit(old, new, text=BASE_YAML):
    assert text.count(old) == 1, old
    return text.replace(old, new)


DESCRIPTION_EDIT = edit("Empty applies no restriction.\n",
                        "Empty applies no restriction; an unfiltered sweep\n          costs two calls a run.\n")


class DescriptionOnlyChange(unittest.TestCase):
    def proof(self, head, base=BASE_YAML, path=".github/workflows/x.yml"):
        return wtc.description_only_change([{"path": path, "base": base, "head": head}])

    def test_description_text_alone_is_proven(self):
        self.assertEqual(self.proof(DESCRIPTION_EDIT), (True, ""))

    def test_a_new_description_key_is_not_proven(self):
        # A key the base lacks changes the mapping's shape, so the change
        # is more than description text.
        ok, reason = self.proof(BASE_YAML + "description: top-level\n")
        self.assertFalse(ok, reason)

    def test_a_comment_edit_is_not_proven(self):
        ok, reason = self.proof(edit("# A load-bearing comment.", "# An edited comment."))
        self.assertFalse(ok)
        self.assertIn("outside a description", reason)

    def test_a_behaviour_edit_is_not_proven(self):
        ok, reason = self.proof(edit("run: echo hi", "run: echo bye"))
        self.assertFalse(ok)
        self.assertIn("more than description text", reason)

    def test_a_default_edit_next_to_a_description_is_not_proven(self):
        ok, _ = self.proof(edit('default: ""', 'default: "x"', DESCRIPTION_EDIT))
        self.assertFalse(ok)

    def test_an_unread_side_is_not_proven(self):
        ok, reason = wtc.description_only_change([{"path": "p.yml", "base": None, "head": DESCRIPTION_EDIT}])
        self.assertFalse(ok)
        self.assertIn("not read", reason)

    def test_unparseable_yaml_is_not_proven(self):
        self.assertFalse(self.proof("on: [unclosed\n")[0])

    def test_no_changes_is_not_proven(self):
        self.assertFalse(wtc.description_only_change([])[0])

    def test_eligible_paths(self):
        ok = [{"path": ".github/workflows/a.yml"}, {"path": ".github/actions/b/action.yml"}]
        self.assertEqual(wtc.eligible_paths(ok), [".github/workflows/a.yml", ".github/actions/b/action.yml"])
        for files in ([{"path": "README.md"}],
                      [{"path": ".github/scripts/x.py"}],
                      [{"path": ".github/workflows/a.yml", "previousPath": ".github/workflows/b.yml"}],
                      [],
                      [{"path": ".github/workflows/w{0}.yml".format(i)} for i in range(wtc.MAX_FILES + 1)]):
            self.assertIsNone(wtc.eligible_paths(files), files)


def record(verdict="undetermined", check=wc_shared_review.UNDETERMINABLE, open_set=None,
           problem=wc_shared_review.POSITIVE, fixes=wc_shared_review.POSITIVE):
    return {"verdict": verdict, "open_set": open_set or [], "round": 1, "head_sha": HEAD,
            "purpose": {"answers": {"problem_real": problem, "change_fixes": fixes,
                                    "check_fails_without_fix": check}}}


class ExemptRound(unittest.TestCase):
    def test_only_the_missing_check_gap_is_exempt(self):
        self.assertTrue(wme.text_only_exempt_round(record()))
        for rec in (record(verdict="clean"), record(verdict="findings"),
                    record(check=wc_shared_review.POSITIVE),
                    record(problem=wc_shared_review.UNDETERMINABLE),
                    record(fixes=wc_shared_review.UNDETERMINABLE),
                    record(open_set=[{"id": "F1-1"}]),
                    {"verdict": "undetermined", "open_set": []}):
            self.assertFalse(wme.text_only_exempt_round(rec), rec)


class ReviewRoundCondition(unittest.TestCase):
    """_review_round_conditions with its record, run and confirmation reads
    stubbed, so only the verdict and the proof decide."""

    def condition(self, rec, proof):
        snap = {"comments": [], "headRefOid": HEAD, "shared_review_runs": {"7": {}}, "text_only": proof}
        rec = dict(rec, run_id="7")
        saved = (wc_shared_review.parse_records, wc_shared_review.deciding_round, wc_shared_review.confirm_record)
        wc_shared_review.parse_records = lambda comments, bot: [rec]
        wc_shared_review.deciding_round = lambda records, head: rec
        wc_shared_review.confirm_record = lambda r, run, branch: True
        try:
            return wme._review_round_conditions(snap, "bot[bot]", "main")[0]
        finally:
            (wc_shared_review.parse_records, wc_shared_review.deciding_round,
             wc_shared_review.confirm_record) = saved

    def test_exempt_round_with_proof_is_met(self):
        self.assertEqual(self.condition(record(), {"ok": True, "reason": ""})["result"], "met")

    def test_exempt_round_without_proof_is_unmet(self):
        for proof in (None, {"ok": False, "reason": "x.yml: changes more than description text"}):
            cond = self.condition(record(), proof)
            self.assertEqual(cond["result"], "unmet", proof)
            self.assertIn("not proven to be description text only", cond["reason"])

    def test_other_undetermined_rounds_stay_unmet_even_with_proof(self):
        cond = self.condition(record(problem=wc_shared_review.UNDETERMINABLE), {"ok": True, "reason": ""})
        self.assertEqual(cond["result"], "unmet")

    def test_clean_round_is_met_without_proof(self):
        self.assertEqual(self.condition(record(verdict="clean", check=wc_shared_review.POSITIVE), None)["result"],
                         "met")


class ReadProof(unittest.TestCase):
    """_read_text_only_proof reads nothing for a PR the exemption cannot
    help, and fails closed on a read that fails."""

    def run_read(self, rec, files, texts, merge_base="b" * 40):
        snap = {"comments": [], "headRefOid": HEAD, "baseRefName": "main", "files": files}
        reads = []

        def read_text(path, ref):
            reads.append((path, ref))
            value = texts.get((path, ref))
            if value is None:
                raise ValueError("not found")
            return value

        saved = (wc_shared_review.parse_records, wc_shared_review.deciding_round, wme._gh_ok)
        wc_shared_review.parse_records = lambda comments, bot: [rec]
        wc_shared_review.deciding_round = lambda records, head: rec
        wme._gh_ok = lambda args: '{"merge_base_commit": {"sha": "%s"}}' % merge_base
        try:
            wme._read_text_only_proof("o/r", snap, "bot[bot]", read_text=read_text)
        finally:
            wc_shared_review.parse_records, wc_shared_review.deciding_round, wme._gh_ok = saved
        return snap["text_only"], reads

    def test_a_clean_round_reads_nothing(self):
        proof, reads = self.run_read(record(verdict="clean"), [{"path": ".github/workflows/x.yml"}], {})
        self.assertIsNone(proof)
        self.assertEqual(reads, [])

    def test_a_description_change_is_proven(self):
        path = ".github/workflows/x.yml"
        proof, _ = self.run_read(record(), [{"path": path}],
                                 {(path, "b" * 40): BASE_YAML, (path, HEAD): DESCRIPTION_EDIT})
        self.assertEqual(proof, {"ok": True, "reason": ""})

    def test_a_failed_read_fails_closed(self):
        path = ".github/workflows/x.yml"
        proof, _ = self.run_read(record(), [{"path": path}], {(path, HEAD): DESCRIPTION_EDIT})
        self.assertFalse(proof["ok"])

    def test_a_non_yaml_file_is_not_read(self):
        proof, reads = self.run_read(record(), [{"path": "README.md"}], {})
        self.assertFalse(proof["ok"])
        self.assertEqual(reads, [])


if __name__ == "__main__":
    unittest.main()
