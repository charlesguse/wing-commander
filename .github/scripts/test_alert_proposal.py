#!/usr/bin/env python3
"""Tests for alert_proposal.py (spec 150, T023/T027): one case per refusal."""
from __future__ import annotations

import os
import re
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

    def test_forbidden_paths_are_normalised_and_case_blind(self):
        # T-MF132: built from the module's own list (see above). Each rules
        # path is refused in lower, upper and swapped case, bare (a
        # directory with no file under it), and in a non-normalised spelling;
        # an allowed path is still accepted.
        variants = []
        for f in ap.FORBIDDEN:
            bare = f.rstrip("/")
            under = bare + "/x" if f.endswith("/") else bare
            for p in (bare, under):
                variants += [p, p.lower(), p.upper(), p.swapcase(),
                             "./" + p, "a/../" + p, "a//../" + p]
            if not f.endswith("/"):
                variants.append("sub/dir/" + f.lower())
        for path in variants:
            self.assertTrue(ap._forbidden(path), path)
        for ok in (ap.PRECONDITION_DIR + "x.py", ap.REGISTER_PATH,
                   "docs/x.md", ".github/scripts/claude_md.py"):
            self.assertFalse(ap._forbidden(ok), ok)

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

    def test_patch_lines_split_on_newline_only(self):
        # T-MF116: git does not split a line at these separators, so each
        # stays inside its added line: the number is caught there and the
        # hunk's line counts do not drift.
        reg = ap.REGISTER_PATH
        head = "diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n".format(reg)
        for sep in ap.LINE_SEPARATORS:
            body = (head + "@@ -1,2 +1,2 @@\n-a\n-b\n+alerts" + sep
                    + "/123\n+z\n")
            patch = body + diff("README.md")
            self.assertEqual(ap.added_lines(patch),
                             ["alerts" + sep + "/123", "z", "b"], repr(sep))
            self.assertTrue(any(ap.has_alert_number(t)
                                for t in ap.added_lines(patch)), repr(sep))
            self.assertIn("README.md", ap.patch_paths(patch), repr(sep))
            r = ap.check(prop(patch=body), SEL, LOC)
            self.assertFalse(r["ok"], repr(sep))
            self.assertIsNone(r["settle"], repr(sep))  # refused, retryable
        self.assertEqual(ap.patch_lines("a\r\nb\n"), ["a", "b"])

    def test_number_split_by_a_separator_is_caught(self):
        # T-MF117: the scan reads each separator as a space.
        for text in ("see alert 123", "see alert\x85 42",
                     "alert no. 5"):
            self.assertTrue(ap.has_alert_number(text), repr(text))
            with self.assertRaises(ap.AlertNumberError):
                ap.assert_no_alert_numbers(text)
        self.assertFalse(ap.has_alert_number("alert text"))

    def test_alert_number_refused(self):
        self.assertFalse(ap.check(prop(summary="see alert 12"), SEL, LOC)["ok"])
        self.assertFalse(ap.check(prop(summary="see #12"), SEL, LOC)["ok"])

    def test_alert_number_scan_reads_added_lines_only(self):
        # T-MF24: context and removed lines are the repository as it is; a
        # number shape there must not refuse a valid patch.
        reg = ap.REGISTER_PATH
        head = "diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n".format(reg)
        ok = head + "@@ -1,2 +1,2 @@\n ctx see #12\n-old alert 7\n+new\n"
        self.assertTrue(ap.check(prop(patch=ok), SEL, LOC)["ok"])
        bad = head + "@@ -1,2 +1,2 @@\n ctx\n-old\n+new see #12\n"
        r = ap.check(prop(patch=bad), SEL, LOC)
        self.assertFalse(r["ok"])
        self.assertIsNone(r["settle"])  # T-MF43: refused, but retryable
        self.assertEqual(ap.check(prop(entry_id="alert 9"), SEL, LOC)[
            "settle"], "shape")
        self.assertEqual(ap.added_lines(bad), ["new see #12"])

    def test_patch_number_shape_does_not_settle_the_class(self):
        # T-MF43: a number shape in a non-prose added line (a colour, a key,
        # a path) is refused as a retryable failure, never a settle; one in
        # the summary or entry_id still settles the class as shape.
        reg = ap.REGISTER_PATH
        head = "diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n".format(reg)
        for added in ('+  "color": "#123456"', "+  key_#7: 1",
                      "+  path: alerts/3/x"):
            r = ap.check(prop(patch=head + "@@ -1 +1 @@\n-a\n" + added + "\n"),
                         SEL, LOC)
            self.assertEqual((r["ok"], r["settle"]), (False, None), added)
        r = ap.check(prop(patch=diff(ap.FIXTURE_DIR + "case-#4.yml")), SEL, LOC)
        self.assertEqual((r["ok"], r["settle"]), (False, None))
        for p in (prop(summary="fixes alert 12"), prop(summary="see #3"),
                  prop(entry_id="e-#5")):
            r = ap.check(p, SEL, LOC)
            self.assertEqual((r["ok"], r["settle"]), (False, "shape"), p)

    def test_quoted_escaped_paths_are_decoded(self):
        # T-MF27: git C-quotes a name with octal or \n \t \\ \" escapes;
        # the checks must see the name git writes, not its spelling.
        def octal(s):
            return "".join("\\{0:03o}".format(ord(c)) for c in s)

        def quoted_diff(spelled):
            return ('diff --git "a/{0}" "b/{0}"\n--- "a/{0}"\n+++ "b/{0}"\n'
                    "@@ -1 +1 @@\n-a\n+b\n".format(spelled))
        rules = ap.FORBIDDEN[0]
        claude_dir = ap.FORBIDDEN[1] + "x"
        cases = [octal(rules),
                 octal(claude_dir[:7]) + claude_dir[7:],
                 ap.PRECONDITION_DIR + octal("..") + "/" + octal("..")
                 + "/x.py"]
        want = ["patch touches a rules file", "patch touches a rules file",
                "patch path is not a plain repository path"]
        for spelled, detail in zip(cases, want):
            r = ap.check(prop(patch=quoted_diff(spelled)), SEL, LOC)
            self.assertEqual(r["settle"], "shape", spelled)
            r = ap.check(prop(kind="remediation", entry_id=None,
                              patch=quoted_diff(spelled)), SEL, LOC)
            self.assertEqual((r["settle"], r["detail"]), ("shape", detail),
                             spelled)
        self.assertIn(rules, ap.patch_paths(quoted_diff(octal(rules))))
        self.assertEqual(ap._c_unquote('a\\tb\\\\c\\"d\\303\\251'),
                         'a\tb\\c"dé')
        # An escaped quote inside a quoted header still parses as one path.
        self.assertIn('x"y.py', ap.patch_paths(quoted_diff('x\\"y.py')))

    def test_path_with_space_parsed_as_git_writes_it(self):
        # T-MF110: `\S+` cut `my file.yml` at the space, so a patch to the
        # class's own file read as `my` and was refused.
        loc = {"K": {"file": "docs/my file.yml", "job": "j", "step": "s"}}
        spaced = ("diff --git a/docs/my file.yml b/docs/my file.yml\n"
                  "--- a/docs/my file.yml\t\n+++ b/docs/my file.yml\t\n"
                  "@@ -1 +1 @@\n-a\n+b\n")
        self.assertEqual(ap.patch_paths(spaced), ["docs/my file.yml"])
        r = ap.check(prop(kind="remediation", entry_id=None, patch=spaced),
                     SEL, loc)
        self.assertTrue(r["ok"], r)
        # No trailing tab: the rest of the line is the name.
        no_tab = spaced.replace("\t", "")
        self.assertEqual(ap.patch_paths(no_tab), ["docs/my file.yml"])
        # A timestamp after the tab is not part of the name.
        stamped = spaced.replace("\t\n", "\t2026-01-01 00:00\n")
        self.assertEqual(ap.patch_paths(stamped), ["docs/my file.yml"])
        # A quoted, escaped name with a space decodes to the git name.
        quoted = ('diff --git "a/docs/my\\tfile.yml" "b/docs/my\\tfile.yml"\n'
                  '--- "a/docs/my\\tfile.yml"\n+++ "b/docs/my\\tfile.yml"\n'
                  "@@ -1 +1 @@\n-a\n+b\n")
        self.assertIn("docs/my\tfile.yml", ap.patch_paths(quoted))
        mixed = ('diff --git "a/docs/my\\tfile.yml" b/docs/my file.yml\n')
        self.assertIn("docs/my\tfile.yml", ap.patch_paths(mixed))
        self.assertIn("docs/my file.yml", ap.patch_paths(mixed))
        # A spaced path outside the location is still refused.
        other = spaced.replace("docs/my file.yml", "docs/other file.yml")
        r = ap.check(prop(kind="remediation", entry_id=None, patch=other),
                     SEL, loc)
        self.assertEqual((r["ok"], r["detail"]),
                         (False, "patch outside the class location"))
        # An ambiguous header (a rename with spaces) is read every way.
        amb = "diff --git a/my x b/your y\n"
        self.assertTrue({"my", "my x", "your y"} <= set(ap.patch_paths(amb)))


