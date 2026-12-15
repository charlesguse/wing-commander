#!/usr/bin/env python3
"""Tests for wc_alert_location.py's step reader (spec 150, T-MF80/T-MF81):
a step's `name:` and `id:` are read at the step mapping's real key column,
worked out from its `- ` item line."""
from __future__ import annotations

import os
import sys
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


if __name__ == "__main__":
    unittest.main()
