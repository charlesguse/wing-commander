#!/usr/bin/env python3
"""Tests for wc_alert_location.py's step reader (spec 150, T-MF80/T-MF81):
a step's `name:` and `id:` are read at the step mapping's real key column,
worked out from its `- ` item line."""
from __future__ import annotations

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wc_alert_location as loc  # noqa: E402


def _wf(steps):
    return ("on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n"
            "    steps:\n" + steps)


class StepIdent(unittest.TestCase):
    def test_wide_dash_spacing_resolves(self):
        # T-MF81 (i): `-   name: x` and `-    id: y` put the keys at a
        # column other than item indent + 2.
        steps = loc.job_steps(_wf(
            "      -   name: x\n          run: echo a\n"
            "      -    id: y\n           run: echo b\n"
            "      -   uses: actions/checkout@v7\n"
            "          name: late\n          id: z\n"), "build")
        self.assertEqual([(s["name"], s["id"]) for s in steps],
                         [("x", None), (None, "y"), ("late", "z")])
        text = _wf("      -   name: x\n          run: |\n"
                   "            echo a\n")
        self.assertEqual(loc.resolve(text, 8),
                         {"job": "build", "step": "x"})

    def test_nested_keys_are_not_the_steps(self):
        # T-MF81 (ii): `name:`/`id:` deeper than the key column (inside
        # `with:`, `env:` or a list) are never taken for the step's.
        for steps in (
                "      -   uses: actions/checkout@v7\n          with:\n"
                "            name: inner\n            id: inner-id\n",
                "      - uses: actions/checkout@v7\n        with:\n"
                "          name: inner\n          id: inner-id\n",
                "      -   run: echo\n          env:\n"
                "              name: inner\n",
                "      - uses: x/y@v1\n        with:\n        - name: inner\n"):
            got = loc.job_steps(_wf(steps), "build")
            self.assertEqual([(s["name"], s["id"]) for s in got],
                             [(None, None)], steps)

    def test_ordinary_steps_unchanged(self):
        steps = loc.job_steps(_wf(
            "      - name: one\n        id: a\n        run: echo\n"
            "      - id: b\n        name: \"two\"  # note\n"), "build")
        self.assertEqual([(s["name"], s["id"]) for s in steps],
                         [("one", "a"), ("two", "b")])

    def test_a_dash_alone_on_its_line_starts_a_step(self):
        # Its alert must never match the entry of the step above it.
        text = _wf("      - name: one\n        run: echo a\n"
                   "      -\n        name: two\n        run: echo b\n"
                   "      -\n        # note\n        run: echo c\n")
        lines = text.splitlines()
        for needle, want in (("echo a", "one"), ("echo b", "two"),
                             ("echo c", None)):
            at = lines.index(f"        run: {needle}") + 1
            self.assertEqual(loc.resolve(text, at),
                             {"job": "build", "step": want}, needle)
        self.assertEqual([s["name"] for s in loc.job_steps(text, "build")],
                         ["one", "two", None])

    def test_a_long_run_of_spaces_in_a_name_is_read_in_linear_time(self):
        # A pull request's author chooses this text. The old patterns took
        # about 9 s here and grew with the square of the length, so under
        # 1 MB outlasted the dismissal's job and left every alert open.
        gap = " " * 60000
        for key in ("name", "id"):
            text = _wf(f"      - {key}: a{gap}b   \n        run: echo\n")
            start = time.monotonic()
            got = loc.resolve(text, 7)
            self.assertLess(time.monotonic() - start, 2, key)
            self.assertEqual(got, {"job": "build", "step": f"a{gap}b"})

    def test_many_alerts_in_one_file_do_not_rescan_it_each_time(self):
        # Each of a pull request's alerts is looked up once per entry of
        # its rule. Reading the whole file again every time took 19 s for
        # 2,000 alerts on a 400 KB file and two entries, and grew with the
        # square, so an author's file could outlast the dismissal's job.
        n = 5000
        text = _wf("".join(f"      - name: s{i}\n        uses: ./x\n"
                           for i in range(n)))
        start = time.monotonic()
        got = [loc.resolve(text, 7 + 2 * i)["step"] for i in range(n)]
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(got, [f"s{i}" for i in range(n)])

    def test_a_job_key_the_scan_cannot_read_ends_the_job_above(self):
        # A job-only entry for `build` must never match the quoted job.
        text = _wf("      - name: one\n        run: echo a\n"
                   "  \"evil\":\n    steps:\n"
                   "      - name: two\n        run: echo b\n"
                   "  after:\n    steps:\n"
                   "      - name: three\n        run: echo c\n")
        lines = text.splitlines()
        for needle, want in (("echo a", ("build", "one")),
                             ("echo b", (None, None)),
                             ("echo c", ("after", "three"))):
            got = loc.resolve(text, lines.index(f"        run: {needle}") + 1)
            self.assertEqual((got["job"], got["step"]), want, needle)


class ReusableCall(unittest.TestCase):
    def test_matrix_steps_key_is_not_a_step_list(self):
        text = ("on: push\njobs:\n  call:\n    uses: ./.github/workflows/x.yml\n"
                "    strategy:\n      matrix:\n        steps:\n"
                "          - a\n          - b\n")
        self.assertIsNone(loc.job_steps(text, "call"))


class JobKeysAfterSteps(unittest.TestCase):
    # T-MF141: a job-level key written after `steps:` is the job's.
    TEXT = ("on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - name: first\n        run: echo a\n"
            "      - name: last\n        run: |\n          echo b\n"
            "    outputs:\n      x: ${{ steps.last.outputs.x }}\n"
            "    env:\n      Y: z\n")

    def _line(self, needle):
        return self.TEXT.splitlines().index(needle) + 1

    def test_outputs_and_env_after_steps_are_job_level(self):
        for needle in ("    outputs:", "      x: ${{ steps.last.outputs.x }}",
                       "    env:", "      Y: z"):
            got = loc.resolve(self.TEXT, self._line(needle))
            self.assertEqual(got, {"job": "build", "step": None}, needle)
            self.assertFalse(loc.match(
                {"file": "w.yml", "job": "build", "step": "last"},
                dict(got, file="w.yml")), needle)

    def test_last_step_still_resolves(self):
        for needle in ("      - name: last", "          echo b"):
            self.assertEqual(loc.resolve(self.TEXT, self._line(needle)),
                             {"job": "build", "step": "last"}, needle)


if __name__ == "__main__":
    unittest.main()
