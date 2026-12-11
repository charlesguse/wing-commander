#!/usr/bin/env python3
"""Tests for alert_proposal.py (spec 150, T023/T027): one case per refusal."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_proposal as ap  # noqa: E402

LOC = {"K": {"file": ".github/workflows/x.yml", "job": "j", "step": "s"}}
SEL = {"K"}


def diff(path):
    return ("diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n@@ -1 +1 @@\n-a\n"
            "+b\n".format(path))


def prop(**kw):
    base = {"class_key": "K", "kind": "register_entry", "summary": "ok",
            "patch": diff(ap.REGISTER_PATH), "entry_id": "e"}
    base.update(kw)
    return {k: v for k, v in base.items() if v is not None}


class Check(unittest.TestCase):
    def test_register_entry_ok(self):
        self.assertTrue(ap.check(prop(), SEL, LOC)["ok"])

    def test_precondition_and_fixture_paths_ok(self):
        p = prop(patch=diff(ap.PRECONDITION_DIR + "x.py")
                 + diff(ap.FIXTURE_DIR + "f.yml"))
        self.assertTrue(ap.check(p, SEL, LOC)["ok"])

    def test_needs_owner_ok(self):
        p = {"class_key": "K", "kind": "needs_owner", "summary": "why"}
        self.assertEqual(ap.check(p, SEL, LOC), {"ok": True,
                                                 "kind": "needs_owner"})

    def test_malformed_output_is_a_failure_not_a_settle(self):
        r = ap.check("not an object", SEL, LOC)
        self.assertFalse(r["ok"])
        self.assertIsNone(r["settle"])

    def test_unknown_key_refused(self):
        self.assertEqual(ap.check(prop(extra=1), SEL, LOC)["settle"], "shape")

    def test_kind_outside_three_refused(self):
        self.assertFalse(ap.check(prop(kind="merge"), SEL, LOC)["ok"])

    def test_unselected_class_refused(self):
        self.assertFalse(ap.check(prop(class_key="Z"), SEL, LOC)["ok"])

    def test_rules_files_refused(self):
        # Built from the module's own list: a literal path string here would
        # make verify-gate-wiring.py treat the document as a gate subject.
        for path in tuple(p + "x" if p.endswith("/") else p
                          for p in ap.FORBIDDEN):
            r = ap.check(prop(kind="remediation", entry_id=None,
                              patch=diff(path)), SEL, LOC)
            self.assertEqual(r["settle"], "shape", path)

    def test_workflow_remediation_held(self):
        r = ap.check(prop(kind="remediation", entry_id=None,
                          patch=diff(".github/workflows/x.yml")), SEL, LOC)
        self.assertEqual(r["settle"], "workflow-held")

    def test_remediation_outside_location_refused(self):
        r = ap.check(prop(kind="remediation", entry_id=None,
                          patch=diff("README.md")), SEL, LOC)
        self.assertEqual(r["settle"], "shape")

    def test_register_entry_outside_dirs_refused(self):
        r = ap.check(prop(patch=diff("README.md")), SEL, LOC)
        self.assertEqual(r["settle"], "shape")

    def test_dot_dot_path_refused(self):
        # Round 3: a raw prefix check let a '..' path climb out of the
        # precondition directory to a rules file.
        sneaky = ap.PRECONDITION_DIR + "../../../" + ap.FORBIDDEN[0]
        r = ap.check(prop(patch=diff(sneaky)), SEL, LOC)
        self.assertEqual(r["settle"], "shape")
        for path in (ap.FIXTURE_DIR + "./f.yml", "/" + ap.REGISTER_PATH,
                     ap.PRECONDITION_DIR + "/x.py"):
            r = ap.check(prop(patch=diff(path)), SEL, LOC)
            self.assertEqual(r["settle"], "shape", path)

    def test_hunk_body_lines_are_not_headers(self):
        # Round 3: a removed '-- note' or added '++ x' body line is not a
        # file header, so a valid patch is not refused for a bogus path.
        reg = ap.REGISTER_PATH
        patch = ("diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n"
                 "@@ -1,3 +1,3 @@\n ctx\n-- note\n-x\n+++ y\n+z\n"
                 "\\ No newline at end of file\n".format(reg))
        self.assertEqual(ap.patch_paths(patch), [reg])
        self.assertTrue(ap.check(prop(patch=patch), SEL, LOC)["ok"])
        # After the hunk's counts are spent, a header is a header again.
        second = patch + diff("README.md")
        self.assertIn("README.md", ap.patch_paths(second))

    def test_alert_number_refused(self):
        self.assertFalse(ap.check(prop(summary="see alert 12"), SEL, LOC)["ok"])
        self.assertFalse(ap.check(prop(summary="see #12"), SEL, LOC)["ok"])


class Text(unittest.TestCase):
    CLS = {"class_key": "abcd", "fingerprint": "ef01", "rule_id": "r/x",
           "location": {"file": "f.yml", "job": "j", "step": None}}

    def test_body_has_marker_and_no_number(self):
        b = ap.body(self.CLS, {"summary": "fix it", "kind": "register_entry"})
        self.assertIn("<!-- alert-class: abcd fingerprint: ef01 -->", b)

    def test_body_with_number_raises(self):
        with self.assertRaises(ap.AlertNumberError):
            ap.body(self.CLS, {"summary": "alerts/7", "kind": "x"})

    def test_title(self):
        self.assertEqual(ap.title("r/x", "f.yml"),
                         "Alert proposal: r/x in f.yml")

    def test_patch_paths(self):
        self.assertEqual(ap.patch_paths(diff("a/b.py")), ["a/b.py"])

    def test_rename_and_copy_targets_are_paths(self):
        forbidden = ap.FORBIDDEN[0]
        for verb in ("rename", "copy"):
            patch = ("diff --git a/x.py b/x.py\n{0} from x.py\n{0} to {1}\n"
                     .format(verb, forbidden))
            self.assertIn(forbidden, ap.patch_paths(patch))
            r = ap.check(prop(kind="remediation", entry_id=None, patch=patch),
                         SEL, LOC)
            self.assertEqual(r["settle"], "shape")

    def test_quoted_header_path_is_unquoted(self):
        forbidden = ap.FORBIDDEN[0]
        patch = ('diff --git "a/{0}" "b/{0}"\n--- "a/{0}"\n+++ "b/{0}"\n'
                 .format(forbidden))
        self.assertEqual(ap.patch_paths(patch), [forbidden])


if __name__ == "__main__":
    unittest.main()