class Text(unittest.TestCase):
    CLS = {"class_key": "abcd", "fingerprint": "ef01", "rule_id": "r/x",
           "location": {"file": "f.yml", "job": "j", "step": None}}

    def test_body_has_marker_and_no_number(self):
        b = ap.body(self.CLS, {"summary": "fix it", "kind": "register_entry"})
        self.assertIn("<!-- alert-class: abcd fingerprint: ef01 -->", b)

    @staticmethod
    def fenced_region(body, needle):
        """(fence, inner lines) of the code block holding `needle`, asserting
        no inner line could close it (CommonMark: a closing fence is a line
        of at least as many backticks, up to three spaces of indent)."""
        lines = body.split("\n")
        for i, line in enumerate(lines):
            m = re.match(r"^(`{3,})text$", line)
            if not m:
                continue
            fence = m.group(1)
            j = lines.index(fence, i + 1)
            inner = lines[i + 1:j]
            for ln in inner:
                closer = re.match(r"^ {0,3}(`+)\s*$", ln)
                assert not (closer and len(closer.group(1)) >= len(fence)), ln
            if needle in "\n".join(inner):
                return fence, inner
        return None, None

    def test_summary_is_inert(self):
        # T-MF65/66: a hostile summary renders inside a code block it cannot
        # close, so no mention, link, HTML or markdown in it is live.
        hostile = ("@someone see [x](https://example.invalid) <img src=x>\n"
                   "```\n@after-fence ```` [y](https://example.invalid)\n"
                   "   `````\n<b>bold</b>")
        b = ap.body(self.CLS, {"summary": hostile, "kind": "remediation"})
        fence, inner = self.fenced_region(b, "@someone")
        self.assertIsNotNone(fence)
        self.assertGreater(len(fence), 5)
        self.assertEqual("\n".join(inner), hostile)
        # Nothing hostile appears outside the block.
        outside = b.replace("\n".join([fence + "text"] + inner + [fence]), "")
        for bad in ("@", "](", "<img", "<b>", "@after-fence"):
            self.assertNotIn(bad, outside, bad)
        # An ordinary summary is still readable, in a plain three-backtick
        # block, ahead of the rule and location.
        b = ap.body(self.CLS, {"summary": "pin the action to a SHA",
                               "kind": "remediation"})
        self.assertIn("```text\npin the action to a SHA\n```\n", b)
        self.assertLess(b.index("pin the action"), b.index("- rule:"))

    def test_body_with_number_raises(self):
        with self.assertRaises(ap.AlertNumberError):
            ap.body(self.CLS, {"summary": "alerts/7", "kind": "x"})

    def test_title(self):
        self.assertEqual(ap.title("r/x", "f.yml"),
                         "Alert proposal: r/x in f.yml")

    def test_null_file_renders_no_none_or_null(self):
        # T-MF55/56: a class with no file renders a deliberate omission in
        # the title, the body and the agent matrix.
        cls = {"class_key": "abcd", "fingerprint": "ef01", "rule_id": "r/x",
               "location": {"file": None, "job": None, "step": None}}
        t = ap.title("r/x", None)
        b = ap.body(cls, {"summary": "fix it", "kind": "register_entry"})
        self.assertEqual(t, "Alert proposal: r/x")
        self.assertIn("- file: `(none)`", b)
        for text in (t, b, self.matrix(cls)):
            self.assertNotIn("None", text)
            self.assertNotIn("null", text)
        b = ap.body(self.CLS, {"summary": "fix it", "kind": "register_entry"})
        self.assertIn("- file: `f.yml`", b)
        self.assertIn('"file":"f.yml"', self.matrix(self.CLS))

    @staticmethod
    def matrix(cls):
        """The agent matrix the workflow's own jq program builds."""
        import json
        import re
        import subprocess
        wf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                          "workflows", "propose-alert-resolutions.yml")
        with open(wf) as fh:
            prog = re.search(r"jq -c '([^']*)' \"\$SELECTION\"",
                             fh.read()).group(1)
        sel = dict(cls, message="m")
        return subprocess.run(["jq", "-c", prog], input=json.dumps(
            {"selected": [sel]}), text=True, capture_output=True,
            check=True).stdout

    def test_p1_strips_exactly_the_first_component(self):
        # T-MF53/54: git -p1 drops the first component whatever it is.
        def hdr(old, new):
            return "--- {0}\n+++ {1}\n@@ -1 +1 @@\n-a\n+b\n".format(old, new)
        self.assertEqual(ap.patch_paths(hdr(".github/x", ".github/x")),
                         ["x"])
        self.assertEqual(ap.patch_paths(hdr("a/b/file", "b/b/file")),
                         ["b/file"])
        self.assertEqual(ap._norm("/dev/null"), ["/dev/null"])
        self.assertEqual(ap.patch_paths(hdr("/dev/null", "b/new.py")),
                         ["new.py"])
        # An unprefixed register path is NOT the register git writes, so a
        # register_entry patch spelled that way is refused.
        reg = ap.REGISTER_PATH
        r = ap.check(prop(patch=hdr(reg, reg)), SEL, LOC)
        self.assertEqual(r["settle"], "shape")
        # Matches what git apply itself reports.
        import subprocess
        import tempfile
        for patch in (hdr(".github/x", ".github/x"),
                      hdr("a/b/file", "b/b/file"),
                      diff(ap.REGISTER_PATH)):
            with tempfile.TemporaryDirectory() as d:
                out = subprocess.run(
                    ["git", "apply", "--numstat", "-"], input=patch,
                    text=True, capture_output=True, cwd=d, check=True,
                    env={"PATH": os.environ.get("PATH", os.defpath),
                         "GIT_CEILING_DIRECTORIES": os.path.dirname(d)})
            git_paths = sorted(ln.split("\t")[2]
                               for ln in out.stdout.splitlines())
            self.assertEqual(ap.patch_paths(patch), git_paths, patch)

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
