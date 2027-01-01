#!/usr/bin/env python3
"""Tests for the register preconditions under .github/scripts/preconditions/
(spec 150, T013-T016): each passes on a good tree and fails on its fixture."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "preconditions"))
import expression_is_generated as expr  # noqa: E402
import no_actions_cache as cache  # noqa: E402
import ref_written_by_maintainers as refs  # noqa: E402
import step_after_recheckout as after  # noqa: E402
import step_before_agent as order  # noqa: E402

FIX = HERE / "fixtures" / "alert-location"
REPO = HERE.parents[1]


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


UNPROVEN = 3


class KeyColumn(unittest.TestCase):
    def test_shared_key_column(self):
        # T-MF83: the one _key_column, in _workflow.py, used by both
        # preconditions that read a step's keys.
        import _workflow
        for line, want in (("      - uses: x", 8), ("      -   name: x", 10),
                           ("        with:", 8), ("-\tid: y", 2),
                           ("name: x", 0), ("    -", 5)):
            self.assertEqual(_workflow._key_column(line), want, line)
        self.assertIs(cache._key_column, _workflow._key_column)
        self.assertIs(order._key_column, _workflow._key_column)

    def test_key_lines_dash_with_only_a_comment(self):
        # a dash with only a comment: the keys sit on the next lines, so a
        # deeper `run` under `env:` is not the step's own script
        import _workflow
        step = ["      -   # c", "        env:", "          run: evil",
                "        run: real"]
        self.assertEqual(_workflow.key_lines(step, "run"), ["real"])


class UsesValue(unittest.TestCase):
    def test_hash_inside_quotes_is_content(self):
        import _workflow
        for raw, want in (
                ('"./.github/actions/ok #/../../agent"',
                 "./.github/actions/ok #/../../agent"),
                ("'./a #/b' # note", "./a #/b"),
                ('"./a" # note', "./a"),
                ("./a # note", "./a"),
                ("./a", "./a")):
            self.assertEqual(_workflow._uses_value(raw), want, raw)

    def test_step_before_agent_key_keeps_quoted_hash(self):
        import step_before_agent as sba
        self.assertEqual(
            sba._uses('- uses: "./.github/actions/ok #/../../agent" # n\n'),
            '"./.github/actions/ok #/../../agent"')
        self.assertEqual(sba._uses("- uses: ./a # n\n"), "./a")
        self.assertEqual(
            sba._with_value(["- uses: x", "  with:", "    k: 'a #b' # c"],
                            "k"), "'a #b'")


class NoActionsCache(unittest.TestCase):
    def test_this_repository_passes(self):
        # This repository's docker actions, setup-uv steps with caching off,
        # reusable workflow calls and `.wc-pristine-repo/` composites are
        # all proven not to cache, so the whole tree passes.
        self.assertEqual(cache.main(["--root", str(REPO)]), 0)
        self.assertEqual(cache.UNPROVEN_EXIT, UNPROVEN)

    def test_pristine_checkout_composite_is_resolved(self):
        root = self._root(
            "on: workflow_dispatch\njobs:\n  run:\n"
            "    runs-on: ubuntu-latest\n    steps:\n"
            "      - uses: ./.wc-pristine-repo/.github/actions/ok\n")
        self._composite(root, "ok", "    - run: echo hi\n      shell: bash\n")
        self.assertEqual(cache.main(["--root", root]), 0)
        self._composite(root, "ok",
                        "    - uses: actions/cache@v4\n      with:\n"
                        "        path: x\n        key: k\n")
        self.assertEqual(cache.main(["--root", root]), 1)

    def _two_workflows(self, callee):
        root = self._root(
            "on: workflow_dispatch\njobs:\n  call:\n"
            "    uses: ./.github/workflows/callee.yml\n")
        if callee is not None:
            (Path(root) / ".github" / "workflows" / "callee.yml").write_text(
                callee, encoding="utf-8")
        return root

    def test_local_reusable_workflow_is_resolved(self):
        def verdict(callee):
            return cache.main(["--root", self._two_workflows(callee)])
        clean = ("on: workflow_call\njobs:\n  run:\n"
                 "    runs-on: ubuntu-latest\n    steps:\n"
                 "      - uses: actions/checkout@v7\n")
        self.assertEqual(verdict(clean), 0)
        self.assertEqual(verdict(clean + "      - uses: actions/cache@v4\n"), 1)
        self.assertEqual(verdict(clean + "      - uses: someone/thing@v1\n"),
                         UNPROVEN)
        # a missing callee, and a workflow that calls itself
        self.assertEqual(verdict(None), UNPROVEN)
        self.assertEqual(verdict("on: workflow_call\njobs:\n  again:\n"
                                 "    uses: ./.github/workflows/callee.yml\n"),
                         UNPROVEN)
        # a path that escapes .github/workflows is not a local workflow
        self.assertEqual(cache.main(["--root", self._root(
            "on: workflow_dispatch\njobs:\n  call:\n"
            "    uses: ./.github/workflows/../../x.yml\n")]), UNPROVEN)

    def test_docker_actions(self):
        self.assertEqual(self._tree(
            "      - uses: docker/login-action@v4\n        with:\n"
            "          registry: ghcr.io\n"
            "      - uses: docker/build-push-action@v7\n        with:\n"
            "          push: true\n"), 0)
        self.assertEqual(self._tree(
            "      - uses: docker/build-push-action@v7\n        with:\n"
            "          cache-from: type=registry,ref=x\n"), UNPROVEN)
        self.assertEqual(self._tree(
            "      - uses: docker/build-push-action@v7\n        with:\n"
            "          cache-to: type=gha,mode=max\n"), 1)
        # a cache input in a flow mapping, with a value this scan cannot
        # read, is still seen: unproven, never a pass
        self.assertEqual(self._tree(
            "      - uses: docker/build-push-action@v7\n"
            "        with: {push: true, cache-to: \"${{ vars.C }}\"}\n"),
            UNPROVEN)

    def test_allowlist_only_passes(self):
        # T-MF67/70: only allowlisted actions and no cache input: pass.
        self.assertEqual(self._tree(
            "      - uses: actions/checkout@v7\n"
            "        with:\n          persist-credentials: false\n"
            "      - name: Up\n        uses: 'actions/upload-artifact@v7'\n"
            "      - uses: actions/download-artifact@v8  # pinned\n"
            "      - uses: actions/setup-python@v6\n"
            "      - run: echo uses-nothing\n"), 0)

    def test_allowlisted_action_with_cache_input_does_not_pass(self):
        # T-MF67/70: a cache or *-cache input on an allowlisted action.
        for key, value, want in (("cache", "pip", 1),
                                 ("package-manager-cache", "true", 1),
                                 ("cache", "false", UNPROVEN),
                                 ("no-cache", "true", UNPROVEN)):
            got = self._tree(
                "      - uses: actions/setup-python@v6\n        with:\n"
                "          {0}: {1}\n".format(key, value))
            self.assertEqual(got, want, (key, value))
            self.assertNotEqual(got, 0)

    def test_unknown_action_is_unproven(self):
        # T-MF67/70: any action off the allowlist is unproven, whatever it
        # is: third-party, local, docker, a reusable workflow, a lookalike.
        for uses in ("some-org/some-action@v1", "./.github/actions/x",
                     "docker://alpine:3", "actions/github-script@v8",
                     "actions/checkout-evil@v1", "evil/actions/checkout@v1",
                     "actions/checkout", "${{ inputs.action }}",
                     "anthropics/claude-code@v1"):
            self.assertEqual(self._tree(
                "      - uses: actions/checkout@v7\n"
                "      - uses: {0}\n".format(uses)), UNPROVEN, uses)
        tmp = self._root(
            "on: workflow_dispatch\njobs:\n  call:\n"
            "    uses: ./.github/workflows/other.yml\n")
        self.assertEqual(cache.main(["--root", tmp]), UNPROVEN)

    def test_uses_key_in_any_form_is_seen(self):
        # A step written as a flow mapping, an explicit key or a tagged or
        # anchored key still names an action: unproven, never a pass.
        for step in ("      - {uses: astral-sh/setup-uv@v6}\n",
                     "      - {name: a, uses: some-org/x@v1}\n",
                     "      - {\"uses\": some-org/x@v1}\n",
                     "      - ? uses\n        : some-org/x@v1\n",
                     "      - !!str uses: some-org/x@v1\n",
                     "      - &k uses: some-org/x@v1\n",
                     # an alias key, whose anchor names `uses`, plain or
                     # explicit
                     "      - name: &k uses\n        run: echo\n"
                     "      - *k : some-org/x@v1\n",
                     "      - name: &k uses\n        run: echo\n"
                     "      - ? *k\n        : some-org/x@v1\n",
                     "      - name: x\n        with: {a: &k uses}\n"
                     "      - {*k : some-org/x@v1}\n"):
            self.assertEqual(self._tree(
                "      - uses: actions/checkout@v7\n" + step), UNPROVEN,
                step)
        # a flow sequence's single-pair mapping: `steps: [uses: ...]`
        self.assertEqual(cache.main(["--root", self._root(
            "on: workflow_dispatch\njobs:\n  run:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps: [uses: some-org/x@v1]\n")]), UNPROVEN)

    def test_unread_spelling_is_unproven(self):
        # One fail-closed rule (_unread): a line the scan cannot positively
        # read may hide a `uses` or cache key, or an off value, in a form
        # no pattern lists. Each case below passed (exit 0) before it.
        for step in (
                # a cache key in a flow mapping on an allowlisted action
                "      - uses: actions/setup-python@v5\n"
                "        with: {python-version: '3.12', cache: pip}\n",
                # escaped, tagged and explicit keys
                "      - \"u\\x73es\": some-org/x@v1\n",
                "      - \"\\u0075ses\": some-org/x@v1\n",
                "      - uses: actions/setup-python@v5\n        with:\n"
                "          \"c\\x61che\": pip\n",
                "      - uses: actions/setup-python@v5\n        with:\n"
                "          !!str cache: pip\n",
                "      - uses: actions/setup-python@v5\n        with:\n"
                "          ? cache\n          : pip\n",
                "      - ? \"us\\\n          es\"\n        : some-org/x@v1\n",
                # a quoted value running on past a line that reads like
                # the off input: YAML folds it into `version`
                "      - uses: astral-sh/setup-uv@v6\n        with:\n"
                "          version: 'a\n          enable-cache: false\n"
                "          '\n",
                "      - uses: astral-sh/setup-uv@v6\n        with:\n"
                "          version: \"a\n          enable-cache: false\n"
                "          \"\n"):
            self.assertEqual(self._tree(
                "      - uses: actions/checkout@v7\n" + step), UNPROVEN,
                step)
        # what the scan does read still passes: plain and quoted scalars,
        # `{}`, a flow sequence of scalars, an expression, a block scalar
        # whose text looks like a flow mapping
        self.assertEqual(self._tree(
            "      - uses: actions/checkout@v7 # pinned\n"
            "        with:\n          ref: 'a: b'\n"
            "          path: \"x\\ty\"\n"
            "        if: ${{ github.event_name == 'push' }}\n"
            "        env: {}\n"
            "      - uses: astral-sh/setup-uv@v6\n"
            "        with:\n          enable-cache: false\n"
            "          python-version: [3.12, '3.13']\n"
            "      - run: |\n          echo {a: b}\n"
            "          echo ? cache\n"
            "      - |\n        text\n"), 0)

    def test_scalar_the_off_input_only_looks_like_is_unproven(self):
        # The off input's line reads as the off value, but YAML gives the
        # action something else, so setup-uv caches: never a pass.
        for name, inputs in (
                ("value folded over two lines",
                 "          enable-cache: false\n            x\n"),
                ("folded past a blank line",
                 "          enable-cache: false\n\n            x\n"),
                ("no space after the colon", "          enable-cache:false\n"),
                ("a quote on one side of the key",
                 "          enable-cache': false\n"),
                ("no-break space before the key",
                 "          \u00a0enable-cache: false\n"),
                ("no-break space before the #",
                 "          enable-cache: false\u00a0# x\n")):
            self.assertEqual(self._tree(
                "      - uses: astral-sh/setup-uv@v6\n        with:\n"
                + inputs), UNPROVEN, name)
        # a deeper line continues the value whatever it looks like: a list
        # item, a document marker, a comment behind a no-break space
        for more in ("- x", "- 'x'", "- # x", "---", "...", "\u00a0#x"):
            for gap in ("", "\n"):
                self.assertEqual(self._tree(
                    "      - uses: astral-sh/setup-uv@v6\n        with:\n"
                    "          enable-cache: false\n" + gap +
                    "            " + more + "\n"), UNPROVEN, repr(more))
        # a real comment there, or a list under an empty key, is still read
        self.assertEqual(self._tree(
            "      - uses: astral-sh/setup-uv@v6\n        with:\n"
            "          enable-cache: false\n            # x\n"
            "      - uses: actions/checkout@v7\n        env:\n"
            "          - x\n"), 0)
        # a break only some readers honour, inside a block scalar
        for brk in ("\u2028", "\x85", "\x0c"):
            self.assertNotEqual(self._tree(
                "      - uses: astral-sh/setup-uv@v6\n        with:\n"
                "          version: |\n            x" + brk +
                "          enable-cache: false\n"), 0, repr(brk))

    def test_inputs_from_an_expression_are_unproven(self):
        # An expression for the whole `with:` map, or as a key in it, can
        # set `cache: pip` or `enable-cache: true` with no line showing it.
        expr = "${{ fromJSON(inputs.with) }}"
        python = "      - uses: actions/setup-python@v5\n"
        uv = ("      - uses: astral-sh/setup-uv@v6\n        with:\n"
              "          enable-cache: false\n")
        for step in (python + "        with: " + expr + "\n",
                     python + "        with: '" + expr + "'\n",
                     python + "        \"with\": " + expr + "\n",
                     python + "        with: >-\n          " + expr + "\n",
                     "      - with: " + expr + "\n"
                     "        uses: actions/setup-python@v5\n",
                     python + "        with:\n"
                     "          \"${{ insert }}\": " + expr + "\n",
                     python + "        with:\n"
                     "          '${{ inputs.key }}': pip\n",
                     python + "        with:\n"
                     "          \"ca${{ 'a:b' && 'che' }}\": pip\n",
                     uv + "          \"${{ insert }}\": " + expr + "\n"):
            self.assertEqual(self._tree(step), UNPROVEN, step)
        for value in ("{}", "{ }  # none", " # none"):
            self.assertEqual(self._tree(
                python + "        with: " + value + "\n"), 0, value)
        self.assertEqual(self._tree(
            python + "        with:\n          python-version: "
            "${{ matrix.python }}\n"), 0)

    def test_document_and_list_markers_are_unproven(self):
        # JSON after a document marker, and a nested or lone list marker,
        # put a key where no pattern looks.
        self.assertEqual(cache.main(["--root", self._root(
            '--- {"on":"push","jobs":{"run":{"steps":'
            '[{"\\u0075ses":"some-org/x@v1"}]}}}\n')]), UNPROVEN)
        for step in ("      - - uses: some-org/x@v1\n",
                     "      - - cache: pip\n",
                     "      -\n        uses: some-org/x@v1\n"):
            self.assertEqual(self._tree(step), UNPROVEN, step)

    def test_off_input_is_not_proof_for_setup_bun(self):
        # setup-bun v1.1.x caches and does not declare `no-cache`, so the
        # input does nothing there: not a hit, but never a pass.
        self.assertEqual(self._tree(
            "      - uses: oven-sh/setup-bun@v1.1.0\n        with:\n"
            "          no-cache: true\n"), UNPROVEN)

    def test_job_whose_steps_cannot_be_read_is_unproven(self):
        # --job reads steps through job_steps(), which finds only a block
        # list under a plain `steps:`: any other spelling is unproven,
        # never an empty job that passes.
        head = ("on: workflow_dispatch\njobs:\n  run:\n"
                "    runs-on: ubuntu-latest\n")
        for body, want in (
                ("    steps:\n      - uses: actions/checkout@v7\n", 0),
                ("    steps: [{uses: some-org/x@v1}]\n", UNPROVEN),
                ("    steps: *s\n", UNPROVEN),
                ("    steps:\n      -\n        uses: some-org/x@v1\n",
                 UNPROVEN),
                ("    strategy:\n      matrix:\n        steps:\n"
                 "          - a\n"
                 "    \"steps\":\n      - uses: some-org/x@v1\n",
                 UNPROVEN)):
            root = self._root(head + body)
            self.assertEqual(cache.main(
                ["--root", root, "--workflow", ".github/workflows/w.yml",
                 "--job", "run"]), want, body)

    def test_caching_found_beats_unproven(self):
        # A definite cache hit is a fail even beside an unknown action.
        self.assertEqual(self._tree(
            "      - uses: some-org/x@v1\n"
            "      - uses: actions/cache@v4\n"), 1)

    def test_fails_on_fixture(self):
        self.assertEqual(cache.main(["--root", str(FIX / "cache-root")]), 1)

    def test_unreadable_root_is_unevaluable(self):
        self.assertEqual(cache.main(["--root", str(FIX / "missing")]), 2)

    def test_setup_action_cache_input_fails(self):
        # T-MF22: actions/setup-python with `cache: pip` saves an Actions
        # cache without naming actions/cache.
        self.assertEqual(cache.main(["--root", str(FIX / "cache-setup-root")]),
                         1)

    def test_cache_keys_fail_closed(self):
        for line in ("          cache: pip", "          cache: ''",
                     "          cache-dependency-path: req.txt",
                     "      - cache: npm",
                     "          enable-cache: true",
                     "          enable-cache: auto"):
            self.assertTrue(cache._hit(line), line)
        for line in ("          enable-cache: false",
                     "          enable-cache: 'false'  # off",
                     "          cached: 1", "          no-cache: true"):
            self.assertFalse(cache._hit(line), line)

    def test_setup_uv_enable_cache_fails(self):
        self.assertEqual(cache.main(["--root", str(FIX / "cache-uv-root")]), 1)

    def _root(self, text):
        import tempfile
        tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, tmp)
        wf = Path(tmp) / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "w.yml").write_text(text, encoding="utf-8")
        return tmp

    def _tree(self, steps):
        return cache.main(["--root", self._root(
            "on: workflow_dispatch\njobs:\n  run:\n"
            "    runs-on: ubuntu-latest\n    steps:\n" + steps)])

    def _composite(self, root, name, steps, head="runs:\n  using: composite\n"
                   "  steps:\n"):
        d = Path(root) / ".github" / "actions" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "action.yml").write_text("name: x\n" + head + steps,
                                      encoding="utf-8")

    def _job_root(self, steps):
        return self._root("on: workflow_dispatch\njobs:\n  run:\n"
                          "    runs-on: ubuntu-latest\n    steps:\n" + steps)

    def test_readable_composite_of_allowlisted_steps_passes(self):
        # T-MF72/75 (i): a local composite whose steps are allowlisted.
        for prefix in ("./", "./.wing-commander-pipeline/"):
            tmp = self._job_root("      - uses: actions/checkout@v7\n"
                                 "      - uses: {0}.github/actions/ok\n"
                                 .format(prefix))
            self._composite(tmp, "ok", "    - uses: actions/checkout@v7\n"
                            "    - shell: bash\n      run: echo hi\n")
            self.assertEqual(cache.main(["--root", tmp]), 0, prefix)
            self.assertEqual(cache.main(["--root", tmp, "--workflow",
                                         ".github/workflows/w.yml",
                                         "--job", "run"]), 0, prefix)

    def test_composite_with_caching_or_unknown_step_does_not_pass(self):
        # T-MF72/75 (ii): judged in the job alone, not just as its own file.
        for step, want in (("    - uses: actions/cache@v4\n", 1),
                           ("    - uses: actions/setup-go@v5\n", 1),
                           ("    - uses: some-org/x@v1\n", UNPROVEN),
                           ("    - uses: actions/setup-python@v6\n"
                            "      with:\n        cache: 'false'\n",
                            UNPROVEN)):
            tmp = self._job_root("      - uses: ./.github/actions/c\n")
            self._composite(tmp, "c", step)
            self.assertEqual(cache.main(["--root", tmp, "--workflow",
                                         ".github/workflows/w.yml",
                                         "--job", "run"]), want, step)
            self.assertEqual(cache.composite_verdict(
                tmp, "./.github/actions/c"), want, step)

    def test_unreadable_composite_is_unproven(self):
        # T-MF72/75 (iii): missing, unparsable, not composite, outside
        # .github/actions, or self-including: unproven, never a pass.
        tmp = self._job_root("      - uses: ./.github/actions/c\n")
        self.assertEqual(cache.composite_verdict(tmp, "./.github/actions/c"),
                         UNPROVEN)
        self._composite(tmp, "c", "", head="runs: [\n")
        self.assertEqual(cache.composite_verdict(tmp, "./.github/actions/c"),
                         UNPROVEN)
        self._composite(tmp, "c", "", head="runs:\n  using: node20\n"
                        "  main: index.js\n")
        self.assertEqual(cache.composite_verdict(tmp, "./.github/actions/c"),
                         UNPROVEN)
        self._composite(tmp, "c", "    - uses: ./.github/actions/c\n")
        self.assertEqual(cache.composite_verdict(tmp, "./.github/actions/c"),
                         UNPROVEN)
        for bad in ("./.github/actions/../workflows",
                    "./.github/workflows/other.yml", "./elsewhere"):
            self.assertEqual(cache.composite_verdict(tmp, bad), UNPROVEN, bad)
        self.assertEqual(cache.main(["--root", tmp, "--workflow",
                                     ".github/workflows/w.yml",
                                     "--job", "nope"]), 2)

    def test_nested_composites_are_resolved(self):
        # T-MF72/75 (iv): the outer composite's verdict is its inner one's.
        for inner, want in (("    - uses: actions/checkout@v7\n", 0),
                            ("    - uses: actions/cache/save@v4\n", 1),
                            ("    - uses: some-org/x@v1\n", UNPROVEN)):
            tmp = self._job_root("      - uses: ./.github/actions/outer\n")
            self._composite(tmp, "outer",
                            "    - uses: ./.wing-commander-pipeline/"
                            ".github/actions/inner\n")
            self._composite(tmp, "inner", inner)
            self.assertEqual(cache.main(["--root", tmp, "--workflow",
                                         ".github/workflows/w.yml",
                                         "--job", "run"]), want, inner)

    def test_non_allowlisted_third_party_stays_unproven(self):
        # T-MF73/74/75 (v): the new allowlist entries pass; their owners and
        # lookalikes do not.
        for uses in ("anthropics/claude-code-action@v1",
                     "actions/create-github-app-token@v3",
                     "aws-actions/configure-aws-credentials@abc123"):
            self.assertEqual(self._tree("      - uses: {0}\n".format(uses)),
                             0, uses)
        for uses in ("anthropics/other-action@v1",
                     "anthropics/claude-code-action-evil@v1",
                     "aws-actions/amazon-ecr-login@v2",
                     "docker/setup-buildx-action@v3"):
            self.assertEqual(self._tree("      - uses: {0}\n".format(uses)),
                             UNPROVEN, uses)

    def test_passes_on_a_real_agent_job(self):
        # T-MF75 (vi): this repository's alert-proposal agent job, with its
        # local composites resolved, is proven free of caching.
        self.assertEqual(cache.main([
            "--root", str(REPO),
            "--workflow", ".github/workflows/propose-alert-resolutions.yml",
            "--job", "agent"]), 0)

    def test_default_caching_setup_action_fails(self):
        # T-MF36: setup-go and setup-node cache with no cache input at all.
        for action in ("actions/setup-go@v5", "actions/setup-node@v5",
                       "astral-sh/setup-uv@v6", "oven-sh/setup-bun@v2"):
            self.assertEqual(self._tree(
                "      - uses: {0}\n".format(action)), 1, action)
            self.assertEqual(self._tree(
                "      - name: Set up\n        uses: {0}\n"
                "        with:\n          version: 1\n".format(action)),
                1, action)

    def test_default_caching_setup_action_disabled_passes(self):
        # T-MF36: the same steps with caching explicitly off are not hits,
        # and the literal off value proves the step does not cache: pass
        # (setup-bun apart: test_off_input_is_not_proof_for_setup_bun).
        for action, key, off in (
                ("actions/setup-go@v5", "cache", "false"),
                ("actions/setup-node@v5", "package-manager-cache", "false"),
                ("astral-sh/setup-uv@v6", "enable-cache", "'false'")):
            self.assertEqual(self._tree(
                "      - name: Set up\n        uses: {0}\n        with:\n"
                "          {1}: {2}  # off\n".format(action, key, off)),
                0, action)
        # a quoted value carrying ` #`, or `#` with no space before it, is
        # a string other than the off value, never a comment: a hit
        for action, key, value in (
                ("oven-sh/setup-bun@v2", "no-cache", '"true # keep"'),
                ("oven-sh/setup-bun@v2", "no-cache", "true#x"),
                ("astral-sh/setup-uv@v6", "enable-cache", "'false # x'")):
            self.assertEqual(self._tree(
                "      - uses: {0}\n        with:\n"
                "          {1}: {2}\n".format(action, key, value)), 1, value)
        # an expression is not the literal off value: a hit
        self.assertEqual(self._tree(
            "      - uses: astral-sh/setup-uv@v6\n        with:\n"
            "          enable-cache: ${{ inputs.c }}\n"), 1)
        # the off key outside the step's own `with:` inputs (under `env:`,
        # or inside another input's block value) does not turn caching
        # off: the step caches by default, a hit, never a pass
        self.assertEqual(self._tree(
            "      - uses: astral-sh/setup-uv@v6\n        env:\n"
            "          enable-cache: false\n"), 1)
        self.assertEqual(self._tree(
            "      - uses: astral-sh/setup-uv@v6\n        with:\n"
            "          python-version: |\n"
            "            enable-cache: false\n"), 1)
        # `with:` written before `uses:` in the step still counts
        self.assertEqual(self._tree(
            "      - with:\n          enable-cache: false\n"
            "        uses: astral-sh/setup-uv@v6\n"), 0)
        # the off input on a step of another action proves nothing
        self.assertEqual(self._tree(
            "      - uses: someone/setup@v1\n        with:\n"
            "          enable-cache: false\n"), UNPROVEN)
        self.assertEqual(self._tree(
            "      - uses: actions/setup-python@v5\n"), 0)
        # off in another step does not cover this one
        self.assertEqual(self._tree(
            "      - uses: actions/setup-go@v5\n"
            "      - uses: actions/setup-go@v5\n        with:\n"
            "          cache: false\n"), 1)

    def test_star_cache_key_fails(self):
        # T-MF37: any `*-cache` key turning caching on is a hit.
        for line in ("          package-manager-cache: true",
                     "          package-manager-cache: ${{ inputs.c }}",
                     "          no-cache: false",
                     "          cache: true"):
            self.assertTrue(cache._hit(line), line)
        for line in ("          package-manager-cache: false",
                     "          cache: false", "          cache-hit: x"):
            self.assertFalse(cache._hit(line), line)
        self.assertEqual(self._tree(
            "      - uses: actions/setup-python@v5\n        with:\n"
            "          package-manager-cache: true\n"), 1)


class ReaderTime(unittest.TestCase):
    def test_long_flow_sequence_that_does_not_match_ends(self):
        # Spaces before each comma could be split between the item and the
        # gap after it, so a line that fails at its end took about 4**40
        # tries. That never ends, so the limit only stops a hang. A child
        # process, since a regex match cannot be interrupted from inside.
        import subprocess
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import _workflow\n"
                "bad = '      branches: [' + 'a   ,' * 40 + 'a   ]'\n"
                "print(sorted(_workflow.unread_lines([bad, bad + ' x'])))")
        out = subprocess.run(
            [sys.executable, "-c", code,
             str(Path(cache.__file__).resolve().parent)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "[2]", out.stderr)


def _yaml_doubts(text):
    """What PyYAML reads in `text` that a pass must not hold: a `uses` value
    off the allowlist and a `cache` or `*-cache` key, except a local `./`
    use and a DEFAULT_ON step with its off input set. None when the text is
    not valid YAML or repeats a key, which GitHub refuses to load."""
    import re
    import yaml

    out = []

    def walk(node, off=None):
        if isinstance(node, yaml.SequenceNode):
            for item in node.value:
                walk(item)
        if not isinstance(node, yaml.MappingNode):
            return
        keys = [k.value if isinstance(k, yaml.ScalarNode) else None
                for k, _ in node.value]
        if None in keys or len(set(keys)) != len(keys):
            raise yaml.YAMLError("key")
        step = dict(zip(keys, (v for _, v in node.value)))
        uses = step.get("uses")
        value = str(uses.value) if uses else ""
        rule = cache.DEFAULT_ON.get(value.split("@")[0].lower())
        inputs = step.get("with")
        given = {k.value: v.value for k, v in inputs.value} \
            if isinstance(inputs, yaml.MappingNode) else {}
        cleared = rule[0] if rule and given.get(rule[0]) == rule[1] else None
        if uses and not (cleared or value.startswith("./")
                         or cache.allowed_uses(value)):
            out.append("uses: " + value)
        for key, child in step.items():
            if re.fullmatch(r"(?:\w+-)*cache(?:-from|-to)?", key) \
                    and key != off:
                out.append(key)
            walk(child, cleared if key == "with" else None)

    try:
        walk(yaml.compose(text, Loader=yaml.SafeLoader))
    except (yaml.YAMLError, RecursionError):
        return None
    return out


class ReaderAgreesWithYaml(unittest.TestCase):
    """The preconditions read YAML line by line, since the sandbox that runs
    a proposed one has no YAML library. This gate has one: whatever the line
    reader passes, PyYAML must read as clean too."""

    def _passes(self, text):
        return not any(cache._check(
            cache._workflow.split_lines(text), str(REPO)))

    def test_every_uses_in_this_repository_is_seen(self):
        import yaml

        def uses(node):
            if isinstance(node, yaml.SequenceNode):
                for item in node.value:
                    yield from uses(item)
            if isinstance(node, yaml.MappingNode):
                for key, value in node.value:
                    if key.value == "uses":
                        yield key.start_mark.line, value.value
                    yield from uses(value)

        count = 0
        for path in cache._files(REPO):
            text = path.read_text(encoding="utf-8")
            lines = cache._workflow.split_lines(text)
            self.assertEqual(cache._unread(lines), set(), path)
            for n, value in uses(yaml.compose(text)):
                m = cache.ANY_USES.match(lines[n])
                self.assertTrue(m, "{0}:{1}".format(path, n + 1))
                self.assertEqual(cache._uses_value(m.group(1)), value, path)
                count += 1
        self.assertGreater(count, 500)

    BASE = ("on: workflow_dispatch\njobs:\n  run:\n"
            "    runs-on: ubuntu-latest\n    env:\n      A: b\n"
            "    steps:\n      - name: Get it\n"
            "        uses: actions/checkout@v7\n"
            "      - uses: astral-sh/setup-uv@v6\n        with:\n"
            "          enable-cache: false\n      - run: |\n"
            "          echo hi\n      - uses: actions/setup-python@v5\n"
            "        with:\n          python-version: '3.12'\n")
    TOKENS = ("- ", "? ", ": ", ":", "{", "}", "[", "]", ",", "'", '"', "#",
              " #", "  ", "\n", "\n      ", "\n            ", "|", ">-", "&k ",
              "*k", "!!str ", "---", "\\x61", "\t", "\u00a0", "uses: ",
              "cache: pip", "cache: pip\n", "with:", "x",
              "- uses: some-org/x@v1\n", "{uses: some-org/x@v1}",
              "'uses': some-org/x@v1\n          ",
              "\n            x", "\n            - x", "\n            ---")

    def test_mutated_workflows(self):
        import random
        rng = random.Random(1647)
        judged = passed = 0
        for _ in range(6000):
            text = self.BASE
            for _ in range(rng.choice((1, 1, 2, 3))):
                at = rng.randrange(len(text))
                if rng.random() < 0.5:  # at the end of that line
                    at = (text + "\n").index("\n", at)
                cut = rng.randrange(8) if rng.random() < 0.3 else 0
                text = text[:at] + rng.choice(self.TOKENS) + text[at + cut:]
            if not self._passes(text):
                continue
            passed += 1
            doubts = _yaml_doubts(text)
            if doubts is not None:
                judged += 1
                self.assertEqual(doubts, [], text)
        # the comparison is worth something only if many still pass
        self.assertGreater(judged, 500, passed)

    def test_the_comparison_sees_what_it_should(self):
        self.assertTrue(self._passes(self.BASE))
        self.assertEqual(_yaml_doubts(self.BASE), [])
        for old, new, want in (
                ("actions/checkout@v7", "some-org/x@v1",
                 ["uses: some-org/x@v1"]),
                ("enable-cache: false", "enable-cache: false\n            x",
                 ["uses: astral-sh/setup-uv@v6", "enable-cache"]),
                ("python-version: '3.12'", "cache: pip", ["cache"])):
            self.assertEqual(_yaml_doubts(self.BASE.replace(old, new)), want)
        self.assertIsNone(_yaml_doubts("a: b: c"))


class RefWrittenByMaintainers(unittest.TestCase):
    def test_fails_on_outsider_trigger(self):
        self.assertEqual(refs.verdict(_text("precond-pr-target.yml")), 1)

    def test_passes_on_dispatch_only(self):
        self.assertEqual(refs.verdict(_text("precond-agent-ok.yml")), 0)

    def test_no_triggers_unevaluable(self):
        self.assertEqual(refs.verdict("jobs: {}\n"), 2)

    def test_workflow_run_and_call_are_not_safe_events(self):
        # T-MF15: workflow_run carries a fork PR's head_sha and workflow_call
        # inherits its caller's event; neither proves who wrote the ref.
        self.assertNotIn("workflow_run", refs.SAFE_EVENTS)
        self.assertNotIn("workflow_call", refs.SAFE_EVENTS)
        for event in ("workflow_run", "workflow_call"):
            text = ("on:\n  {0}:\n  workflow_dispatch:\njobs:\n  run:\n"
                    "    runs-on: ubuntu-latest\n    steps: []\n").format(event)
            self.assertEqual(refs.verdict(text), 1, event)
            text = ("on: [{0}]\njobs:\n  run:\n    runs-on: ubuntu-latest\n"
                    "    steps: []\n").format(event)
            self.assertEqual(refs.verdict(text), 1, event)


    def test_quoted_key_and_multiline_flow_list(self):
        # a quoted event key and an `on: [` list that runs onto the next
        # line are read, not dropped
        self.assertEqual(refs.verdict(
            'on:\n  "pull_request_target":\n  workflow_dispatch:\n'
            'jobs: {}\n'), 1)
        self.assertEqual(refs.verdict(
            "on: [push,\n  pull_request_target]\njobs: {}\n"), 1)
        self.assertEqual(refs.verdict(
            "on: [workflow_dispatch,\n  'push'\n]\njobs: {}\n"), 0)
        self.assertEqual(refs.verdict("on: [push,\njobs: {}\n"), 2)

    def test_block_sequence_on_list(self):
        # `on:` as a block sequence (`- name`) is read, not dropped to []
        self.assertEqual(refs.verdict(
            "on:\n  - pull_request_target\n  - workflow_dispatch\n"
            "jobs: {}\n"), 1)
        self.assertEqual(refs.verdict(
            "on:\n- pull_request_target\njobs: {}\n"), 1)
        self.assertEqual(refs.verdict(
            "on:\n  - 'workflow_dispatch'  # manual\njobs: {}\n"), 0)

    def test_issue_events_are_not_safe(self):
        # T-MF57/58: anyone who can open an issue or comment fires these.
        for event in ("issues", "issue_comment"):
            self.assertNotIn(event, refs.SAFE_EVENTS)
            for text in (
                    "on:\n  {0}:\n  push:\njobs: {{}}\n".format(event),
                    "on: [{0}]\njobs: {{}}\n".format(event),
                    "on: {0}\njobs: {{}}\n".format(event)):
                self.assertEqual(refs.verdict(text), 1, text)
        self.assertEqual(refs.verdict(
            "on:\n  schedule:\n    - cron: '0 0 * * *'\n  push:\n"
            "  release:\n  workflow_dispatch:\njobs: {}\n"), 0)


class StepBeforeAgent(unittest.TestCase):
    def test_fails_when_agent_follows_checkout(self):
        self.assertEqual(
            order.verdict(_text("precond-agent-order.yml"), "run",
                          "Check out head"), 1)

    def test_step_order_direction(self):
        # T-MF59/60: exit 0 only when the step precedes every agent step.
        # Before all agent steps (with the checkout redone): passes.
        self.assertEqual(
            order.verdict(_text("precond-agent-ok.yml"), "redo-workspace",
                          "Check out head"), 0)
        # After an agent step, between two, and with no agent step after
        # it: the proof does not hold, as the docstring states.
        for job in ("late", "between", "no-agent"):
            self.assertEqual(
                order.verdict(_text("precond-agent-order.yml"), job,
                              "Check out head"), 1, job)
        self.assertIn("does not hold", order.__doc__)
        self.assertIn("no agent step comes after", order.__doc__)

    def test_parallel_step_before_checkout_counts_as_agent(self):
        text = ("on: workflow_dispatch\njobs:\n  j:\n"
                "    runs-on: ubuntu-latest\n    steps:\n"
                "      - parallel:\n"
                "          - uses: anthropics/claude-code-action@v1\n"
                "      - name: Check out head\n"
                "        uses: actions/checkout@v5\n"
                "      - run: rm -rf \"$GITHUB_WORKSPACE\"\n"
                "      - name: redo\n"
                "        uses: actions/checkout@v5\n"
                "      - uses: anthropics/claude-code-action@v1\n")
        self.assertEqual(order.verdict(text, "j", "Check out head"), 1)
        self.assertIs(order._runs_agent("- parallel:\n    - run: x\n"), True)

    def test_passes_after_remove_and_redo(self):
        self.assertEqual(
            order.verdict(_text("precond-agent-ok.yml"), "redo",
                          "Check out head"), 0)

    def test_passes_after_workspace_remove_and_redo(self):
        self.assertEqual(
            order.verdict(_text("precond-agent-ok.yml"), "redo-workspace",
                          "Check out head"), 0)

    def _evasion(self, job):
        return order.verdict(_text("precond-agent-evasions.yml"), job,
                             "Check out head")

    def test_commented_removal_does_not_count(self):
        # T-MF23 (a): comment lines are dropped before matching.
        self.assertEqual(self._evasion("commented"), 1)

    def test_removal_of_another_path_does_not_count(self):
        # T-MF23 (b): the removal must target the checkout.
        self.assertEqual(self._evasion("other-path"), 1)
        wanted = order.targets("- uses: actions/checkout@v5\n  with:\n"
                               "    path: ./work/  # here")
        self.assertEqual(wanted, {"$GITHUB_WORKSPACE", "work",
                                  "$GITHUB_WORKSPACE/work"})
        self.assertIsNone(order.removes("- run: rm -rf work-old", wanted))
        self.assertIsNone(order.removes("- run: rm -r work", wanted))
        self.assertEqual(order.removes("- run: rm -rf ./work", wanted),
                         order.REMOVES)
        self.assertEqual(order.removes(
            '- run: |\n    rm -fr "${GITHUB_WORKSPACE}/work"', wanted),
            order.REMOVES)

    def test_relative_removal_after_a_move_is_unproven(self):
        wanted = order.targets("- uses: actions/checkout@v5\n  with:\n"
                               "    path: work")
        for text in ("- run: rm -rf work\n  working-directory: /tmp",
                     "- run: |\n    cd /tmp\n    rm -rf work"):
            self.assertEqual(order.removes(text, wanted), order.UNPROVEN,
                             text)
        self.assertEqual(order.removes(
            "- run: |\n    cd /tmp\n    rm -rf $GITHUB_WORKSPACE/work",
            wanted), order.REMOVES)

    def test_uses_text_in_a_string_is_not_a_checkout(self):
        # T-MF23 (c): only a real `uses:` key at the step's key column.
        self.assertEqual(self._evasion("string-uses"), 1)
        self.assertFalse(order.is_checkout(
            "- name: x\n  run: |\n    uses: actions/checkout@v5"))
        self.assertTrue(order.is_checkout(
            "- name: x\n  uses: actions/checkout@v5 # pinned"))

    def test_local_composite_is_a_possible_agent(self):
        # T-MF23 (d): `uses: ./...` can wrap an agent.
        self.assertEqual(self._evasion("local-agent"), 1)
        self.assertTrue(order.is_agent("- uses: ./.github/actions/x"))

    def test_quoted_key_and_flow_step_are_agents(self):
        # An unreadable `uses:` is unproven, never "not an agent".
        self.assertTrue(order.is_agent(
            "- name: x\n  'uses': anthropics/claude-code-action@v1"))
        self.assertTrue(order.is_agent(
            '- name: x\n  "uses": "anthropics/claude-code-action@v1"'))
        self.assertTrue(order.is_agent(
            "- {uses: anthropics/claude-code-action@v1}"))
        self.assertFalse(order.is_agent("- uses: actions/checkout@v5"))

    def test_earlier_step_with_an_unread_uses_is_never_a_pass(self):
        # An agent step ahead of the checkout, its `uses` in a spelling the
        # line reader does not judge, could go unseen: never a pass.
        ok = _text("precond-agent-ok.yml")
        mark = "  redo:\n"
        head, tail = ok.split(mark, 1)
        first = tail.index("      - ")
        agent = "anthropics/claude-code-action@v1"
        for step in ("      - \"u\\x73es\": " + agent + "\n",
                     "      - !!str uses: " + agent + "\n",
                     "      - ? uses\n        : " + agent + "\n",
                     "      - uses: >-\n          " + agent + "\n",
                     "      - uses: \"\\x61nthropics/x@v1\"\n",
                     "      - \"uses\": " + agent + "\n",
                     "      - {uses: " + agent + "}\n"):
            text = head + mark + tail[:first] + step + tail[first:]
            self.assertIn(order.verdict(text, "redo", "Check out head"),
                          (1, UNPROVEN), step)
        text = head + mark + tail[:first] + "      - run: echo\n" \
            + tail[first:]
        self.assertEqual(order.verdict(text, "redo", "Check out head"), 0)

    def test_quoted_steps_key_is_never_a_pass(self):
        # job_steps() reads a plain `steps:` key only: a quoted key beside a
        # script holding a `steps:` list is judged from the script's text.
        ok = _text("precond-agent-ok.yml")
        self.assertEqual(order.verdict(ok, "redo", "Check out head"), 0)
        text = ok.rstrip("\n") + (
            '\n  other:\n    "steps":\n      - run: |\n'
            "          steps:\n            - x\n")
        self.assertEqual(order.verdict(text, "redo", "Check out head"),
                         UNPROVEN)

    def test_step_with_no_key_after_its_dash_is_never_a_pass(self):
        # The key column comes from the step's first line, so the keys below
        # a bare or commented dash go unseen, an agent's `uses` included.
        ok = _text("precond-agent-ok.yml")
        named = "      - name: Check out head\n"
        for dash in ("      -   # note\n", "      -    \n",
                     "      -   # note\n        env:\n"
                     "          uses: actions/checkout@v5\n"):
            text = ok.replace(named, dash + "        uses: anthropics/"
                              "claude-code-action@v1\n" + named, 1)
            self.assertEqual(order.verdict(text, "redo", "Check out head"),
                             UNPROVEN, dash)

    def test_redo_of_another_ref_is_seen_in_any_spelling(self):
        # The checkout before the agent fetches something else, spelled so
        # that its input could go unseen and read as "no ref, the same".
        ok = _text("precond-agent-ok.yml")
        head, tail = ok.split("      - name: Check out again\n", 1)
        uses, rest = tail.split("\n", 1)
        self.assertIn("actions/checkout", uses)
        other = "${{ github.event.pull_request.head.sha }}\n"

        def judged(use, extra, before=head):
            return order.verdict(
                before + "      - name: Check out again\n" + use + "\n"
                + extra + rest, "redo", "Check out head")

        quoted = uses.replace("uses:", '"uses":')
        for use in (uses, quoted):
            self.assertEqual(judged(use, ""), 0, use)
            for extra in ("        with:\n          ref: " + other,
                          "        with:\n          \"ref\": " + other,
                          "        'with':\n          ref: " + other,
                          "        with:  # note\n          ref: " + other,
                          "        with:\n          Ref: " + other):
                self.assertEqual(judged(use, extra), UNPROVEN, use + extra)
        # both refs are block scalars: the headers match, the text does not
        path = "          path: work\n"
        self.assertIn(path, head)
        block = "          ref: >-\n            "
        self.assertEqual(judged(
            uses, "        with:\n" + block + other,
            head.replace(path, path + block + "main\n")), UNPROVEN)

    def test_redo_whose_inputs_are_one_expression_is_never_a_pass(self):
        # GitHub takes an expression for the whole `with:` map, on either
        # checkout: it can set `ref`, and no line of the step shows it.
        ok = _text("precond-agent-ok.yml")
        named, again = ok.index("  redo-workspace:"), "Check out again\n"
        uses = "        uses: actions/checkout@v5\n"
        first = ok.index(uses, named) + len(uses)
        second = ok.index(uses, ok.index(again, named)) + len(uses)
        expr = "${{ fromJSON(inputs.checkout) }}"
        for at in (first, second):
            for value, want in ((expr, UNPROVEN), ('"' + expr + '"', UNPROVEN),
                                ("{}", 0), ("{ }  # none", 0),
                                ("  # none", 0)):
                text = ok[:at] + "        with: " + value + "\n" + ok[at:]
                self.assertEqual(order.verdict(
                    text, "redo-workspace", "Check out head"), want, text)

    def test_redo_with_an_expression_for_a_key_is_never_a_pass(self):
        # `${{ insert }}` merges a whole map into `with:`, and any other
        # expression can name `ref`; quoted, either one reads as a key. An
        # expression in a value, or in a deeper line of one, is no key.
        ok = _text("precond-agent-ok.yml")
        named, again = ok.index("  redo-workspace:"), "Check out again\n"
        uses = "        uses: actions/checkout@v5\n"
        first = ok.index(uses, named) + len(uses)
        second = ok.index(uses, ok.index(again, named)) + len(uses)
        pad = " " * 10
        expr = "${{ fromJSON(inputs.checkout) }}"
        for at in (first, second):
            for body, want in (
                    ('"${{ insert }}": ' + expr, UNPROVEN),
                    ("'${{ insert }}' : " + expr, UNPROVEN),
                    ("fetch-depth: 0\n" + pad + '"${{insert}}": ' + expr,
                     UNPROVEN),
                    ("\"${{ 'ref' }}\": main", UNPROVEN),
                    ("'token': '${{ github.token }}'", 0),
                    ('sparse-checkout: |\n' + pad + '  "${{ x }}": y', 0)):
                text = (ok[:at] + "        with:\n" + pad + body + "\n"
                        + ok[at:])
                self.assertEqual(order.verdict(
                    text, "redo-workspace", "Check out head"), want, text)

    def test_echoed_removal_does_not_count(self):
        # T-MF31: `rm` must be the command word, not an echo argument or
        # text inside a string.
        self.assertEqual(self._evasion("echoed"), 1)
        wanted = {"$GITHUB_WORKSPACE"}
        for text in ('- run: echo rm -rf "$GITHUB_WORKSPACE"',
                     '- run: printf "%s" rm -rf "$GITHUB_WORKSPACE"',
                     '- run: echo "x; rm -rf $GITHUB_WORKSPACE"',
                     "- name: rm -rf $GITHUB_WORKSPACE\n  run: true"):
            self.assertIsNone(order.removes(text, wanted), text)
        for text in ('- run: rm -rf "$GITHUB_WORKSPACE"',
                     '- run: |\n    set -e\n    rm -rf "$GITHUB_WORKSPACE"',
                     '- run: |\n    cd /tmp\n    sudo rm -rf "$GITHUB_WORKSPACE"',
                     '- run: X=1 rm -rf "$GITHUB_WORKSPACE"'):
            self.assertEqual(order.removes(text, wanted), order.REMOVES, text)

    def test_guarded_removal_does_not_count(self):
        # T-MF32/T-MF90: a removal step carrying any `if:` is unproven.
        self.assertEqual(self._evasion("if-false"), UNPROVEN)
        self.assertEqual(self._evasion("if-guarded"), UNPROVEN)
        self.assertEqual(order.removes(
            '- name: Clean\n  if: always()\n  run: rm -rf "$GITHUB_WORKSPACE"',
            {"$GITHUB_WORKSPACE"}), order.UNPROVEN)

    def _clean_job(self, clean):
        """A job: checkout, a `Clean` step built from `clean` (lines at the
        step's key column), a redo checkout, then an agent step."""
        return ("on: workflow_dispatch\njobs:\n  run:\n"
                "    runs-on: ubuntu-latest\n    steps:\n"
                "      - name: Check out head\n"
                "        uses: actions/checkout@v5\n"
                "      - name: Clean\n" + clean +
                "      - name: Check out again\n"
                "        uses: actions/checkout@v5\n"
                "      - name: Agent\n"
                "        uses: anthropics/claude-code-action@v1\n")

    def test_conditional_removal_shapes_are_unproven(self):
        # T-MF90/91: an `rm` that is not its own unconditional command may
        # not run, so the verdict is unproven, never a pass. Each of these
        # passed (exit 0) before T-MF90.
        ws = '"$GITHUB_WORKSPACE"'
        for clean in (
                "        run: test -n x && rm -rf {0}\n".format(ws),
                "        run: test -n x || rm -rf {0}\n".format(ws),
                "        run: |\n          test -n x &&\n"
                "            rm -rf {0}\n".format(ws),
                "        run: |\n          test -n x \\\n"
                "            && rm -rf {0}\n".format(ws),
                "        run: |\n          if test -n x; then\n"
                "            rm -rf {0}\n          fi\n".format(ws),
                "        run: |\n          if test -n x\n          then\n"
                "            rm -rf {0}\n          fi\n".format(ws),
                "        run: |\n          for d in a; do\n"
                "            rm -rf {0}\n          done\n".format(ws),
                "        run: rm -rf {0} &\n".format(ws),
                "        run: true; rm -rf {0}\n".format(ws),
                "        run: |\n          set +e\n"
                "          rm -rf {0}\n".format(ws),
                "        run: |\n          test -n x || exit 0\n"
                "          rm -rf {0}\n".format(ws),
                "        continue-on-error: true\n"
                "        run: rm -rf {0}\n".format(ws),
                "        continue-on-error: false\n"
                "        run: rm -rf {0}\n".format(ws),
                "        if: always()\n        run: rm -rf {0}\n".format(ws),
                "        if: github.event_name == 'push'\n"
                "        run: rm -rf {0}\n".format(ws),
                "        shell: pwsh\n        run: rm -rf {0}\n".format(ws)):
            self.assertEqual(order.verdict(self._clean_job(clean), "run",
                                           "Check out head"),
                             UNPROVEN, clean)
        # A bare unconditional removal still counts, alone or in a block.
        for clean in ("        run: rm -rf {0}\n".format(ws),
                      "        shell: bash\n        run: |\n"
                      "          echo cleaning\n          rm -rf {0}\n"
                      "          echo done\n".format(ws),
                      "        run: |\n          if test -n x; then\n"
                      "            echo y\n          fi\n"
                      "          rm -rf {0}\n".format(ws)):
            self.assertEqual(order.verdict(self._clean_job(clean), "run",
                                           "Check out head"), 0, clean)

    def test_default_shell_without_e_makes_removal_unproven(self):
        # A `defaults.run.shell` without `-e` is inherited by a step with
        # no `shell:`, so its `rm` is as unproven as with the same `shell:`.
        ws = '"$GITHUB_WORKSPACE"'
        base = self._clean_job("        run: rm -rf {0}\n".format(ws))
        self.assertEqual(order.verdict(base, "run", "Check out head"), 0)
        for shell in ("pwsh", "bash {0}"):
            text = ("defaults:\n  run:\n    shell: " + shell + "\n" + base)
            self.assertEqual(order.verdict(text, "run", "Check out head"),
                             UNPROVEN, text)
        ok = "defaults:\n  run:\n    shell: bash\n" + base
        self.assertEqual(order.verdict(ok, "run", "Check out head"), 0)

    def test_unconditional_removal_after_a_conditional_one_counts(self):
        # A conditional removal does not hide a later unconditional one.
        ws = '"$GITHUB_WORKSPACE"'
        text = self._clean_job(
            "        run: test -n x && rm -rf {0}\n"
            "      - name: Clean again\n"
            "        run: rm -rf {0}\n".format(ws))
        self.assertEqual(order.verdict(text, "run", "Check out head"), 0)

    @staticmethod
    def _redo_job(first_with="", redo_keys="", redo_with=""):
        return ("on: workflow_dispatch\njobs:\n  run:\n"
                "    runs-on: ubuntu-latest\n    steps:\n"
                "      - name: Check out head\n"
                "        uses: actions/checkout@v5\n" + first_with +
                "      - name: Clean\n"
                "        run: rm -rf \"$GITHUB_WORKSPACE\"\n"
                "      - name: Check out again\n" + redo_keys +
                "        uses: actions/checkout@v5\n" + redo_with +
                "      - name: Agent\n"
                "        uses: anthropics/claude-code-action@v1\n")

    def test_later_checkout_counts_only_when_provable(self):
        # T-MF68/70: a redo with an `if:`, with `continue-on-error`, or of
        # another repository or ref is not counted; the shape is unproven.
        self.assertEqual(order.UNPROVEN_EXIT, UNPROVEN)
        self.assertEqual(order.verdict(self._redo_job(), "run",
                                       "Check out head"), 0)
        same = ("        with:\n          repository: o/r\n"
                "          ref: main  # pinned\n")
        self.assertEqual(order.verdict(self._redo_job(
            same, "", same.replace("main  # pinned", "'main'")), "run",
            "Check out head"), 0)
        for keys, redo_with, first_with in (
                ("        if: always()\n", "", ""),
                ("        if: false\n", "", ""),
                ("        continue-on-error: true\n", "", ""),
                ("        continue-on-error: false\n", "", ""),
                ("", "        with:\n          repository: other/repo\n", ""),
                ("", "        with:\n          ref: other\n", ""),
                ("", "", "        with:\n          ref: ${{ github.head_ref }}\n"),
                ("", "        with:\n          ref: a\n",
                 "        with:\n          ref: b\n")):
            text = self._redo_job(first_with, keys, redo_with)
            self.assertEqual(order.verdict(text, "run", "Check out head"),
                             UNPROVEN, (keys, redo_with, first_with))
        self.assertFalse(order.redoes(
            "- uses: actions/checkout@v5\n  if: always()",
            "- uses: actions/checkout@v5"))
        self.assertTrue(order.redoes("- uses: actions/checkout@v5",
                                     "- uses: actions/checkout@v5"))
        expr = ("- uses: actions/checkout@v5\n  with:\n"
                "    ref: ${{ env.REF }}\n")
        self.assertTrue(order.redoes(expr, expr))
        self.assertFalse(order.redoes(
            expr + "  env:\n    REF: b\n", expr + "  env:\n    REF: a\n"))

    def test_redo_from_another_server_is_not_the_same_checkout(self):
        bare = "- uses: actions/checkout@v5\n"
        server = bare + "  with:\n    github-server-url: https://x.example\n"
        other = bare + "  with:\n    github-server-url: https://y.example\n"
        self.assertFalse(order.redoes(server, bare))
        self.assertFalse(order.redoes(bare, server))
        self.assertFalse(order.redoes(other, server))
        self.assertTrue(order.redoes(server, server))

    def _composite_root(self, actions):
        """A temp root with `.github/actions/<name>/action.yml` = text for
        each (name, text); text None makes the directory only."""
        import shutil
        import tempfile
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        for name, text in actions:
            d = Path(tmp) / ".github" / "actions" / name
            d.mkdir(parents=True, exist_ok=True)
            if text is not None:
                (d / "action.yml").write_text(text, encoding="utf-8")
        return tmp

    HELPER = ("name: helper\nruns:\n  using: composite\n  steps:\n"
              "    - name: Note\n      shell: bash\n      run: echo ok\n"
              "    - uses: actions/upload-artifact@v4\n")
    WRAPS = ("name: wraps\nruns:\n  using: composite\n  steps:\n"
             "    - uses: anthropics/claude-code-action@v1\n")
    NESTED = ("name: nested\nruns:\n  using: composite\n  steps:\n"
              "    - uses: ./.github/actions/wraps\n")

    def _helper_first(self, name):
        return ("on: workflow_dispatch\njobs:\n  run:\n"
                "    runs-on: ubuntu-latest\n    steps:\n"
                "      - name: Helper\n"
                "        uses: ./.github/actions/{0}\n".format(name)
                + self._redo_job().split("    steps:\n", 1)[1])

    def test_helper_composite_is_not_an_agent(self):
        # T-MF109 (i): a remove-and-redo after a helper composite that runs
        # no agent (watch-guard, metrics-summary, ...) is proven.
        root = self._composite_root([("helper", self.HELPER)])
        text = self._helper_first("helper")
        self.assertEqual(order.verdict(text, "run", "Check out head", root),
                         0)
        # The real helpers in this repository run no agent.
        for name in ("wing-commander-watch-guard",
                     "wing-commander-metrics-summary"):
            if (REPO / ".github" / "actions" / name).is_dir():
                self.assertFalse(order.is_agent(
                    "- uses: ./.github/actions/{0}".format(name),
                    str(REPO)), name)
        # The CLI reads composites from --root.
        (Path(root) / "w.yml").write_text(text, encoding="utf-8")
        self.assertEqual(order.main(["--workflow", "w.yml", "--job", "run",
                                     "--step", "Check out head",
                                     "--root", root]), 0)

    def test_composite_wrapping_an_agent_is_an_agent(self):
        # T-MF109 (ii): a local composite that wraps claude-code-action,
        # directly or through a nested local composite, is an agent; run
        # before the named step, the proof does not hold.
        root = self._composite_root([("wraps", self.WRAPS),
                                     ("nested", self.NESTED)])
        for name in ("wraps", "nested"):
            self.assertTrue(order.is_agent(
                "- uses: ./.github/actions/{0}".format(name), root), name)
            self.assertEqual(order.verdict(self._helper_first(name), "run",
                                           "Check out head", root), 1, name)

    def test_composite_with_an_unread_line_is_an_agent(self):
        # The pristine checkout's composites are resolved like the
        # pipeline's, so an agent spelled in a form the reader does not
        # see must not turn "agent" into "no agent".
        steps = "name: h\nruns:\n  using: composite\n  steps:\n"
        root = self._composite_root([
            ("helper", self.HELPER),
            ("flow", steps +
             "    - {uses: anthropics/claude-code-action@v1}\n"),
            ("escaped", steps +
             "    - \"u\\x73es\": anthropics/claude-code-action@v1\n"),
            ("block-value", steps +
             "    - uses: >-\n        anthropics/claude-code-action@v1\n"),
            ("escaped-value", steps +
             "    - uses: \"\\x61nthropics\\x2fcl\\x61ude-code@v1\"\n")])
        for prefix in ("", ".wing-commander-pipeline/", ".wc-pristine-repo/"):
            use = "- uses: ./" + prefix + ".github/actions/"
            self.assertFalse(order.is_agent(use + "helper", root), prefix)
            for name in ("flow", "escaped", "block-value", "escaped-value"):
                self.assertTrue(order.is_agent(use + name, root),
                                prefix + name)

    def test_with_expression_in_a_composite_is_not_an_agent(self):
        # A `with:` expression or an expression key sets inputs, never a
        # `uses:`, so it must not make a helper composite a possible agent.
        steps = "name: h\nruns:\n  using: composite\n  steps:\n"
        root = self._composite_root([
            ("with-expr", steps + "    - uses: actions/checkout@v4\n"
             "      with: ${{ fromJSON(inputs.w) }}\n"),
            ("with-key", steps + "    - uses: actions/checkout@v4\n"
             "      with:\n        '${{ inputs.k }}': v\n")])
        for name in ("with-expr", "with-key"):
            self.assertFalse(order.is_agent(
                "- uses: ./.github/actions/" + name, root), name)

    def test_composite_that_may_run_an_agent_is_not_the_agent_after(self):
        # The proof needs an agent step after the named step. A composite
        # that cannot be told blocks a pass when it comes first, and must
        # not supply that agent step when it comes last.
        root = self._composite_root([
            ("helper", self.HELPER), ("wraps", self.WRAPS),
            ("nested", self.NESTED),
            ("flow-env", self.HELPER + "      env: {A: b}\n"),
            ("nests-unread", self.HELPER +
             "    - uses: ./.github/actions/flow-env\n")])
        job = self._redo_job().rsplit("      - name: Agent\n", 1)[0]
        for name, last in (("helper", 1), ("wraps", 0), ("nested", 0),
                           ("flow-env", UNPROVEN),
                           ("nests-unread", UNPROVEN),
                           ("missing", UNPROVEN)):
            use = "      - uses: ./.github/actions/" + name + "\n"
            self.assertEqual(order.verdict(job + use, "run",
                                           "Check out head", root),
                             last, name)
            if last == UNPROVEN:
                self.assertEqual(order.verdict(
                    self._helper_first(name), "run", "Check out head", root),
                    1, name)
                # a real agent step after both: proven, as before
                self.assertEqual(order.verdict(
                    job + use + "      - uses: anthropics/x@v1\n", "run",
                    "Check out head", root), 0, name)

    def test_unreadable_composite_stays_an_agent(self):
        # T-MF109 (iii): missing, unparseable, outside .github/actions, or
        # self-including: an agent, so the result is never a pass.
        selfref = ("name: s\nruns:\n  using: composite\n  steps:\n"
                   "    - uses: ./.github/actions/selfref\n")
        root = self._composite_root([
            ("nofile", None), ("notcomposite", "name: n\nruns:\n"
                               "  using: node20\n  main: x.js\n"),
            ("selfref", selfref)])
        for value in ("./.github/actions/missing", "./.github/actions/nofile",
                      "./.github/actions/notcomposite",
                      "./.github/actions/selfref", "./elsewhere/x"):
            self.assertTrue(order.is_agent("- uses: " + value, root), value)
            text = self._helper_first(value[len("./.github/actions/"):]) \
                if value.startswith("./.github/actions/") else None
            if text is not None:
                self.assertNotEqual(order.verdict(text, "run",
                                                  "Check out head", root),
                                    0, value)
        # No root to read from: every local composite is an agent.
        self.assertTrue(order.is_agent("- uses: ./.github/actions/helper"))

    def test_composite_resolution_has_one_home(self):
        # T-MF108: both preconditions resolve composites through
        # _workflow.composite, not a pasted copy.
        self.assertIs(cache._local_dir, order._workflow._local_dir)
        self.assertIs(cache._composite_runs, order._workflow._composite_runs)
        self.assertIs(cache._unread, order._workflow.unread_lines)

    def test_main_reports_unproven(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "w.yml").write_text(self._redo_job(
                "", "        if: always()\n"), encoding="utf-8")
            self.assertEqual(order.main(["--workflow", "w.yml", "--job", "run",
                                         "--step", "Check out head",
                                         "--root", tmp]), UNPROVEN)

    def test_missing_step_unevaluable(self):
        self.assertEqual(
            order.verdict(_text("precond-agent-ok.yml"), "redo", "nope"), 2)

    def test_ambiguous_step_name_unevaluable(self):
        # T-MF34: two steps of the same name resolve to neither, and the
        # precondition CLI exits 2; a unique name still resolves.
        text = ("on: workflow_dispatch\njobs:\n  run:\n"
                "    runs-on: ubuntu-latest\n    steps:\n"
                "      - name: Check out head\n"
                "        uses: actions/checkout@v5\n"
                "      - name: Check out head\n"
                "        uses: actions/checkout@v5\n"
                "      - name: Solo\n        run: true\n")
        steps = order._workflow.job_steps(text, "run")
        self.assertIsNone(order._workflow.find_step(steps, "Check out head"))
        self.assertEqual(order._workflow.find_step(steps, "Solo"), 2)
        self.assertEqual(order.verdict(text, "run", "Check out head"), 2)
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "w.yml").write_text(text, encoding="utf-8")
            self.assertEqual(order.main(["--workflow", "w.yml", "--job", "run",
                                         "--step", "Check out head",
                                         "--root", tmp]), 2)
            self.assertEqual(order.main(["--workflow", "w.yml", "--job", "run",
                                         "--step", "Solo", "--root", tmp]), 1)
            # (resolved, so not 2; no agent step follows it, so 1: T-MF59)


