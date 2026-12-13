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

    def test_a_description_restyled_from_block_to_quoted_is_proven(self):
        head = edit(">\n          A JSON array of workflow paths.\n          Empty applies no restriction.\n",
                    '"A JSON array of workflow paths."\n')
        self.assertEqual(self.proof(head), (True, ""))

    def test_a_new_description_key_is_not_proven(self):
        # A key the base lacks changes the mapping's shape, so the change
        # is more than description text.
        ok, reason = self.proof(BASE_YAML + "description: top-level\n")
        self.assertFalse(ok, reason)

    def test_a_comment_edit_is_not_proven(self):
        ok, reason = self.proof(edit("# A load-bearing comment.", "# An edited comment."))
        self.assertFalse(ok)
        self.assertIn("more than description text", reason)

    def test_a_comment_trailing_a_description_is_not_proven(self):
        base = edit("Empty applies no restriction.\n", "Empty applies no restriction.\n        # trailing\n")
        ok, _ = self.proof(edit("# trailing", "# edited", base), base=base)
        self.assertFalse(ok)
        base = edit("description: >\n          A JSON array of workflow paths.\n          Empty applies no restriction.",
                    "description: Workflow paths.  # see clarify.yml")
        ok, reason = self.proof(edit("see clarify.yml", "see plan.yml", base), base=base)
        self.assertFalse(ok, reason)
        self.assertTrue(self.proof(edit("Workflow paths.", "Paths.", base), base=base)[0])

    def test_a_comment_on_a_block_scalar_header_is_not_proven(self):
        # `description: > # note`: the header's comment sits inside the
        # scalar's parser span, so it must stay in the byte-compared skeleton.
        base = edit("description: >\n", "description: > # see clarify.yml\n")
        ok, reason = self.proof(edit("see clarify.yml", "see plan.yml", base), base=base)
        self.assertFalse(ok, reason)
        self.assertIn("more than description text", reason)
        self.assertTrue(self.proof(edit("Empty applies", "Nothing applies", base), base=base)[0])

    def test_a_description_key_outside_a_documentation_position_is_behaviour(self):
        # A step's `with: description:` or a job's `env: description:` is an
        # input the action or script reads, not documentation.
        for block in ("        with:\n          description: v1 notes\n",
                      "        env:\n          description: v1 notes\n"):
            base = edit("        run: echo hi\n", "        run: echo hi\n" + block)
            ok, reason = self.proof(edit("v1 notes", "v2 notes", base), base=base)
            self.assertFalse(ok, block)
            self.assertIn("more than description text", reason)

    def test_a_flow_line_holding_a_description_proves_only_the_description(self):
        # PyYAML (YAML 1.1) reads 1:20 and 80 alike; GitHub does not. The
        # bytes outside the description must not change.
        base = BASE_YAML.replace(
            "      sweep-workflow-paths:\n        description: >\n          A JSON array of workflow paths.\n"
            "          Empty applies no restriction.\n        type: string\n        default: \"\"\n",
            "      sweep-workflow-paths: {description: Paths., type: string, default: 1:20}\n")
        self.assertIn("{description: Paths.", base)
        ok, _ = self.proof(base.replace("Paths., type: string, default: 1:20", "Path list., type: string, default: 80"),
                           base=base)
        self.assertFalse(ok)
        self.assertTrue(self.proof(base.replace("Paths.,", "Path list.,"), base=base)[0])

    def test_an_alias_is_not_proven_and_never_crashes(self):
        base = BASE_YAML + "x: &a [*a]\n"
        ok, reason = self.proof(edit("Empty applies", "None applies", base), base=base)
        self.assertFalse(ok)
        self.assertIn("alias", reason)

    def test_an_action_description_is_proven(self):
        base = "name: x\ndescription: Does x.\ninputs:\n  a:\n    description: The a.\nruns:\n  using: composite\n"
        head = base.replace("Does x.", "Does x well.").replace("The a.", "The a input.")
        self.assertEqual(self.proof(head, base=base, path=".github/actions/x/action.yml"), (True, ""))
        ok, _ = self.proof(head, base=base, path=".github/actions/x/config.yml")
        self.assertFalse(ok)

    def test_a_behaviour_edit_is_not_proven(self):
        ok, reason = self.proof(edit("run: echo hi", "run: echo bye"))
        self.assertFalse(ok)
        self.assertIn("more than description text", reason)

    def test_a_default_edit_next_to_a_description_is_not_proven(self):
        ok, _ = self.proof(edit('default: ""', 'default: "x"', DESCRIPTION_EDIT))
        self.assertFalse(ok)

    def test_an_unread_side_is_not_proven(self):
        ok, reason = wtc.description_only_change([{"path": ".github/workflows/p.yml", "base": None, "head": DESCRIPTION_EDIT}])
        self.assertFalse(ok)
        self.assertIn("not read", reason)

    def test_unparseable_yaml_is_not_proven(self):
        self.assertFalse(self.proof("on: [unclosed\n")[0])

    def test_a_value_yaml_cannot_build_is_not_proven_and_never_crashes(self):
        # safe_load raises ValueError, not YAMLError, on an impossible date.
        for scalar in ("2026-02-30", "2026-13-01"):
            base = BASE_YAML + "env:\n  D: {0}\n".format(scalar)
            ok, reason = self.proof(edit("Empty applies", "None applies", base), base=base)
            self.assertFalse(ok, scalar)
            self.assertIn("does not parse as YAML", reason)

    def test_no_changes_is_not_proven(self):
        self.assertFalse(wtc.description_only_change([])[0])

    def test_eligible_paths(self):
        ok = [{"path": ".github/workflows/a.yml"}, {"path": ".github/actions/b/action.yml"}]
        self.assertEqual(wtc.eligible_paths(ok), [".github/workflows/a.yml", ".github/actions/b/action.yml"])
        for files in ([{"path": "README.md"}],
                      [{"path": ".github/scripts/x.py"}],
                      [{"path": ".github/actions/b/data.yml"}],
                      [{"path": ".github/workflows/sub/a.yml"}],
                      [{"path": ".github/workflows/a.yml", "previousPath": ".github/workflows/b.yml"}],
                      [],
                      [{"path": ".github/workflows/w{0}.yml".format(i)} for i in range(wtc.MAX_FILES + 1)]):
            self.assertIsNone(wtc.eligible_paths(files), files)


