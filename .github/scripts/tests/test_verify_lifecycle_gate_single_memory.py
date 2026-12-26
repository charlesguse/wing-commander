"""Gate 207 fails on a seeded reintroduction of the gate's own memory
(specs/151-gate-shared-reviewer-memory, SC-005).
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_verify_lifecycle_gate_single_memory.py'
"""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..")
_spec = importlib.util.spec_from_file_location(
    "verify_lifecycle_gate_single_memory", os.path.join(SCRIPTS, "verify-lifecycle-gate-single-memory.py"))
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

# A seeded reintroduction: the old gate's partition step, as it was before
# the move, pasted back beside the shared round's disposition.
REINTRODUCED = '''
          sys.path.insert(0, ".wc-pristine-repo/.github/scripts")
          from wc_review_finding_fingerprint import fingerprint, norm
          from wc_convergence import evaluate, read_round_records, round_findings
          folded_fps = set(review_gate.get("folded_fingerprints") or [])
'''


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class SingleMemory(unittest.TestCase):
    def setUp(self):
        self.wf = _read(gate.WORKFLOW)
        self.helper = _read(gate.HELPER)

    def test_shipped_gate_passes(self):
        self.assertEqual(gate.run(self.wf, self.helper), [])

    def test_seeded_reintroduction_fails(self):
        problems = gate.check_texts(self.wf + REINTRODUCED, self.helper)
        joined = "\n".join(problems)
        for what in ("fingerprint identity", "folded-findings ledger", "round records read as memory",
                     "fed from the gate's own round records"):
            self.assertIn(what, joined)

    def test_a_comment_naming_the_old_form_is_not_code(self):
        self.assertEqual(gate.check_texts(self.wf + "\n# wc_review_finding_fingerprint is gone\n", self.helper), [])

    def test_dropping_the_shared_dispatch_fails(self):
        mutated = self.wf.replace("workflow-file: wing-commander-shared-pr-reviewer.yml", "workflow-file: x.yml")
        self.assertTrue(gate.check_texts(mutated, self.helper))

    def test_helper_reading_unconfirmed_records_fails(self):
        mutated = self.helper.replace("sr.confirmed_from_github(", "sr.parse_records(")
        self.assertTrue(gate.check_texts(self.wf, mutated))

    def test_title_keyed_folds_fail_the_identity_check(self):
        self.assertTrue(gate.check_identity(gate._TitleKeyed))

    def test_every_mutation_is_caught(self):
        self.assertEqual(gate.self_test(), 0)


if __name__ == "__main__":
    unittest.main()