class StepAfterRecheckout(unittest.TestCase):
    """step_after_recheckout.py: the named step runs a local action from a
    checkout deleted and made again after the last agent step."""

    ROOT = str(REPO)
    RM = "        run: rm -rf -- .wing-commander-pipeline\n"
    REF = "          ref: ${{ steps.pipeline-ref.outputs.ref }}\n"
    REPO = "          repository: ${{ inputs.pipeline-repo }}\n"
    COND = ("steps.pipeline-rm.outcome == 'success' && "
            "steps.pipeline-recheckout.outcome == 'success'")
    AGENT = ("      - name: Agent two\n"
             "        uses: anthropics/claude-code-action@v1\n")
    USE = "      - name: Use the pipeline\n"
    AGAIN = "      - name: Checkout pipeline again\n"
    REMOVE = "      - name: Remove the pipeline checkout\n"

    def judged(self, *swaps, text=None):
        """The verdict after each (old, new[, which]) swap: `which` is the
        occurrence replaced, "all" by default."""
        text = text or _text("precond-recheckout-ok.yml")
        for old, new, *which in swaps:
            self.assertIn(old, text)
            if which:
                parts = text.split(old)
                n = which[0] % (len(parts) - 1)
                text = old.join(parts[:n + 1]) + new + old.join(parts[n + 1:])
            else:
                text = text.replace(old, new)
        return after.verdict(text, "run", "Use the pipeline", self.ROOT)

    def test_passes_when_deleted_and_checked_out_again(self):
        self.assertEqual(self.judged(), 0)
        # a second agent step before the pair changes nothing
        self.assertEqual(self.judged((self.REMOVE, self.AGENT + self.REMOVE)),
                         0)

    def test_fails_without_the_pair(self):
        self.assertEqual(
            after.verdict(_text("precond-recheckout-missing.yml"), "run",
                          "Use the pipeline", self.ROOT), 1)

    def test_an_agent_after_the_pair_is_never_a_pass(self):
        for where in (self.USE, self.AGAIN):
            self.assertEqual(self.judged((where, self.AGENT + where)), 1)
        # a composite that cannot be told counts as an agent
        self.assertNotEqual(self.judged((
            self.USE, "      - uses: ./.github/actions/nowhere\n"
            + self.USE)), 0)

    def test_step_before_every_agent_is_not_this_case(self):
        text = _text("precond-recheckout-ok.yml").replace(
            "anthropics/claude-code-action@v1", "actions/setup-python@v6")
        self.assertEqual(self.judged(text=text), 1)

    def test_step_that_runs_an_agent_itself_is_unproven(self):
        self.assertEqual(self.judged(
            ("wing-commander-agent-verdict", "nowhere")), 3)

    def test_step_must_run_from_the_directory(self):
        for uses in ("./other/.github/actions/x", "actions/setup-python@v6",
                     "./.wing-commander-pipeline/../x"):
            self.assertNotEqual(self.judged((
                "./.wing-commander-pipeline/.github/actions/"
                "wing-commander-agent-verdict", uses)), 0, uses)

    def test_removal_must_be_the_plain_command(self):
        for run in ("rm -rf -- .wing-commander-pipeline || true",
                    "rm -rf -- .wing-commander-pipeline/sub",
                    "rm -rf -- other", "echo rm -rf .wing-commander-pipeline",
                    "true # rm -rf -- .wing-commander-pipeline"):
            self.assertEqual(self.judged(
                (self.RM, "        run: " + run + "\n")), 1, run)
        for key in ("working-directory: sub", "continue-on-error: true",
                    "shell: python", "env:\n          A: b"):
            self.assertEqual(self.judged(
                (self.RM, self.RM + "        " + key + "\n")), 1, key)

    def test_defaults_that_move_the_removal_are_unproven(self):
        shell = "    shell: bash -e {0}\n"
        for line in ("    working-directory: sub\n", "    shell: bash {0}\n"):
            self.assertEqual(self.judged((shell, line)), 3, line)
        self.assertEqual(self.judged((
            "    runs-on: ubuntu-latest\n",
            "    runs-on: ubuntu-latest\n    defaults:\n      run:\n"
            "        working-directory: sub\n")), 3)

    def test_second_checkout_must_fetch_the_same_thing(self):
        # only one of the two checkouts changed
        for old, new in ((self.REF, "          ref: main\n"),
                         (self.REF, ""), (self.REPO, ""),
                         (self.REPO, "          repository: a/b\n")):
            for which in (0, -1):
                self.assertEqual(self.judged((old, new, which)), 3, new)

    def test_ref_the_event_or_the_agent_names_is_unproven(self):
        # both checkouts changed alike
        for ref in ("${{ github.head_ref }}", "${{ env.REF }}",
                    "${{ steps.agent.outputs.ref }}",
                    "${{ steps.nowhere.outputs.ref }}",
                    "x${{ inputs.ref }}", "main",
                    "${{ inputs.pipeline-ref }}"):
            self.assertEqual(self.judged(
                (self.REF, "          ref: " + ref + "\n")), 3, ref)
        for gone in (self.REF, self.REPO):
            self.assertEqual(self.judged((gone, "")), 3)

    def test_ref_step_that_may_not_run_first_is_unproven(self):
        step = "      - name: Resolve pipeline ref\n"
        ident = "        id: pipeline-ref\n"
        # skipped or failed, it leaves an empty ref: the event's own
        for key in ("if: inputs.x", "continue-on-error: true"):
            self.assertEqual(self.judged((
                ident, ident + "        " + key + "\n")), 3, key)
        # any other step before it may run an agent no `uses:` shows
        for before in ("run: claude -p hi", "uses: ./.github/actions/wing-"
                       "commander-agent-verdict", "uses: some/agent@v1"):
            self.assertEqual(self.judged((
                step, "      - " + before + "\n" + step)), 3, before)
        self.assertEqual(self.judged((
            step, "      - uses: actions/checkout@v7\n" + step)), 0)
        self.assertEqual(self.judged((
            '        run: echo "ref=abc" >> "$GITHUB_OUTPUT"\n',
            "        uses: some/agent@v1\n")), 3)

    def test_checkout_before_the_ref_step_is_unproven(self):
        # there the ref is still empty, so the first checkout takes the
        # event's own commit and the second one another
        ref = ("      - name: Resolve pipeline ref\n"
               "        id: pipeline-ref\n"
               '        run: echo "ref=abc" >> "$GITHUB_OUTPUT"\n')
        agent = "      - name: Agent\n"
        self.assertEqual(self.judged((ref, ""), (agent, ref + agent)), 3)

    def test_first_checkout_that_may_not_run_is_unproven(self):
        name = "      - name: Checkout pipeline\n"
        for key in ("if: false", "continue-on-error: true"):
            self.assertEqual(self.judged((
                name, name + "        " + key + "\n")), 3, key)

    def test_agent_that_runs_after_a_failure_is_unproven(self):
        # with a failed ref step the first checkout is skipped, and the
        # second one takes the event's own ref
        ident = "        id: agent\n"
        for cond in ("always()", "${{ !cancelled() }}", "Failure ()",
                     ">-\n          always()", "|\n          always()",
                     '"always\\x28)"'):
            self.assertEqual(self.judged((
                ident, ident + "        if: " + cond + "\n")), 3, cond)
        two = self.AGENT + "        if: always()\n"
        self.assertEqual(self.judged((self.REMOVE, two + self.REMOVE)), 3)
        self.assertEqual(self.judged((
            ident, ident + "        if: inputs.x == 'a' && inputs.y != ''\n")),
            0)

    def test_step_that_runs_beside_the_others_is_unproven(self):
        # GitHub's `background:` and `parallel:` steps: the agent may still
        # run after the second checkout
        agent = "        id: agent\n"
        first = "      - name: Resolve pipeline ref\n"
        for old, new in (
                (agent, agent + "        background: true\n"),
                (first, "      - parallel:\n"
                 "          - uses: anthropics/claude-code-action@v1\n"
                 + first),
                (first, "      - run: echo\n        background: true\n"
                 + first),
                (self.USE, "      - wait-all:\n" + self.USE),
                (self.USE, self.USE + "        background: true\n")):
            self.assertEqual(self.judged((old, new)), 3, new)

    def test_agent_inside_a_local_action_is_unproven(self):
        # the action may run it with `background: true`
        with tempfile.TemporaryDirectory() as tmp:
            for name, step in (
                    ("wing-commander-agent-verdict",
                     "    - run: echo\n      shell: bash\n"),
                    ("agent", "    - uses: anthropics/claude-code-action@v1\n"
                     "      background: true\n")):
                d = Path(tmp) / ".github" / "actions" / name
                d.mkdir(parents=True)
                (d / "action.yml").write_text(
                    "name: x\nruns:\n  using: composite\n  steps:\n" + step,
                    encoding="utf-8")
            text = _text("precond-recheckout-ok.yml")
            self.assertEqual(after.verdict(
                text, "run", "Use the pipeline", tmp), 0)
            self.assertEqual(after.verdict(text.replace(
                "uses: anthropics/claude-code-action@v1",
                "uses: ./.wing-commander-pipeline/.github/actions/agent"),
                "run", "Use the pipeline", tmp), 3)

    def test_second_checkout_with_another_key_is_unproven(self):
        for key in ("continue-on-error: true", "env:\n          A: b"):
            self.assertEqual(self.judged((
                "        id: pipeline-recheckout\n",
                "        id: pipeline-recheckout\n        " + key + "\n")),
                3, key)

    def test_another_checkout_in_between_is_unproven(self):
        for extra in ("", "        with:\n          path: other\n"):
            self.assertEqual(self.judged((
                self.USE, "      - name: More\n"
                "        uses: actions/checkout@v7\n" + extra + self.USE)),
                3)

    def test_another_checkout_the_step_requires_is_unproven(self):
        # same repository and ref, another directory
        self.assertEqual(self.judged(
            (self.USE, "      - name: More\n        id: more\n"
             "        uses: actions/checkout@v7\n        with:\n"
             + self.REPO + self.REF + "          path: other\n" + self.USE),
            (self.COND, self.COND + " && steps.more.outcome == 'success'")),
            3)

    def test_step_must_require_both_steps(self):
        rm, redo = self.COND.split(" && ")
        for cond in (rm, redo, "true",
                     self.COND.replace("outcome", "conclusion"),
                     self.COND.replace("==", "!="),
                     self.COND.replace(" && ", " || "),
                     self.COND + " || always()",
                     "always() || true && " + self.COND,
                     "!(true && " + self.COND + " && true)",
                     "'a && " + self.COND.replace("'", "''") + " && b' != ''"):
            self.assertEqual(self.judged(
                ("!cancelled() && steps.agent.outcome != 'skipped' && "
                 + self.COND, cond)), 3, cond)
        # no `if:` at all: success() is implied, but the pair may be skipped
        self.assertEqual(self.judged((
            "        if: \"!cancelled() && steps.agent.outcome != 'skipped' "
            "&& " + self.COND + "\"\n", "")), 3)
        self.assertEqual(self.judged(
            ("!cancelled() && steps.agent.outcome != 'skipped' && "
             + self.COND, "${{ always() && " + self.COND + " }}")), 0)

    def test_required_terms_inside_an_index_are_unproven(self):
        # they only pick a property, and a missing one is not 'x': the step
        # runs when the removal failed
        old = ("!cancelled() && steps.agent.outcome != 'skipped' && "
               + self.COND)
        for cond in ("inputs[true && {0} && true] != 'x'",
                     "always() && inputs[ 1 && {0} && 1 ] != 'x'"):
            self.assertEqual(self.judged((old, cond.format(self.COND))), 3,
                             cond)

    VERDICT = ("./.wing-commander-pipeline/.github/actions/"
               "wing-commander-agent-verdict")

    def test_step_that_may_run_agent_files_before_it_is_unproven(self):
        for step in ("run: python3 .github/scripts/run-local-gates.py",
                     "run: echo", "run: echo\n        shell: python",
                     "uses: ./.github/actions/wing-commander-agent-verdict",
                     "uses: actions/github-script@v8",
                     "uses: actions/upload-artifact@v7"):
            self.assertEqual(self.judged((
                self.USE, "      - " + step + "\n" + self.USE)), 3, step)
        self.assertEqual(self.judged((
            self.USE, "      - uses: " + self.VERDICT + "\n" + self.USE)), 0)

    def test_pair_must_directly_follow_the_agent(self):
        for where in (self.REMOVE, self.AGAIN):
            for step in ("run: python3 x.py", "run: echo",
                         "uses: " + self.VERDICT):
                self.assertEqual(self.judged((
                    where, "      - " + step + "\n" + where)), 3,
                    (where, step))

        # a removal after the checkout does not stand in for the one before
        self.assertEqual(self.judged(
            (self.RM, "        run: echo\n"),
            (self.USE, "      - name: Late\n" + self.RM + self.USE)), 3)

    def test_second_checkout_of_another_directory_is_unproven(self):
        self.assertEqual(self.judged((
            "path: .wing-commander-pipeline", "path: other", -1)), 3)

    def test_checkout_with_another_input_is_unproven(self):
        path = "          path: .wing-commander-pipeline\n"
        for line in ("github-server-url: ${{ github.event.issue.body }}",
                     "clean: false", "submodules: recursive", "REF: x",
                     "Path: other"):
            for which in (0, -1):
                self.assertEqual(self.judged(
                    (path, path + "          " + line + "\n", which)), 3,
                    line)
        self.assertEqual(self.judged((
            path, path + "          token: ${{ github.token }}\n"
            "          persist-credentials: false\n")), 0)

    def test_nested_local_action_must_be_in_the_directory(self):
        inner = "    - uses: {0}\n"
        plain = "    - run: echo\n      shell: bash\n"
        for uses, want in (
                ("./.wing-commander-pipeline/.github/actions/inner", 0),
                ("./.github/actions/inner", 3),
                ("./.wc-pristine-repo/.github/actions/inner", 3),
                ("actions/upload-artifact@v7", 0),
                ("actions/checkout@v7", 3)):
            with tempfile.TemporaryDirectory() as tmp:
                for name, step in (("outer", inner.format(uses)),
                                   ("inner", plain)):
                    d = Path(tmp) / ".github" / "actions" / name
                    d.mkdir(parents=True)
                    (d / "action.yml").write_text(
                        "name: x\nruns:\n  using: composite\n  steps:\n"
                        + step, encoding="utf-8")
                text = _text("precond-recheckout-ok.yml").replace(
                    "wing-commander-agent-verdict", "outer")
                self.assertEqual(after.verdict(
                    text, "run", "Use the pipeline", tmp), want, uses)

    def test_step_path_that_leaves_the_directory_is_unproven(self):
        # `..` out of DIR and back in by the repository's own folder name
        # resolves to the same composite here, not on the runner
        self.assertEqual(self.judged((
            ".github/actions/wing-commander-agent-verdict",
            ".github/actions/../../../" + REPO.name
            + "/.github/actions/wing-commander-agent-verdict")), 3)

    def test_quoted_value_with_a_hash_in_it_is_unproven(self):
        # a ` #` in quotes starts no comment, so what follows it counts
        ident = "        id: agent\n"
        for cond in ("\"github.actor != ' #1' || always()\"",
                     "'inputs.x != '' #1'' || always()'"):
            self.assertEqual(self.judged((
                ident, ident + "        if: " + cond + "\n")), 3, cond)
        # `/../` after it leaves the directory: the agent's own files
        for q in "'\"":
            away = q + self.VERDICT + " #/../../../../.github/actions/x" + q
            self.assertEqual(self.judged((self.VERDICT, away)), 3, q)
            self.assertEqual(self.judged((
                self.USE, "      - uses: " + away + "\n" + self.USE)), 3, q)
            with tempfile.TemporaryDirectory() as tmp:
                for name, step in (
                        ("wing-commander-agent-verdict",
                         "    - run: echo\n      shell: bash\n"),
                        ("outer", "    - uses: " + away + "\n")):
                    d = Path(tmp) / ".github" / "actions" / name
                    d.mkdir(parents=True)
                    (d / "action.yml").write_text(
                        "name: x\nruns:\n  using: composite\n  steps:\n"
                        + step, encoding="utf-8")
                self.assertEqual(after.verdict(
                    _text("precond-recheckout-ok.yml").replace(
                        "wing-commander-agent-verdict", "outer"),
                    "run", "Use the pipeline", tmp), 3, q)
        # a real comment after the closing quote hides nothing
        self.assertEqual(self.judged((
            ident, ident + "        if: \"inputs.x == 'a'\"  # a 'note'\n")),
            0)

    def test_escape_in_a_quoted_condition_is_unproven(self):
        # YAML reads each as `|`, so the step runs when the removal failed
        ident = "        id: agent\n"
        end = "steps.pipeline-recheckout.outcome == 'success'"
        for bar in (r"\x7c", r"\u007c", r"\U0000007c"):
            for either in (bar + bar, "|" + bar, bar + "|"):
                self.assertEqual(self.judged((
                    end, end + " && true " + either + " true")), 3, either)
        # and each of these as `always()`, on the agent
        for call in (r"always\x28)", r"always\u0028\u0029"):
            self.assertEqual(self.judged((
                ident, ident + '        if: "' + call + '"\n')), 3, call)

    def test_removal_in_a_block_is_not_the_plain_command(self):
        # folded, the `#` line makes the whole command a comment
        for head in (">", "|"):
            self.assertEqual(self.judged((
                self.RM, "        run: " + head + "\n          # note\n"
                "          rm -rf -- .wing-commander-pipeline\n")), 1, head)

    def test_env_that_loads_a_file_is_unproven(self):
        for var in ("BASH_ENV", "ENV", "PATH", "LD_PRELOAD", "NODE_OPTIONS",
                    "PYTHONPATH", '"BASH_ENV"', "GIT_CONFIG_GLOBAL",
                    "GIT_SSH_COMMAND", "HOME", "NODE_PATH", "PERL5OPT", "A"):
            self.assertEqual(self.judged((
                "permissions: {}\n", "permissions: {}\nenv:\n  " + var
                + ": x\n")), 3, var)
        runs_on = "    runs-on: ubuntu-latest\n"
        self.assertEqual(self.judged((
            runs_on, runs_on + "    env:\n      BASH_ENV: x\n")), 3)
        self.assertEqual(self.judged((
            self.USE, "      - uses: " + self.VERDICT
            + "\n        env:\n          BASH_ENV: x\n" + self.USE)), 3)
        # a whole map in one expression shows no variable
        self.assertEqual(self.judged((
            runs_on, runs_on + "    env: ${{ fromJSON(inputs.x) }}\n")), 3)
        # nor does the named step take one of its own
        self.assertEqual(self.judged((
            self.USE, self.USE + "        env:\n          A: x\n")), 3)
        # the one that lets git read a container's workspace, whole and alone
        box = ("    container:\n      image: x\n      env:\n"
               '        GIT_CONFIG_COUNT: "1"\n'
               "        GIT_CONFIG_KEY_0: safe.directory\n"
               '        GIT_CONFIG_VALUE_0: "*"\n')
        self.assertEqual(self.judged((runs_on, runs_on + box)), 0)
        for old, new in (("safe.directory", "core.hooksPath"),
                         ("      image: x\n", "      image: x\n"
                          "      options: --env BASH_ENV=x\n"),
                         ("      image: x\n", "      image: x\n"
                          "      options: >-\n        --env BASH_ENV=x\n")):
            self.assertEqual(self.judged((
                runs_on, runs_on + box.replace(old, new))), 3, new)
        self.assertEqual(self.judged((
            runs_on, runs_on + "    container: ${{ fromJSON(inputs.x) }}\n")),
            3)
        self.assertEqual(self.judged((
            runs_on, runs_on + box + "        A: x\n")), 3)
        # a step before the agent may have its own
        ref = "        id: pipeline-ref\n"
        self.assertEqual(self.judged((
            ref, ref + "        env:\n          A: x\n")), 0)

    def test_directory_that_holds_other_files_is_unproven(self):
        # the actions are read from this tree: another repository's, or a
        # checkout in `.github`, are not the files the runner uses
        self.assertEqual(self.judged(
            ("${{ inputs.pipeline-repo }}", "someone/else")), 3)
        self.assertNotEqual(self.judged(
            ("./.wing-commander-pipeline/.github/", "./.github/"),
            (".wing-commander-pipeline", ".github")), 0)

    def test_action_that_calls_claude_is_unproven(self):
        for run, want in (("run: claude -p hi", 3),
                          ("run: |\n        x=1; claude -p hi", 3),
                          ("run: |\n        if claude -p hi; then :; fi", 3),
                          ("run: timeout 9 claude -p hi", 3),
                          ('run: "$HOME/.local/bin/claude" -p', 3),
                          ("run: npx @anthropic-ai/claude-code -p", 3),
                          ("run: echo  # claude", 3),
                          ("# claude\n      run: echo", 0)):
            with tempfile.TemporaryDirectory() as tmp:
                d = Path(tmp) / ".github" / "actions" / "outer"
                d.mkdir(parents=True)
                (d / "action.yml").write_text(
                    "name: x\nruns:\n  using: composite\n  steps:\n"
                    "    - shell: bash\n      " + run + "\n",
                    encoding="utf-8")
                self.assertEqual(after.verdict(
                    _text("precond-recheckout-ok.yml").replace(
                        "wing-commander-agent-verdict", "outer"),
                    "run", "Use the pipeline", tmp), want, run)

    def test_line_that_cannot_be_read_is_unproven(self):
        self.assertEqual(self.judged(
            (self.USE, "      - {uses: actions/checkout@v7}\n" + self.USE)),
            3)
        # inputs an expression sets, in either checkout
        for which in (0, -1):
            self.assertEqual(self.judged((
                self.REF, self.REF
                + '          "${{ insert }}": ${{ inputs.x }}\n', which)), 3)
        # a dash with no key after it, and a quoted `steps:` key
        self.assertEqual(self.judged(
            (self.USE, "      -  # note\n        uses: actions/checkout@v7\n"
             + self.USE)), 3)
        self.assertEqual(self.judged(
            ("permissions: {}\n",
             'permissions: {}\nenv:\n  "steps": x\n')), 3)

    def test_unknown_job_or_step_is_unevaluable(self):
        ok = _text("precond-recheckout-ok.yml")
        self.assertEqual(after.verdict(ok, "nope", "Use the pipeline"), 2)
        self.assertEqual(after.verdict(ok, "run", "nope"), 2)
        self.assertEqual(after.main(["--workflow", "nope.yml", "--job", "a",
                                     "--step", "b"]), 2)

    def test_passes_on_the_real_post_agent_steps(self):
        flows = self.ROOT + "/.github/workflows/"
        for name, job, step in (
                ("clarify.yml", "clarify", "Record agent-ran signal"),
                ("clarify.yml", "clarify", "Compute agent run verdict"),
                ("auto-update-spec-kit.yml", "evaluate-path",
                 "Compute agent run verdict"),
                ("auto-update-spec-kit.yml", "e2e-agent",
                 "Record agent-ran signal"),
                ("auto-update-spec-kit.yml", "e2e-agent",
                 "Compute agent run verdict"),
                ("auto-update-spec-kit.yml", "comment-reply",
                 "Compute agent run verdict")):
            self.assertEqual(after.main([
                "--workflow", ".github/workflows/" + name, "--job", job,
                "--step", step]), 0, (name, job, step))
        # scripts run between the second checkout and this one
        self.assertEqual(after.main([
            "--workflow", ".github/workflows/clarify.yml", "--job", "clarify",
            "--step", "Determine failed post-agent step"]), 3)
        # and not once the removal is gone
        with open(flows + "clarify.yml", encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual(after.verdict(
            text.replace(self.RM, "        run: true\n"), "clarify",
            "Record agent-ran signal", self.ROOT), 1)


class ExpressionIsGenerated(unittest.TestCase):
    def test_passes_on_generated_values(self):
        self.assertEqual(
            expr.verdict(_text("precond-expr-title.yml"), "run", "Generated"),
            0)

    def test_fails_on_user_text(self):
        self.assertEqual(
            expr.verdict(_text("precond-expr-title.yml"), "run", "Title"), 1)

    def test_missing_job_unevaluable(self):
        self.assertEqual(
            expr.verdict(_text("precond-expr-title.yml"), "x", "Title"), 2)

    WF = ("on: workflow_dispatch\njobs:\n  run:\n    runs-on: ubuntu-latest\n"
          "    steps:\n{0}")

    def test_only_run_script_is_scanned(self):
        # T-MF111: an expression in `name:`, `if:` or `with:` never reaches
        # the shell, so it does not fail the proof of the run script.
        step = ("      - name: Safe ${{ github.event.issue.title }}\n"
                "        id: safe\n"
                "        if: ${{ github.event.issue.title != 'x' }}\n"
                "        with:\n"
                "          note: ${{ github.event.pull_request.body }}\n"
                "        run: |\n"
                "          echo \"${{ github.run_id }}\"\n")
        text = self.WF.format(step)
        self.assertEqual(expr.verdict(text, "run", "safe"), 0)

    def test_env_feeding_script_must_be_generated(self):
        bad = ("      - name: S\n"
               "        env:\n"
               "          TITLE: ${{ github.event.issue.title }}\n"
               "        run: echo \"${{ github.sha }} $TITLE\"\n")
        self.assertEqual(expr.verdict(self.WF.format(bad), "run", "S"), 1)
        good = bad.replace("github.event.issue.title", "github.run_id")
        self.assertEqual(expr.verdict(self.WF.format(good), "run", "S"), 0)
        inline = ("      - name: S\n"
                  "        env: {TITLE: \"${{ github.head_ref }}\"}\n"
                  "        run: echo \"${{ github.sha }} $TITLE\"\n")
        self.assertEqual(expr.verdict(self.WF.format(inline), "run", "S"), 1)

    def test_quoted_env_key_is_read(self):
        # a quoted `"env":` is the same key as the plain one
        for q in ('"env"', "'env'"):
            bad = ("      - name: S\n"
                   "        " + q + ":\n"
                   "          TITLE: ${{ github.event.issue.title }}\n"
                   "        run: echo \"${{ github.sha }} $TITLE\"\n")
            self.assertEqual(expr.verdict(self.WF.format(bad), "run", "S"), 1)

    def test_run_block_comment_line_is_scanned(self):
        # A `#` line inside the run block is script text GitHub still
        # expands, so it is scanned.
        step = ("      - name: S\n"
                "        run: |\n"
                "          # ${{ github.event.issue.title }}\n"
                "          echo \"${{ github.sha }}\"\n")
        self.assertEqual(expr.verdict(self.WF.format(step), "run", "S"), 1)

    def test_step_without_run_script_unevaluable(self):
        # T-MF163: a `uses:` step, or a `run:` that is missing or empty,
        # has no script to prove: 2 (unevaluable), never 1.
        uses = ("      - name: S\n"
                "        uses: actions/checkout@v4\n"
                "        with:\n"
                "          ref: ${{ github.head_ref }}\n")
        self.assertEqual(expr.verdict(self.WF.format(uses), "run", "S"), 2)
        empty = "      - name: S\n        run: \"\"\n"
        self.assertEqual(expr.verdict(self.WF.format(empty), "run", "S"), 2)
        bare = "      - name: S\n        run:\n      - name: T\n        run: x\n"
        self.assertEqual(expr.verdict(self.WF.format(bare), "run", "S"), 2)
        block = "      - name: S\n        run: |\n      - name: T\n        run: x\n"
        self.assertEqual(expr.verdict(self.WF.format(block), "run", "S"), 2)
        bad = ("      - name: S\n"
               "        run: echo \"${{ github.event.issue.title }}\"\n")
        self.assertEqual(expr.verdict(self.WF.format(bad), "run", "S"), 1)
        self.assertEqual(
            expr.verdict(_text("precond-expr-title.yml"), "run", "Generated"),
            0)


if __name__ == "__main__":
    unittest.main()