def record(verdict="undetermined", check=wc_shared_review.UNDETERMINABLE, open_set=None,
           problem=wc_shared_review.POSITIVE, fixes=wc_shared_review.POSITIVE, source=True):
    return {"verdict": verdict, "open_set": open_set or [], "round": 1, "head_sha": HEAD,
            "purpose": {"source": {"kind": "issue"} if source else None,
                        "answers": {"problem_real": problem, "change_fixes": fixes,
                                    "check_fails_without_fix": check}}}


def artifact_of(rec):
    """What fetch_run_facts keeps from the run's artifact for `rec`, built by
    the real reader from a zip holding the record."""
    import io
    import zipfile
    payload = dict(rec, reviewer=wc_shared_review.REVIEWER)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("record-{0}.md".format(HEAD), wc_shared_review._marker(payload))
    return wc_shared_review.artifact_purpose(buf.getvalue(), wc_shared_review.ARTIFACT_PREFIX + HEAD)


class ExemptRound(unittest.TestCase):
    def test_only_the_missing_check_gap_is_exempt(self):
        self.assertTrue(wme.text_only_exempt_round(record()))
        for rec in (record(verdict="clean"), record(verdict="findings"),
                    record(check=wc_shared_review.POSITIVE),
                    record(problem=wc_shared_review.UNDETERMINABLE),
                    record(fixes=wc_shared_review.UNDETERMINABLE),
                    record(open_set=[{"id": "F1-1"}]),
                    record(source=False),
                    None,
                    {"verdict": "undetermined", "open_set": []}):
            self.assertFalse(wme.text_only_exempt_round(rec), rec)

    def test_a_malformed_purpose_is_not_exempt_and_never_crashes(self):
        # parse_records shape-checks only round, verdict and head_sha.
        for purpose in ("n/a", [], 3, {"source": "#1635", "answers": []}, {"source": "#1635", "answers": "x"}):
            rec = dict(record(), purpose=purpose)
            self.assertFalse(wme.text_only_exempt_round(rec), purpose)


class ReviewRoundCondition(unittest.TestCase):
    """_review_round_conditions with its record, run and confirmation reads
    stubbed, so only the verdict and the proof decide."""

    def condition(self, rec, proof, artifact_rec=None):
        artifact = artifact_of(artifact_rec or rec)
        snap = {"comments": [], "headRefOid": HEAD, "text_only": proof,
                "shared_review_runs": {"7": {"artifact_purposes": {wc_shared_review.ARTIFACT_PREFIX + HEAD: artifact}}}}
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

    def test_an_edited_comment_does_not_make_a_round_exempt(self):
        # confirm_record compares only the verdict, so a comment whose
        # answers or open set were edited still confirms: the exemption
        # reads them from the artifact.
        for artifact_rec in (record(problem=wc_shared_review.UNDETERMINABLE),
                             record(open_set=[{"id": "F1-1"}]),
                             record(source=False)):
            cond = self.condition(record(), {"ok": True, "reason": ""}, artifact_rec=artifact_rec)
            self.assertEqual(cond["result"], "unmet", artifact_rec)

    def test_a_round_with_no_purpose_is_not_exempt(self):
        cond = self.condition(record(source=False), {"ok": True, "reason": ""})
        self.assertEqual(cond["result"], "unmet")

    def test_other_undetermined_rounds_stay_unmet_even_with_proof(self):
        cond = self.condition(record(problem=wc_shared_review.UNDETERMINABLE), {"ok": True, "reason": ""})
        self.assertEqual(cond["result"], "unmet")

    def test_clean_round_is_met_without_proof(self):
        self.assertEqual(self.condition(record(verdict="clean", check=wc_shared_review.POSITIVE), None)["result"],
                         "met")


class ReadProof(unittest.TestCase):
    """_read_text_only_proof reads nothing for a PR the exemption cannot
    help, and fails closed on a read that fails."""

    def run_read(self, rec, files, texts, merge_base="b" * 40, merge_commit=None, counts=None):
        snap = {"comments": [], "headRefOid": HEAD, "baseRefName": "main", "files": files,
                "counts": counts if counts is not None else {"files": len(files), "head_sha": HEAD}}
        reads, calls = [], []
        self.calls = calls

        def read_text(path, ref):
            reads.append((path, ref))
            value = texts.get((path, ref))
            if value is None:
                raise ValueError("not found")
            return value

        saved = (wc_shared_review.parse_records, wc_shared_review.deciding_round, wme._gh_ok)
        wc_shared_review.parse_records = lambda comments, bot: [rec]
        wc_shared_review.deciding_round = lambda records, head: rec
        def gh_ok(args):
            calls.append(args[-1])
            if "/commits/" in args[-1]:
                return '{"parents": [{"sha": "%s"}, {"sha": "%s"}]}' % ("p" * 40, HEAD)
            return '{"merge_base_commit": {"sha": "%s"}}' % merge_base

        wme._gh_ok = gh_ok
        try:
            kwargs = {} if merge_commit is None else {"merge_commit": merge_commit, "as_of": "2026-12-13T00:00:00Z"}
            wme._read_text_only_proof("o/r", snap, "bot[bot]", read_text=read_text, **kwargs)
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

    def test_a_merge_base_at_the_head_is_not_proven(self):
        # A merged PR's head is an ancestor of main after a merge commit, so
        # main...head reports the head as the merge base: both sides would
        # be read at the head and any change would look like none.
        path = ".github/workflows/x.yml"
        behaviour = edit("run: echo hi", "run: echo bye")
        proof, reads = self.run_read(record(), [{"path": path}], {(path, HEAD): behaviour}, merge_base=HEAD)
        self.assertFalse(proof["ok"])
        self.assertEqual(reads, [])

    def test_a_merged_pr_compares_from_its_merge_commits_first_parent(self):
        path = ".github/workflows/x.yml"
        proof, _ = self.run_read(record(), [{"path": path}],
                                 {(path, "b" * 40): BASE_YAML, (path, HEAD): DESCRIPTION_EDIT},
                                 merge_commit="m" * 40)
        self.assertEqual(proof, {"ok": True, "reason": ""})
        self.assertEqual(self.calls, ["repos/o/r/commits/" + "m" * 40,
                                      "repos/o/r/compare/{0}...{1}?per_page=1".format("p" * 40, HEAD)])
        proof, reads = self.run_read(record(), [{"path": path}], {}, merge_commit="")
        self.assertEqual(proof["reason"], "the merge base was not read")
        self.assertEqual(reads, [])

    def test_an_added_file_is_refused_by_its_missing_base(self):
        # Snapshot file entries carry no status: the base read, which 404s
        # for an added file, is what refuses it.
        path = ".github/workflows/new.yml"
        proof, reads = self.run_read(record(), [{"path": path}], {(path, HEAD): DESCRIPTION_EDIT})
        self.assertFalse(proof["ok"])
        self.assertIn("not read", proof["reason"])
        self.assertIn((path, "b" * 40), reads)

    def test_a_file_list_read_at_another_head_is_not_proven(self):
        path = ".github/workflows/x.yml"
        texts = {(path, "b" * 40): BASE_YAML, (path, HEAD): DESCRIPTION_EDIT}
        for counts in ({"files": 1, "head_sha": "c" * 40}, {"files": 2, "head_sha": HEAD}, {}):
            proof, reads = self.run_read(record(), [{"path": path}], texts, counts=counts)
            self.assertFalse(proof["ok"], counts)
            self.assertEqual(reads, [])

    def test_a_non_yaml_file_is_not_read(self):
        proof, reads = self.run_read(record(), [{"path": "README.md"}], {})
        self.assertFalse(proof["ok"])
        self.assertEqual(reads, [])


if __name__ == "__main__":
    unittest.main()
