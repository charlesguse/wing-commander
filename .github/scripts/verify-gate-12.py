#!/usr/bin/env python3
"""Self-test for lint-workflows.yml's Gate 12.

Gate 12 asserts that every `gh`/API call a workflow makes runs under a token
whose permissions actually cover what it touches — the class of defect
behind spec 005's `gh workflow run` 403 and
specs/033-pr-conversation-commands T062/T063 (a `gh run cancel`/`gh run
list` pair that inherited the App token, which per docs/setup.md has no
Actions permission, and 403'd; T062's variant went further and reported that
403 to a maintainer as an "already completed" outcome). All three were found
by accident — a maintainer noticing a stall, not a check — and T062/T063
survived five pipeline cycles, a full quickstart desk-check, and three
rounds of executing the shipped shell against synthetic inputs first.

A gate that never fires is indistinguishable from one whose detection logic
is broken (gate 5 exists because that already happened once — a verifier sat
green for weeks checking a filter that did not ship). So this script runs
the SHIPPED gate, verify-gate-12-token-permissions.py, and the shared
locator it reads `run:` blocks with, wc_gh_callsites.py (specs/113-gh-
callsite-locator), five ways:

  1. fixtures: synthetic workflow trees that each carry one known-bad call
     (or one known-fine one) and an assertion on the verdict, including
     what the error text names (FIXTURES);
  2. the locator on its own, snippet by snippet, including the mention/call
     boundary of each clause of the authoring rule (LOCATOR_CASES);
  3. the acceptance corpus: the 183 scenarios of the closed PR #969
     (gate-12-corpus.json). Each one #969 expected to fail still fails; the
     only verdict that may change is pass -> disallowed, and only where the
     scenario says `changed_from_969` (FR-014);
  4. a seeded differential against real bash: generated scripts run under a
     stub `gh` that records its argv, and every invocation bash actually ran
     must be one the locator found or rejected as disallowed (FR-015, SC-001);
  5. a mutation: a locator that calls a real call a mention must turn the
     corpus red (FR-016).

Usage: python3 .github/scripts/verify-gate-12.py
"""
import concurrent.futures
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "gate-12-fuzz"))
import wc_gh_callsites as loc  # noqa: E402
import wc_shell_harness as harness  # noqa: E402

GATE = os.path.join(HERE, "verify-gate-12-token-permissions.py")
LOCATOR = os.path.join(HERE, "wc_gh_callsites.py")
# The locator and the gate read moved step bodies through this module, so
# a mutant's directory carries it too.
STEP_SCRIPTS = os.path.join(HERE, "wc_workflow_step_scripts.py")
CORPUS = os.path.join(HERE, "gate-12-corpus.json")
FUZZ_DIR = os.path.join(HERE, "gate-12-fuzz")

_N = chr(10)

# One scenario runs in well under a second; a gate still running after this
# long is not terminating in time, which on the real fleet is a CI job that
# hangs until its timeout instead of failing.
CASE_TIMEOUT_S = 30
# The differential's fixed seed range and size: bounded CI time (FR-015).
FUZZ_SEED, FUZZ_COUNT = 969, 400
# Scenarios the mutation check replays; enough that one real call among them
# is certain to be among the ones the mutated locator hides.
MUTATION_SAMPLE = 12

AUTHORING_RULE = "Authoring rule for `gh` call sites"

# ---------------------------------------------------------------- fixtures
#
# Kept deliberately tiny and self-contained rather than mutating the real
# fleet: the real files change for unrelated reasons, and a self-test that
# breaks on every unrelated edit gets deleted rather than fixed.

DOCS_OK = """\
## 1. Create the wing-commander-bot GitHub App

1. GitHub -> Settings

2. **Repository permissions**:
   - Contents: **Read and write**
   - Issues: **Read and write**
   - Pull requests: **Read and write**
   - Everything else: No access
"""

APP_ENV = 'GH_TOKEN: ${{ steps.ctx.outputs.token }}'
DEFAULT_ENV = 'GH_TOKEN: ${{ github.token }}'

ACTIONS_WRITE = "      actions: write\n"
ISSUES_READ = "      issues: read\n"


def wf(run_body, job_perms="", job_env="", name="w"):
    perms = f"    permissions:\n{job_perms}" if job_perms else ""
    env = f"    env:\n{job_env}" if job_env else ""
    return (f"name: {name}\n"
            f"on:\n  workflow_dispatch: {{}}\n"
            f"jobs:\n  work:\n    runs-on: ubuntu-latest\n{perms}{env}"
            f"    steps:\n      - name: step\n        env:\n"
            f"{run_body}\n")


def step(env_lines, run_lines):
    env = "".join(f"          {l}\n" for l in env_lines)
    run = "        run: |\n" + "".join(f"          {l}\n" for l in run_lines)
    return env + run


def mkcase(job_perms, job_env, env_lines, run_lines, docs=DOCS_OK):
    return {
        ".github/workflows/w.yml": wf(step(env_lines, run_lines),
                                      job_perms=job_perms, job_env=job_env),
        "docs/setup.md": docs,
    }


# With one env line and no job permissions, `wf` puts the step's first run
# line on line 12 of w.yml; a failure must name exactly that line (FR-005).
FIRST_RUN_LINE = 12
DISALLOWED = "gh call in a form Gate 12 cannot verify"
MIN_EXACT_PERCENT = 25   # differential: share of invocations matched exactly
UNUSED_COMPOSITE = {
    ".github/actions/wing-commander-probe/action.yml":
        "name: probe" + _N + "description: fixture" + _N + "runs:" + _N +
        "  using: composite" + _N + "  steps:" + _N + "    - name: Render" + _N +
        "      shell: bash" + _N + "      run: |" + _N +
        "        gh issue view 5" + _N,
    "docs/setup.md": DOCS_OK,
}
BIG_HEREDOC = ["cat <<'EOF'"] + ["a b c"] * 60000 + ["EOF", "gh issue view 5"]

def mint_case(perm_lines):
    """A workflow whose one step mints an App token asking for `perm_lines`."""
    body = "".join(f"          {l}\n" for l in perm_lines)
    return {
        ".github/workflows/w.yml":
            "name: w\non:\n  workflow_dispatch: {}\njobs:\n  work:\n"
            "    runs-on: ubuntu-latest\n    steps:\n"
            "      - name: mint\n        id: app\n"
            "        uses: actions/create-github-app-token@v3\n        with:\n"
            "          client-id: x\n          private-key: y\n" + body,
        "docs/setup.md": DOCS_OK,
    }


REGISTER = ".github/scripts/gate-12-comment-target-waivers.json"
COMMENT_POST = 'gh api -X POST "repos/${REPO}/issues/${PR}/comments" -F body=@r.md'


def narrowed_case(perm_lines, run_lines, register=None, token_env=True):
    """A job that mints an App token asking for `perm_lines` (none: the
    installation's whole grant) and a step `post` that runs `run_lines`
    with it, plus COMMENT_TARGET_REGISTER entries `register` as
    (job, step, target) when given (bl-ea0caba2)."""
    perms = "".join(f"          {l}\n" for l in perm_lines)
    env = ("          GH_TOKEN: ${{ steps.app.outputs.token }}\n" if token_env
           else "          T: ${{ steps.app.outputs.token }}\n")
    files = {
        ".github/workflows/w.yml":
            "name: w\non:\n  workflow_dispatch: {}\njobs:\n  record:\n"
            "    runs-on: ubuntu-latest\n    steps:\n"
            "      - name: mint\n        id: app\n"
            "        uses: actions/create-github-app-token@v3\n        with:\n"
            "          client-id: x\n          private-key: y\n" + perms +
            "      - name: post\n        env:\n" + env +
            "          REPO: o/r\n          PR: '5'\n        run: |\n" +
            "".join(f"          {l}\n" for l in run_lines),
        "docs/setup.md": DOCS_OK,
    }
    if register is not None:
        files[REGISTER] = json.dumps({"waivers": [
            {"file": ".github/workflows/w.yml", "job": job, "step": st,
             "target": target, "issue": "#889", "reason": "fixture"}
            for job, st, target in register]})
    return files


def narrowed_composite_case(perm_lines):
    """The same narrowed mint, its token handed to a composite whose step
    makes the call (category D): the narrowing follows the token."""
    perms = "".join(f"          {l}\n" for l in perm_lines)
    return {
        ".github/workflows/w.yml":
            "name: w\non:\n  workflow_dispatch: {}\njobs:\n  record:\n"
            "    runs-on: ubuntu-latest\n    steps:\n"
            "      - name: mint\n        id: app\n"
            "        uses: actions/create-github-app-token@v3\n        with:\n"
            "          client-id: x\n          private-key: y\n" + perms +
            "      - name: call\n        uses: ./.github/actions/probe\n"
            "        with:\n          token: ${{ steps.app.outputs.token }}\n",
        ".github/actions/probe/action.yml":
            "name: probe\ndescription: fixture\ninputs:\n  token:\n"
            "    description: t\nruns:\n  using: composite\n  steps:\n"
            "    - name: view\n      shell: bash\n      env:\n"
            "        GH_TOKEN: ${{ inputs.token }}\n      run: |\n"
            "        gh pr view 5\n",
        "docs/setup.md": DOCS_OK,
    }


ISSUES_W = "permission-issues: write"
PRS_W = "permission-pull-requests: write"
PRS_R = "permission-pull-requests: read"
RECORD_PR = [("record", "post", "pull-request")]

# name, files, expect_fail, must_mention
FIXTURES = [
    # --- US1: allowed forms are checked ---------------------------------
    ("a statement-level call is checked: App-token `gh run cancel` fails, "
     "naming file and line",
     mkcase("", "", [APP_ENV], ['gh run cancel "$RUN_ID"']),
     True, ("run cancel", "App token", f".github/workflows/w.yml :: work / step")),

    ("a gh call named in a `shell: python` step is not read as bash",
     {".github/workflows/w.yml": wf(step([APP_ENV], ['import subprocess',
                                                      'subprocess.run(["gh", "run", "cancel", "1"])']
                                         ).replace("        run: |",
                                                   "        shell: python\n        run: |")),
      "docs/setup.md": DOCS_OK},
     False, ()),

    ("a gh call in a step with a non-python, non-bash `shell:` is still checked",
     {".github/workflows/w.yml": wf(step([APP_ENV], ['gh run cancel "$RUN_ID"']
                                         ).replace("        run: |",
                                                   "        shell: pwsh\n        run: |")),
      "docs/setup.md": DOCS_OK},
     True, ("run cancel", "App token")),

    ("a partly quoted owner/repo in a gh api path is still this repository",
     mkcase("", "", [APP_ENV],
            ['gh api -X POST repos/"$GITHUB_REPOSITORY"/actions/runs/1/cancel']),
     True, ("App token",)),

    ("a single-quoted piece of a gh api path is still this repository",
     mkcase("", "", [APP_ENV],
            ["gh api -X POST 'repos/'\"$GITHUB_REPOSITORY\"'/actions/runs/1/cancel'"]),
     True, ("App token",)),

    ("a single-quoted gh api path held in a variable is still this repository",
     mkcase("", "", [APP_ENV],
            ["P='repos/{owner}/{repo}/actions/runs/1/cancel'",
             'gh api -X POST "$P"']),
     True, ("App token",)),

    ("a lower-case method is a write, so the App token is needed",
     mkcase("", "", [APP_ENV],
            ['gh api -X post repos/"$GITHUB_REPOSITORY"/actions/runs/1/cancel']),
     True, ("App token",)),

    ("a named fd redirect is not the path of the call",
     mkcase("", "", [APP_ENV],
            ['gh api {fd}>/dev/null -X POST repos/"$GITHUB_REPOSITORY"/actions/runs/1/cancel']),
     True, ("App token",)),

    ("a redirect's fd number is not an argument of the call",
     mkcase("", "", [APP_ENV],
            ["gh api 2>/dev/null -X POST repos/\"$GITHUB_REPOSITORY\"/actions/runs/1/cancel"]),
     True, ("App token",)),

    ("a gh api with no endpoint path is not blamed on the subcommand table",
     mkcase("", "", [APP_ENV], ["gh api -X GET"]),
     True, ("endpoint path",)),

    ("a variable method glued to -X is a variable method, not a dynamic flag",
     mkcase("", "", [APP_ENV],
            ['gh api -X"$M" repos/"$GITHUB_REPOSITORY"/actions/runs/1/cancel']),
     True, ("method",)),

    ("a disallowed call in a job named like a YAML boolean names its own line",
     {".github/workflows/w.yml": wf(step([APP_ENV], ["echo x", "`gh api x`"])
                                    ).replace("  work:", "  on:"),
      "docs/setup.md": DOCS_OK},
     True, (f".github/workflows/w.yml:{FIRST_RUN_LINE + 1}:",)),

    ("a GH_TOKEN= prefix wins over the step's token",
     mkcase(ACTIONS_WRITE, "", [APP_ENV, "DISPATCH: ${{ github.token }}"],
            ['GH_TOKEN="$DISPATCH" gh run cancel "$RUN_ID"']),
     False, ()),

    ("a call as the first command of a one-level $( ) is checked",
     mkcase("", "", [APP_ENV], ['r="$(gh run list -R "$REPO")"']),
     True, ("run list", "App token")),

    # --- US1: unprovable forms fail closed, naming file:line and the rule --
    ("backticks: a call inside them fails closed",
     mkcase("", "", [APP_ENV], ["x=`gh issue view 5`"]),
     True, (DISALLOWED, "(backtick)", AUTHORING_RULE,
            f".github/workflows/w.yml:{FIRST_RUN_LINE}:")),

    ("a nested $( $( ) ) fails closed",
     mkcase("", "", [APP_ENV], ['x="$(echo "$(gh issue view 5)")"']),
     True, (DISALLOWED, "(nested-substitution)", AUTHORING_RULE)),

    ("a $( ) whose gh is not its first command fails closed",
     mkcase("", "", [APP_ENV], ['x="$(cd /tmp && gh issue view 5)"']),
     True, (DISALLOWED, "(substitution-not-first)")),

    ("a variable subcommand fails closed",
     mkcase("", "", [APP_ENV], ['gh "$VERB" list']),
     True, (DISALLOWED, "(variable-subcommand)")),

    ("a variable second subcommand word fails closed",
     mkcase("", "", [APP_ENV], ['gh issue "$ACTION" 5']),
     True, (DISALLOWED, "(variable-subcommand)")),

    ("a variable `gh api` method fails closed",
     mkcase("", "", [APP_ENV], ['gh api -X "$M" "repos/$REPO/issues/1"']),
     True, (DISALLOWED, "(variable-method)")),

    ("a wrapper before gh fails closed",
     mkcase("", "", [APP_ENV], ["env FOO=1 gh issue view 5"]),
     True, (DISALLOWED, "(unquoted-wrapper)")),

    ("a gh inside an unquoted heredoc body fails closed",
     mkcase("", "", [APP_ENV], ["cat <<EOF", "gh issue view 5", "EOF"]),
     True, (DISALLOWED, "(unquoted-heredoc)")),

    ("an ANSI-C quoted gh fails closed",
     mkcase("", "", [APP_ENV], ["echo $'gh issue view 5'"]),
     True, (DISALLOWED, "(ansi-c)")),

    ("a case arm inside $( ) fails closed",
     mkcase("", "", [APP_ENV],
            ['x="$(case "$a" in b) gh issue view 5;; esac)"']),
     True, (DISALLOWED, "(case-arm)")),

    ("a double-quoted string holding $( ) and the word gh fails closed",
     mkcase("", "", [APP_ENV], ['echo "gh totallynew thing $(date)"']),
     True, (DISALLOWED, "(quoted-substitution)")),

    ("a gh in ${...} fails closed",
     mkcase("", "", [APP_ENV], ['x="${Y:-$(gh issue view 5)}"']),
     True, (DISALLOWED, "(param-expansion)")),

    ("any gh word in a string a shell runs fails closed, quoted or not",
     mkcase("", "", [APP_ENV], ["docker run --rm img sh -c 'echo \"gh is missing\"'"]),
     True, (DISALLOWED, "(unquoted-wrapper)")),

    ("a string a shell runs with no gh word in it passes untouched",
     mkcase("", "", [APP_ENV], ["docker run --rm img sh -c 'command -v git'"]),
     False, ()),

    ("a variable command word fails closed where a stray gh is named",
     mkcase("", "", [APP_ENV], ["GH=gh", '"$GH" issue view 5']),
     True, (DISALLOWED, "(dynamic-command)")),

    ("an unterminated quote hides nothing: the rest fails closed",
     mkcase("", "", [APP_ENV], ["echo 'oops", "gh issue view 5"]),
     True, (DISALLOWED, "(unterminated-quote)")),

    # --- US1: provable mentions pass (even of calls the gate would reject) --
    ("a quoted mention of an unrecognised subcommand is not a call",
     mkcase("", "", [APP_ENV], ['echo "run gh totallynew thing first"']),
     False, ()),

    ("a single-quoted mention is not a call",
     mkcase("", "", [APP_ENV], ["echo 'gh totallynew thing'"]),
     False, ()),

    ("a comment mention is not a call, trailing or whole-line",
     mkcase("", "", [APP_ENV],
            ["# gh totallynew thing", "true # gh totallynew thing"]),
     False, ()),

    ("a quoted-delimiter heredoc body mention is not a call",
     mkcase("", "", [APP_ENV],
            ["cat <<'EOF'", "gh totallynew thing", "EOF"]),
     False, ()),

    ("words that merely contain gh are not calls: ghost, gh-pages, .github",
     mkcase("", "", [APP_ENV],
            ["git push origin gh-pages", "ghost run", "ls .github/gh"]),
     False, ()),

    ("an Actions expression is opaque text, not shell",
     mkcase("", "", [APP_ENV],
            ['echo "${{ github.event.name }} gh totallynew"']),
     False, ()),

    ("a line continuation joins the call's words: `gh \\\\\\n run cancel`",
     mkcase("", "", [APP_ENV], ["gh \\", "  run cancel 5"]),
     True, ("run cancel", "App token")),

    ("a large quoted heredoc is skipped in linear time and the gh after it "
     "is still checked",
     mkcase("", "", [APP_ENV], BIG_HEREDOC),
     False, ()),

    # --- US1: every other failure branch -----------------------------------
    ("an unresolvable token fails",
     mkcase("", "", [APP_ENV], ['GH_TOKEN="$UNSET" gh issue view 5']),
     True, ("could not resolve",)),

    ("an unknown subcommand fails",
     mkcase("", "", [APP_ENV], ["gh totallynew thing"]),
     True, ("totallynew", "SUBCOMMAND_PERMS")),

    ("an unknown `gh api` path category fails",
     mkcase("", "", [APP_ENV], ['gh api "repos/$REPO/zzzunknown/1"']),
     True, ("zzzunknown", "API_CATEGORY_PERM")),

    ("a composite that calls gh but is used by no workflow fails",
     UNUSED_COMPOSITE, True, ("no workflow under",)),

    ("the authoring-rule section the failures point at must exist",
     {**mkcase("", "", [APP_ENV], ['gh issue view 5']),
      "CONTRIBUTING.md": "# Contributing\n"},
     True, (f"no `### {AUTHORING_RULE}` section",)),

    # --- the #889 gaps, each by name ---------------------------------------
    ("gap: glued method flags `-XPOST` are a write",
     mkcase(ISSUES_READ, "", [DEFAULT_ENV],
            ['gh api -XPOST "repos/$REPO/issues/1/comments" -f body=x']),
     True, ("issues", "write")),

    ("gap: `--method=POST` is a write",
     mkcase(ISSUES_READ, "", [DEFAULT_ENV],
            ['gh api --method=POST "repos/$REPO/issues/1/comments" -f body=x']),
     True, ("issues", "write")),

    ("gap: an unquoted Actions expression in a `gh api` value is not one "
     "word, so it fails closed instead of hiding a method",
     mkcase(ISSUES_READ, "", [DEFAULT_ENV],
            ['gh api -X POST "repos/${GITHUB_REPOSITORY}/issues/1/comments" '
             '-f body=${{ inputs.a || inputs.b }}']),
     True, (DISALLOWED, "(dynamic-flag)")),

    ("gap: ... while the same expression quoted is one word and the write "
     "is checked",
     mkcase(ISSUES_READ, "", [DEFAULT_ENV],
            ['gh api -X POST "repos/${GITHUB_REPOSITORY}/issues/1/comments" '
             '-f body="${{ inputs.a || inputs.b }}"']),
     True, ("issues", "write")),

    ("gap: separators in escaped backticks end nothing of the call",
     mkcase(ISSUES_READ, "", [DEFAULT_ENV],
            ['x=`gh api "repos/$REPO/issues/1/comments" -f body=\\`a;b\\` -X POST`']),
     True, (DISALLOWED, "(backtick)")),

    # --- category E: scopes asked of the App at mint time (run 45614694181)
    ("a mint asking the App for a scope docs/setup.md does not grant fails, "
     "naming the scope",
     mint_case(["permission-actions: read", "permission-contents: read"]),
     True, ("permission-actions: read", "422", "w.yml :: work / mint")),

    ("a mint asking for write where docs/setup.md grants only read fails",
     {**mint_case(["permission-issues: write"]),
      "docs/setup.md": DOCS_OK.replace("Issues: **Read and write**", "Issues: **Read-only**")},
     True, ("permission-issues: write",)),

    ("a mint whose level is an expression cannot be checked and fails",
     mint_case(["permission-issues: ${{ inputs.level }}"]),
     True, ("cannot check",)),

    ("a mint asking only for granted scopes passes",
     mint_case(["permission-contents: read", "permission-issues: write",
                "permission-pull-requests: read"]),
     False, ()),

    # --- a call is checked against its own mint's narrowed grant
    # (bl-ea0caba2: the shared reviewer's record, T044 run 45628429265) ---
    ("narrowed: the pre-#1242 record (issues: write, pull-requests: read) "
     "commenting on issue-or-PR N fails, naming the scope it lacks",
     narrowed_case([ISSUES_W, PRS_R], [COMMENT_POST]),
     True, ("record / post", "narrows it to", "('pull-requests', 'write')",
            "403", REGISTER)),

    ("narrowed: ... and still fails when the register says N is a pull request",
     narrowed_case([ISSUES_W, PRS_R], [COMMENT_POST], register=RECORD_PR),
     True, ("('pull-requests', 'write')", "a pull-request per")),

    ("narrowed: the post-#1242 record (issues and pull-requests write) passes "
     "with no register entry",
     narrowed_case([ISSUES_W, PRS_W], [COMMENT_POST]),
     False, ()),

    ("narrowed: today's record (pull-requests: write only, #1400) passes once "
     "the register says N is a pull request",
     narrowed_case([PRS_W], [COMMENT_POST], register=RECORD_PR),
     False, ()),

    ("narrowed: ... and fails without that entry, since N may be an issue",
     narrowed_case([PRS_W], [COMMENT_POST]),
     True, ("('issues', 'write')", "an issue or a pull request", REGISTER)),

    ("narrowed: an issue-only entry needs issues: write and nothing else",
     narrowed_case([ISSUES_W], [COMMENT_POST],
                   register=[("record", "post", "issue")]),
     False, ()),

    ("narrowed: an issue-only entry under a pull-requests-only mint fails",
     narrowed_case([PRS_W], [COMMENT_POST],
                   register=[("record", "post", "issue")]),
     True, ("('issues', 'write')",)),

    ("narrowed: a call outside the mint's inputs fails though the "
     "installation grants it",
     narrowed_case([ISSUES_W], ["gh pr view 5"]),
     True, ("gh pr view", "narrows it to", "('pull-requests', 'read')")),

    ("narrowed: the token followed through a per-command GH_TOKEN prefix",
     narrowed_case([ISSUES_W], ['GH_TOKEN="$T" gh pr view 5'], token_env=False),
     True, ("gh pr view", "narrows it to")),

    ("narrowed: the token followed into a composite through its input",
     narrowed_composite_case([ISSUES_W]),
     True, ("probe/action.yml :: view", "narrows it to")),

    ("narrowed: the same composite passes when the mint asks for the scope",
     narrowed_composite_case([PRS_R]),
     False, ()),

    ("whole grant: a mint with no permission-* input keeps today's check, "
     "so the comment and the PR read pass",
     narrowed_case([], [COMMENT_POST, "gh pr view 5"]),
     False, ()),

    ("narrowed: a comment's own endpoint (issues/comments/ID) is not N's rule",
     narrowed_case([ISSUES_W],
                   ['gh api -X PATCH "repos/${REPO}/issues/comments/9" -f body=x']),
     False, ()),

    ("register: an entry no narrowed-token comment reaches fails as stale",
     narrowed_case([ISSUES_W, PRS_W], ["gh issue view 5"], register=RECORD_PR),
     True, (REGISTER, "matches no")),

    ("register: an entry under a whole-grant token is stale too",
     narrowed_case([], [COMMENT_POST], register=RECORD_PR),
     True, ("matches no",)),

    ("register: a register with no waivers list fails",
     {**narrowed_case([ISSUES_W, PRS_W], [COMMENT_POST]), REGISTER: "[]"},
     True, ('"waivers" list',)),

    ("register: a target that is neither issue nor pull-request fails",
     narrowed_case([PRS_W], [COMMENT_POST],
                   register=[("record", "post", "pr")]),
     True, ("`target` must be",)),

    ("narrowed: a label write sharing the comment's path variable keeps "
     "issues: write, whatever the register says of the comment",
     narrowed_case([PRS_W],
                   ['P="repos/${REPO}/issues/${PR}/labels"',
                    'P="repos/${REPO}/issues/${PR}/comments"',
                    'gh api -X POST "$P" -F body=@r.md'],
                   register=RECORD_PR),
     True, ("('issues', 'write')",)),

    ("register: an entry naming a step whose name two steps share fails",
     (lambda c: {**c, ".github/workflows/w.yml": c[".github/workflows/w.yml"] +
                 "      - name: post\n        env:\n"
                 "          GH_TOKEN: ${{ steps.app.outputs.token }}\n"
                 "          REPO: o/r\n          PR: '6'\n        run: |\n"
                 "          " + COMMENT_POST + "\n"})(
         narrowed_case([PRS_W], [COMMENT_POST], register=RECORD_PR)),
     True, ("2 steps there share",)),

    ("narrowed: a variable last segment under issues/ may be N's comments, "
     "so it needs both scopes, whatever the register says",
     narrowed_case([PRS_W],
                   ['SUB=comments',
                    'gh api -X POST "repos/${REPO}/issues/${PR}/$SUB" -F body=@r.md'],
                   register=RECORD_PR),
     True, ("('issues', 'write')",)),

    ("narrowed: an issues-only mint posting to a variable last segment "
     "under issues/ needs pull-requests: write too",
     narrowed_case([ISSUES_W],
                   ['SUB=comments',
                    'gh api -X POST "repos/${REPO}/issues/${PR}/$SUB" -F body=@r.md']),
     True, ("('pull-requests', 'write')", "an issue or a pull request")),

    ("narrowed: an issues-only mint editing issue $N (a PATCH, not a "
     "comment) passes with issues: write alone",
     narrowed_case([ISSUES_W],
                   ['gh api -X PATCH "repos/${REPO}/issues/${PR}" -f state=closed']),
     False, ()),

    ("narrowed: ... and the shared reviewer's pure comment site still passes "
     "with pull-requests: write alone",
     narrowed_case([PRS_W],
                   ['P="repos/${REPO}/issues/${PR}/comments"',
                    'P="repos/${REPO}/issues/${PR}/comments?per_page=1"',
                    'gh api -X POST "$P" -F body=@r.md'],
                   register=RECORD_PR),
     False, ()),

    ("register: an entry for a composite's step that two call sites run fails",
     {".github/workflows/w.yml":
          "name: w\non:\n  workflow_dispatch: {}\njobs:\n"
          + "".join(
              f"  {j}:\n    runs-on: ubuntu-latest\n    steps:\n"
              "      - name: mint\n        id: app\n"
              "        uses: actions/create-github-app-token@v3\n        with:\n"
              "          client-id: x\n          private-key: y\n"
              f"          {PRS_W}\n"
              "      - name: call\n        uses: ./.github/actions/probe\n"
              "        with:\n          token: ${{ steps.app.outputs.token }}\n"
              for j in ("a", "b")),
      ".github/actions/probe/action.yml":
          "name: probe\ndescription: fixture\ninputs:\n  token:\n"
          "    description: t\nruns:\n  using: composite\n  steps:\n"
          "    - name: post\n      shell: bash\n      env:\n"
          "        GH_TOKEN: ${{ inputs.token }}\n      run: |\n"
          '        gh api -X POST "repos/${GITHUB_REPOSITORY}/issues/5/comments" -f body=x\n',
      REGISTER: json.dumps({"waivers": [
          {"file": ".github/actions/probe/action.yml", "job": None,
           "step": "post", "target": "pull-request", "issue": "#889",
           "reason": "fixture"}]}),
      "docs/setup.md": DOCS_OK},
     True, ("2 workflow call sites run",)),
]

# Gate-source mutations (bl-ea0caba2): each disables one rule of the
# narrowed-grant check in a copy of the SHIPPED gate and names fixtures
# that must then behave wrongly. A needle that is gone fails loudly.
# name, needle, replacement, fixture-name prefixes that must turn red
GATE_MUTATIONS = [
    ("calls checked against the whole installation grant, not the mint's",
     "        if tok_detail is not None:\n            # A mint that names",
     "        if False:\n            # A mint that names",
     ("narrowed: the pre-#1242 record", "narrowed: a call outside")),
    ("the issue-number comment rule never applied",
     "                    and any(may_be_issue_comment_path(p, method) for p in resolved)):",
     "                    and False):",
     ("narrowed: the pre-#1242 record", "narrowed: today's record")),
    ("the register ignored",
     "                entry = COMMENT_TARGETS.get(site)\n",
     "                entry = None\n",
     ("narrowed: today's record",)),
    ("an N of unknown kind needs pull-requests: write only",
     '    None:           frozenset({("issues", "write"), ("pull-requests", "write")}),',
     '    None:           frozenset({("pull-requests", "write")}),',
     ("narrowed: ... and fails without that entry",)),
    ("stale register entries never reported",
     "for key in sorted(set(COMMENT_TARGETS) - COMMENT_TARGETS_USED,",
     "for key in sorted(set(),",
     ("register: an entry no narrowed",)),
    ("a mint's permission-* inputs never read",
     "    if not keys:\n        return None\n",
     "    return None\n",
     ("narrowed: a call outside",)),
    ("a write sharing the comment's path variable loses its own need",
     "                    required |= {(perm_cat, level)}\n",
     "                    pass\n",
     ("narrowed: a label write sharing", "narrowed: a variable last segment")),
    ("a variable last path segment never treated as maybe N's comments",
     '            and rest[1] != "comments" and rest[-1].startswith("$"))',
     '            and False)',
     ("narrowed: an issues-only mint posting to a variable last segment",)),
    ("a variable last path segment treated as maybe N's comments whatever "
     "the method",
     '    return (method == "POST"\n',
     '    return (True\n',
     ("narrowed: an issues-only mint editing issue $N",)),
    ("an entry naming a shared step name never reported",
     "    if STEP_NAME_COUNT.get(key, 0) > 1:",
     "    if False:",
     ("register: an entry naming a step whose name",)),
    ("a composite entry under several callers never reported",
     "    if key[1] is None and COMPOSITE_CALLER_COUNT.get(key[0], 0) > 1:",
     "    if False:",
     ("register: an entry for a composite's step",)),
]

# A mutant that crashes or hangs turns every fixture red without any
# fixture checking the rule, so gate_mutations must not count it as
# caught: this canary crashes the gate and must be reported.
CRASH_CANARY = [
    ("canary: the mutant gate crashes",
     "    if not keys:\n        return None\n",
     '    raise RuntimeError("gate mutant canary")\n',
     ("narrowed: a call outside",)),
    ("canary: the mutant gate does not compile",
     "    if not keys:\n        return None\n",
     "    if not keys:\n        return None)\n",
     ("narrowed: a call outside",)),
]

# ----------------------------------------------------------- locator cases
#
# script, then the (kind, detail) pairs locate() must return in order, where
# detail is the position of an allowed call, `disallowed:<reason>` of a
# rejected one, or the mention clause.

C_ST, C_SUB = ("call", "statement"), ("call", "subst_first")


def dis(reason):
    return ("call", "disallowed:" + reason)


def men(clause):
    return ("mention", clause)


LOCATOR_CASES = [
    ("statement", "gh issue view 5", [C_ST]),
    ("a url that names gh is not a gh a lone $CMD may run",
     'echo https://github.com/cli/gh\n"$CMD" x', []),
    ("after a separator", "true; gh a b && gh c d | gh e f", [C_ST] * 3),
    ("after then/do/!", "if ! gh a b; then gh c d; fi", [C_ST] * 2),
    ("first command of a substitution", 'x="$(gh issue view 5)"', [C_SUB]),
    ("first of a pipeline in a substitution", "x=$(gh api x | jq .)", [C_SUB]),
    ("process substitution", "mapfile -t a < <(gh issue list)", [C_SUB]),
    ("GH_TOKEN prefix", 'GH_TOKEN="$T" gh run list', [C_ST]),
    ("timeout prefix", 'x="$(timeout "$T" gh issue view 5)"', [C_SUB]),
    ("other assignment prefix", "GH_REPO=x gh issue view 5",
     [dis("unsupported-prefix")]),
    ("backticks", "x=`gh issue view 5`", [dis("backtick")]),
    ("double-quoted backticks", 'x="`gh issue view 5`"', [dis("backtick")]),
    ("nested substitution", 'x="$(echo "$(gh issue view 5)")"',
     [dis("nested-substitution")]),
    ("not first in substitution", "x=$(cd d && gh issue view 5)",
     [dis("substitution-not-first")]),
    ("variable subcommand", 'gh "$V" list', [dis("variable-subcommand")]),
    ("variable verb two", 'gh issue "$A"', [dis("variable-subcommand")]),
    ("variable api method", 'gh api -X "$M" x', [dis("variable-method")]),
    ("glued api method is literal", "gh api -XPOST x", [C_ST]),
    ("wrapper", "env gh issue view 5", [dis("unquoted-wrapper")]),
    ("command -v is not a wrapper call", "command -v gh", []),
    ("which / echo are not calls", "which gh; echo gh", []),
    ("single-quoted mention", "echo 'gh issue view'", [men("quoted")]),
    ("double-quoted mention", 'echo "gh issue view"', [men("quoted")]),
    ("quote with $( ) is not a mention", 'echo "gh $(date)"',
     [dis("quoted-substitution")]),
    ("quote with backtick is not a mention", 'echo "gh `date`"',
     [dis("quoted-substitution")]),
    ("quote with ${} only is a mention", 'echo "gh ${X}"', [men("quoted")]),
    ("comment", "# gh issue view", [men("comment")]),
    ("trailing comment", "true # gh issue view", [men("comment")]),
    ("# inside a word is no comment", "echo a#gh", []),
    ("quoted heredoc", "cat <<'EOF'\ngh x\nEOF", [men("quoted-heredoc")]),
    ("double-quoted delimiter", 'cat <<"EOF"\ngh x\nEOF', [men("quoted-heredoc")]),
    ("backslash delimiter", "cat <<\\EOF\ngh x\nEOF", [men("quoted-heredoc")]),
    ("unquoted heredoc", "cat <<EOF\ngh x\nEOF", [dis("unquoted-heredoc")]),
    ("tab-stripped heredoc", "cat <<-'EOF'\n\tgh x\n\tEOF\ngh a b",
     [men("quoted-heredoc"), C_ST]),
    ("heredoc then call", "cat <<'EOF' | jq .\ngh x\nEOF\ngh a b",
     [men("quoted-heredoc"), C_ST]),
    ("two heredocs on a line", "cat <<'A' <<'B'\ngh 1\nA\ngh 2\nB\ngh a b",
     [men("quoted-heredoc"), men("quoted-heredoc"), C_ST]),
    ("heredoc inside a substitution", 'x="$(cat <<\'E\'\ngh x\nE\n)"\ngh a b',
     [men("quoted-heredoc"), C_ST]),
    ("unterminated heredoc", "cat <<'EOF'\ngh x", [dis("unterminated-heredoc")]),
    ("here-string", 'cat <<< "gh x"', [men("quoted")]),
    ("shift is no heredoc", "echo $(( 1 << 2 )) && gh a b", [C_ST]),
    ("arithmetic command shift", "(( A = 1 << 2 )); gh a b", [C_ST]),
    ("ANSI-C", "echo $'gh x'", [dis("ansi-c")]),
    ("unterminated ANSI-C ending in gh", "echo $'x gh", [dis("ansi-c")]),
    ("gh as a ${} default in command position", "${X:-gh} api x -X DELETE",
     [dis("dynamic-command")]),
    ("a quoted ${:-} default holding gh is no call", 'echo "${D:-gh gave nothing}"', []),
    ("gh as a ${:+} alternate, one token", "${X:+gh} api x", [dis("dynamic-command")]),
    # #889 (found by the code review of #1004): `bash ""` names an empty
    # script path (bash exits 127), so the quoted heredoc is no shell's stdin.
    ("an empty operand is a script path, so the shell reads no stdin",
     "bash \"\" <<'E'\ngh api x -X DELETE\nE", [men("quoted-heredoc")]),
    # #889 (found by the code review of #1004): `:+gh` and `:-gh` read alike,
    # in a quoted argument (data: no token) and as a command word.
    ("a quoted ${:+} or ${:-} holding gh is data either way",
     'echo "${D:+gh}" "${D:-gh}" ${D:+gh}; echo "${D:+gh gave nothing}"', []),
    ("a ${:+} or ${:-} command word holding gh is a call either way",
     '"${D:+gh}" api x; "${D:-gh}" api x', [dis("dynamic-command")] * 2),
    ("a gh a ${} value carries into a variable is no proof for a lone $CMD",
     'C=${X:-gh}; $C api x -X DELETE\nC=${X:+"gh"}; "$C" api x',
     [dis("dynamic-command"), men("quoted"), dis("dynamic-command")]),
    ("a ${} gh after a quote the scanner cannot place is unprovable",
     "echo ${X:-'gh api x'}", [dis("unparsed-expansion")]),
    ("gh as a ${} default behind a wrapper", "sudo ${X:-gh} api x",
     [dis("unquoted-wrapper")]),
    ("a ${} word holding gh anywhere is unprovable",
     "${X:-gh}/x api; ${GH:-${HOME}/bin/gh} api; sudo ${G:-${D}/gh} a; ${X:-gh}${Y:-} a",
     [dis("dynamic-command"), dis("dynamic-command"), dis("unquoted-wrapper"),
      dis("dynamic-command")]),
    ("a quoted gh behind a wrapper is a call", 'sudo "gh" api x',
     [dis("unquoted-wrapper")]),
    ("gh as a quoted or nested ${} default", '${X:-"gh"} api x; ${X:-${Y:-gh}} a',
     [dis("dynamic-command")] * 2),
    ("gh split across a ${} boundary in command position",
     '${X:-g}h api x -X DELETE; g${Y} api x; ${X}${Y} a; "${X:-g}h" api x; '
     'sudo ${X:-g}h api x; echo ${X:-g}h; "${X}"hx a; "${X}"g a',
     [dis("dynamic-command")] * 4 + [dis("unquoted-wrapper")]),
    ("an unquoted expansion may split off a gh word", "${X}hx a; ${X}g a; $X/x a",
     [dis("dynamic-command")] * 3),
    ("gh split across any expansion or after a path",
     "g$X api x; $(printf g)h api x; `echo g`h api x; $'g'h api x; "
     "/usr/bin/g${X} api x; ${HOME}/bin/g${X:-h} api x; $HOME/bin/gh api x; "
     '"$HOME/bin/gh" api x; $(printf g)$(printf h) api x; h$X a',
     [dis("dynamic-command")] * 10),
    ("a dynamic command word's arguments may be its command",
     '"$PY" s.py "${FILE}"; "$PY" s.py g$F; '
     '"$SCRIPT_DIR/run.sh" a; sudo cp "$F.bak" x', [dis("dynamic-command")]),
    ("a gh directory on PATH runs nothing by itself", "env PATH=/x/gh make", []),
    # A lone `$CMD` command word may hold a `gh` the script names outside a
    # call or a mention, so each one is a disallowed call where one exists.
    ("a lone $CMD may run a gh the script names",
     'GH=gh; $GH api x -X POST; set -- gh api x; "$@"; X=/usr/bin/gh; $X api x; '
     'eval "$(echo gh api x)"',
     [dis("dynamic-command")] * 5 + [dis("unquoted-wrapper")]),
    ("a lone $CMD with no gh named elsewhere is not checked",
     '$PY x.py; echo "gh"; # gh', [men("quoted"), men("comment")]),
    ("any word of a literal wrapper may be its command (operands come first)",
     "sudo timeout 5s /usr/bin/gh api x; flock /tmp/l ${X:-g}h api x; "
     "taskset 0x1 g$X api x; sudo ln -s /opt/gh/bin/gh /usr/local/bin/gh",
     [dis("unquoted-wrapper")] * 6),
    ("gh spelled by a brace list, an ANSI-C or a locale string",
     "{gh,} api x; {,/usr/bin/gh} api x; $'\\x67h' api x; $'\\147h' api x; "
     '$"gh" api x; {1..3} a; echo {a,b}',
     [dis("dynamic-command")] * 4 + [C_ST, dis("dynamic-command")]),
    ("a shell string handed to eval or a wrapper fails on gh, even spelled across "
     "quotes or an expansion",
     "eval 'g\"\"h api x'; eval '$(printf g)h api x'; command eval \"gh api x\"; "
     'watch "gh api x"; flock /tmp/l -c "gh api x"',
     [dis("unquoted-wrapper")] * 5),
    ("a [[ ]] test still ends a command", "x=$( [[ -n y ]] && gh api x )",
     [dis("substitution-not-first")]),
    ("a process substitution in a test runs; a [[ redirect target is no test",
     "[[ -f <(gh api x) ]]; > [[ gh a b ]]", [C_SUB, C_ST]),
    ("a sequence brace or an undecodable $'...' may be gh",
     "{g..g}h api x; $'\\u67h' api x; echo $'\\e[31m'", [dis("dynamic-command")] * 2),
    ("a shell handed a string is not read: gh in it fails",
     "bash -c 'gh api x'; sudo bash -lc 'gh api x'; env -S'gh api x'; "
     'bash .github/x.sh "$y"; bash -c "$CMD"',
     [dis("unquoted-wrapper")] * 3),
    ("a call inside a may-be-gh command word does not hide the gh after it",
     "$(gh a b)h gh api y", [dis("dynamic-command"), C_SUB, dis("dynamic-command")]),
    ("rule 2 gates a lone ${} after a wrapper; eval of gh spelled across an expansion fails",
     "flock /tmp/l ${GH} api x; eval '$X\"\"h api x'; eval '${X:-${Y:-g}}h api x'; "
     "eval '$(echo $(echo g))h api x'", [dis("unquoted-wrapper")] * 3),
    ("an array assignment before gh is an unsupported prefix",
     "x=$( GH_TOKEN=(t) gh api x -X DELETE ); a=(x) case x in && gh a b",
     [dis("unsupported-prefix"), C_ST]),
    ("a case arm ends the first command; a cut pattern fails closed",
     "x=$(case $y in a) ;; esac; gh api x); case x in fi;gh '",
     [dis("substitution-not-first"), dis("case-pattern")]),
    ("a long brace list may be gh; gh spelled in a backtick or unquoted heredoc body fails",
     "{gh,a,b,c,d,e,f,i,j,k,l,m,n,o,p,q,r} api x; x=`g$X api x`; x=`ls $D/$F`\n"
     "cat <<E\nsee $DIR/$F and $(${X:-g}h api x)\nE",
     [dis("dynamic-command"), dis("backtick"), dis("unquoted-heredoc")]),
    ("a pattern cut by a newline fails closed; time after a prefix is a runner",
     "case x in fi\ngh api x\nesac\na=(x) time gh api x",
     [dis("case-pattern"), dis("unquoted-wrapper")]),
    ("gh spelled across an expansion in a backtick or unquoted heredoc body fails",
     "x=`if :; then g$X api x; fi`\ncat <<E\n$(echo $(${X:-g}h api x))\nE",
     [dis("backtick"), dis("unquoted-heredoc")]),
    ("many brace lists in one word stay linear",
     ("{x}{" + ",".join("a" * 17) + "}") * 8000 + " x", None),
    ("a case on the word in; an attached -S string; a POSIX glob class",
     'case in in esac && gh api x; env -S"g$X api x"; [[:lower:]]h api x\n'
     "cat <<E\n$(case $a in x) g$X api x;; esac)\nE",
     [C_ST, dis("unquoted-wrapper"), dis("dynamic-command"),
      dis("unquoted-heredoc")]),
    ("an unclosed brace before many lists ends; a backtick body is not read",
     "{{a,b}{c,d}{e,f}{g,h}{i,j} api x; x=`${CMD} api x`",
     [dis("dynamic-command")]),
    ("heredoc case spans stay linear",
     "cat <<E\n" + "$(case x in a) :;; esac)" * 4000 + "\nE", None),
    ("nested brace lists stay linear", "{x," * 8000 + "a" + "}" * 8000 + " api x", None),
    ("a may-be-gh word in an unclosed list", "a=(x\n${X:-gh} api x",
     [dis("unparsed-array")]),
    ("a $'...' command word; eval of gh spelled across quotes",
     "$'g\\0x'h api x; eval \"\\$'g'h api x\"",
     [dis("dynamic-command"), dis("unquoted-wrapper")]),
    ("nested unclosed lists stay linear", "[[ $( " * 39 + "x " * 80000, None),
    ("brace and bracket runs stay linear", "{" + "," * 20000 + " " + "[" * 20000, None),
    ("rule 2: a lone ${} after a wrapper option passes where no stray gh is named",
     "sudo -E ${GH} api x; xargs -I{} ${GH} api {}; nice -n ${N} make",
     []),
    ("gh by a literal path", "/usr/bin/gh api x; sudo /usr/bin/gh api x; "
     "timeout 5 env FOO=1 /usr/bin/gh api x",
     [dis("gh-by-path"), dis("unquoted-wrapper"), dis("unquoted-wrapper")]),
    ("gh behind a wrapper option's value, or as a bare ${} behind a wrapper",
     "sudo -u root /usr/bin/gh api x; timeout -s KILL 5 /usr/bin/gh api x; "
     "$SUDO -u root ${X:-g}h api x; nice -n ${N} g$X api x; sudo ${GH} api x",
     [dis("unquoted-wrapper")] * 2 + [dis("dynamic-command")] * 2 + [dis("unquoted-wrapper")]),
    ("gh by brace expansion or a glob", "{g,}h api x; g{h,} api x; [g]h api x; "
     "g? api x; sudo {g,}h api x",
     [dis("dynamic-command")] * 4 + [dis("unquoted-wrapper")]),
    ("eval's words fail on gh, even spelled across an expansion; a lone one is gated",
     'eval "gh api x"; eval "g$X api x"; eval "${GH} api"; eval "x; \\${X:-g}h a"; '
     'eval "$(bash x.sh)"',
     [dis("unquoted-wrapper")] * 3),
    ("an assignment after a wrapper is no command",
     'env PATH="$HOME/bin:$PATH" make; sudo FOO=$X make', []),
    ("a case pattern runs nothing, its arm does",
     "case $E in\n */*/*|/*|*/gh) a=1 ;;\n (gh) gh a b ;&\n *) {g,}h x;;\nesac\ngh c d",
     [C_ST, dis("dynamic-command"), C_ST]),
    ("a [[ ]] test is operands", '[[ "$R" =~ ^([0-9]+[ ]*)*$ ]] || gh a b; '
     "[[ $u =~ v=(a|b) ]]; [[ $(gh x y) ]]; \\case x in; gh a b", [C_ST, C_SUB, C_ST]),
    ("an unclosed [[ ]] or array list fails closed",
     '[[ -n "$x" ]; then gh api x; fi\na=(x\ngh api y',
     [dis("unterminated-test"), dis("unparsed-array")]),
    ("a subscripted assignment is a prefix, not a command word",
     "a[$k]=$(( x + 1 )); a[$k]=1 gh a b", [dis("unsupported-prefix")]),
    ("an array list is data, its substitutions are not",
     'a=("$x" ${y}); a+=(\n "$z" # gh c\n); a=($(gh api x)); '
     "declare -A m=([a/]=\"$X\"); a=($(cat <<E) x\ngh api x\nE\n); a=(x; gh a b",
     [men("comment"), C_SUB, dis("unquoted-heredoc"), dis("unparsed-array")]),
    ("a dashed word after time on the next line is no option", "time\n-n gh a b", []),
    ("a ${} default before a continuation or an empty expansion",
     "${X:-gh}\\\n api x; ${X:-gh}$Y api x",
     [dis("dynamic-command"), dis("dynamic-command")]),
    ("gh split by a continuation in a ${} word", "${X:-g\\\nh} api x; sudo ${X:-g\\\nh} a",
     [dis("dynamic-command"), dis("unquoted-wrapper")]),
    ("a wrapper word holding a call is flagged, and so is the gh after it",
     'sudo $(gh a b)${S} gh api -X DELETE x',
     [dis("unquoted-wrapper"), C_SUB, dis("unquoted-wrapper")]),
    ("function as a case pattern", "case $x in\n  function) gh a b ;;\nesac", [C_ST]),
    ("a command word that may expand to nothing", "$SUDO gh a b; ${S:-} gh a b",
     [dis("dynamic-command")] * 2),
    ("more runners, and one given as a path", "/usr/bin/env gh a b; flock /l gh a b",
     [dis("unquoted-wrapper"), dis("unquoted-wrapper")]),
    ("text ending gh} is no expansion", 'sudo echo "$X uses gh}"', [men("quoted")]),
    ("redirect target spelled function", ">function gh a b", [C_ST]),
    ("a dashed test operand is no command", '[[ -z "$X" || -e gh ]]', []),
    ("function keyword", "function f { gh a b; }", [C_ST]),
    ("function keyword with parens", "function f() { gh a b; }", [C_ST]),
    ("time with an option", "time -p gh a b", [C_ST]),
    ("coproc", "coproc gh a b", [dis("unquoted-wrapper")]),
    ("case arm in substitution", 'x="$(case $a in b) gh x y;; esac)"',
     [dis("case-arm")]),
    ("case arm at top level", "case $a in b) gh x y;; esac", [C_ST]),
    ("param expansion", 'x="${Y:-$(gh a b)}"', [dis("param-expansion")]),
    ("unterminated quote", "echo 'gh x", [dis("unterminated-quote")]),
    ("unterminated substitution", "x=$(gh a b",
     [dis("unterminated-substitution")]),
    ("ghost and gh-pages", "ghost run; git push origin gh-pages", []),
    ("quoted gh-pages is no gh; a quoted path ending in gh is a mention",
     'echo "gh-pages .github/gh"', [men("quoted")]),
    ("Actions expression text", "echo ${{ x == '`' }} && gh a b", [C_ST]),
    ("Actions expression with }} string", "echo ${{ contains(x, '}}') }} gh a b",
     []),
    ("line continuation", "gh issue \\\n  comment 5", [C_ST]),
    ("redirect target is no command", "echo x >gh", []),
    ("a quoted heredoc fed to a shell is a script, not a mention",
     "bash <<'EOF'\ngh api x\nEOF\ncat <<'EOF' | sudo sh -s\ngh a b\nEOF\n"
     "cat <<'EOF'\ngh c d\nEOF",
     [dis("unquoted-heredoc"), dis("unquoted-heredoc"), men("quoted-heredoc")]),
    ("a quoted string piped or here-stringed to a shell is a script",
     "echo 'gh api x' | bash; bash <<< 'gh a b'; echo 'gh c d'; bash script.sh 'gh e f'",
     [dis("shell-stdin"), dis("shell-stdin"), men("quoted"), men("quoted")]),
    ("find, ssh and docker run the rest of their words, quoted or not; ssh reads stdin",
     "find . -exec gh issue close {} \\;; ssh host gh a b; docker run img gh c d; "
     "find . -exec sh -c 'gh x y' _ {} \\;",
     [dis("unquoted-wrapper"), dis("shell-stdin")] + [dis("unquoted-wrapper")] * 2),
    ("a script a shell runs is not read: no gh passes, any gh word fails",
     "docker run --rm i sh -c 'for t in $T; do command -v \"$t\"; done; "
     "n=${v#git version }; case \"$a.$b\" in .) exit 1;; esac'; "
     "bash -c 'echo \"gh is missing\"'; trap 'rm -f \"${T}\"' EXIT",
     [dis("unquoted-wrapper")]),
    ("a script a shell runs fails on any gh word in it",
     "sh -c 'X=gh; $X api'; trap 'gh a b' EXIT; docker run i sh -c 'echo \"${X}\"; gh c d'",
     [dis("unquoted-wrapper")] * 3),
    ("a group, |&, a process substitution or /dev/stdin still feed a shell",
     "echo 'gh a' |& bash; { echo 'gh b'; } | sh; (echo 'gh c'; :) | bash; "
     "bash <(echo 'gh d'; :); echo 'gh e' | bash /dev/stdin; . <(echo 'gh f'); "
     "echo gh g | bash; source <(echo gh h); bash <<< gh\\ i",
     [dis("shell-stdin")] * 9),
    ("a gh word nowhere fed to a shell is no call", "echo gh x | cat; command -v gh", []),
    ("a group that ends before the pipe feeds no shell",
     "{ echo 'gh x'; }; echo 'gh y' | cat; (echo 'gh z'); bash s.sh",
     [men("quoted")] * 3),
    ("a file descriptor is no word of the call", "gh api 2>/dev/null x; gh 2>&1 a b",
     [C_ST, C_ST]),
    ("a partly quoted heredoc delimiter is one word and its body is data",
     "cat <<E\"O\"F\ngh x\nEOF\ngh a b", [men("quoted-heredoc"), C_ST]),
    ("an unterminated heredoc in a nested script leaves nothing pending",
     "sh -c 'cat <<EOF | bash\ngh x'; gh a b", [dis("unquoted-wrapper"), C_ST]),
    ("script strings nested past the bound fail closed, never raise",
     "sh -c " + "'" * 1 + "eval " * 200 + "true'", None),
    ("unclosed Actions openers are linear", "echo \"" + "`${{" * 20000 + "\"", None),
    ("unclosed array lists and tests are linear",
     "a=(x\n" * 30000 + "[[ a\n" * 30000 + "; gh a b", None),
    # The owner's option (c) on #993 (2026-10-12): a string or stream a shell
    # or evaluator runs is never read; any gh word in it fails, and one with
    # none passes. What runs a variable fails where a stray gh is named.
    ("rule 1: source, su -c and docker/podman sh -c are not read",
     'source x.sh "gh a"; . ./env.sh; su -c "gh a" u; docker exec c sh -c "gh b"; '
     'podman run i sh -c "command -v git"', [dis("unquoted-wrapper")] * 3),
    ("rule 2: a backtick, eval or unquoted heredoc holding an expansion fails "
     "where a stray gh is named",
     'X=gh; y=`$X api x`; eval "$X api"\ncat <<E\n$($X api)\nE',
     [dis("dynamic-command")] * 4),
    ("code review of the option (c) rewrite: gh spelled across quotes in a string "
     "a shell runs fails",
     "sh -c 'g\"\"h api -X DELETE x'; trap '\"g\"h a' EXIT; bash -c 'g\\h b'; "
     "eval '$X\"\"h c'", [dis("unquoted-wrapper")] * 4),
    ("code review: a heredoc an evaluator or a shell string reads is not data",
     "eval \"$(cat)\" <<'E'\ngh api x\nE\nbash -c \"$(cat)\" <<'E'\ngh x\nE",
     [dis("unquoted-heredoc")] * 2),
    ("code review: shells with options, other shells, su, sudo -i and xargs sh -c "
     "read stdin",
     "echo 'gh a' | bash -O extglob\necho 'gh b' | bash +x\necho 'gh c' | su -\n"
     "echo 'gh d' | ash\nprintf 'gh e' | xargs -I{} sh -c {}\nsudo -i <<'E'\ngh f\nE",
     [dis("shell-stdin")] * 5 + [dis("unquoted-heredoc")]),
    ("code review: ln -s is no sudo -s, and a shell given a script file reads none",
     "sudo ln -s a b; cat x | bash run.sh; echo 'gh g'", [men("quoted")]),
    ("rule 2: a lone $CMD beside located calls and provable mentions passes",
     '"$PY" x.py; gh issue view 5; echo "gh x"', [C_ST, men("quoted")]),
    ("a large heredoc is linear", "cat <<'EOF'\n" + "a b c\n" * 200000 + "EOF\ngh a b",
     [C_ST]),
    # review-until-clean pass 2: a URL is blanked only up to shell syntax, so
    # a gh joined on after it in text a shell runs is still seen.
    ("pass 2: a gh joined to a URL in a -c string",
     "bash -c 'curl -s https://x;gh api -X DELETE y'", [dis("unquoted-wrapper")]),
    ("pass 2: a gh joined to a URL in an eval string",
     "eval 'true https://x&&gh api x'", [dis("unquoted-wrapper")]),
    ("pass 2: a gh joined to a URL in a backtick", "x=`echo https://a;gh api x`",
     [dis("backtick")]),
    ("pass 2: a gh joined to a URL piped to a shell", "echo 'https://a|gh api x' | bash",
     [dis("shell-stdin")]),
    ("pass 2: a gh joined to a URL in an unquoted heredoc",
     "cat <<E\nhttps://a;$(gh api x)\nE", [dis("unquoted-heredoc")]),
    # sudo's long options and a shell's valued long options.
    ("pass 2: sudo --login reads its heredoc", "sudo --login <<'E'\ngh api x -X DELETE\nE",
     [dis("unquoted-heredoc")]),
    ("pass 2: sudo --shell reads its pipe", "echo 'gh a b' | sudo --shell",
     [dis("shell-stdin")]),
    ("pass 2: sudo --user root -s reads its heredoc", "sudo --user root -s <<'E'\ngh a b\nE",
     [dis("unquoted-heredoc")]),
    ("pass 2: bash --rcfile F reads its heredoc", "bash --rcfile x <<'E'\ngh api x\nE",
     [dis("unquoted-heredoc")]),
    ("pass 2: bash --init-file F reads its heredoc", "bash --init-file x <<'E'\ngh a b\nE",
     [dis("unquoted-heredoc")]),
    # Shells outside the sh family.
    ("pass 2: tcsh reads its heredoc", "tcsh <<'E'\ngh a b\nE", [dis("unquoted-heredoc")]),
    ("pass 2: tcsh reads its pipe", "echo 'gh a b' | tcsh", [dis("shell-stdin")]),
    ("pass 2: fish -c runs its string", "fish -c 'gh a b'", [dis("unquoted-wrapper")]),
    ("pass 2: csh -c runs its string", "csh -c 'gh a b'", [dis("unquoted-wrapper")]),
    ("pass 2: pwsh -Command runs its string", "pwsh -NoProfile -Command 'gh a b'",
     [dis("shell-stdin")]),
    ("pass 2: pwsh reads its pipe", "echo 'gh a b' | pwsh -NonInteractive",
     [dis("shell-stdin")]),
    # review-until-clean pass 3: fish's -C/--init-command runs its string,
    # then reads stdin.
    ("pass 3: fish -C runs its string", "fish -C 'gh api x -X DELETE'", [dis("shell-stdin")]),
    ("pass 3: fish --init-command runs its string", "fish --init-command 'gh api x'",
     [dis("shell-stdin")]),
    ("pass 3: a wrapped fish -iC runs its string", "sudo fish -iC 'gh a b'",
     [dis("shell-stdin")]),
    ("pass 3: fish -C reads its heredoc after the string",
     "fish -C 'x' <<'E'\ngh api x -X DELETE\nE", [dis("unquoted-heredoc")]),
    ("pass 3: make -C is no fish -C", "make -C dir; echo 'gh x'", [men("quoted")]),
    # A variable assigned a value that starts with gh, quoted or not, may run
    # it as a command (owner decision on #890, 2026-11-25; left open by #1259).
    ("gh-valued variable: a quoted gh run by a lone $CMD", "CMD='gh'; $CMD api x",
     [men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: a bare gh run by ${CMD}", "CMD=gh; ${CMD} issue view 1",
     [dis("dynamic-command")]),
    ("gh-valued variable: a double-quoted gh run by ${CMD}",
     'CMD="gh"; ${CMD} issue view 1', [men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: export, local and a value with arguments",
     "export GH='gh'; $GH api x\nlocal C=\" gh api\" ; \"$C\" x; G=\"gh $R\"; $G",
     [men("quoted"), dis("dynamic-command"), men("quoted"), dis("dynamic-command"),
      men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: as a prefix to another command, run by \"$@\"",
     "CMD='gh' make; \"$@\" api x", [men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: an array or a subscripted element",
     "a=('gh' api x); \"${a[@]}\"\nb[$k]=\"gh\"; ${b[$k]} x",
     [men("quoted"), dis("dynamic-command"), men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: set by printf -v", "printf -v CMD 'gh'; $CMD api x",
     [men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: set by printf -v from an argument",
     "printf -v C '%s' \"gh $R\"; $C x", [men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: set by a for loop", "for c in x 'gh'; do $c api x; done",
     [men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: set by select", "select s in 'gh'; do $s x; done",
     [men("quoted"), dis("dynamic-command")]),
    ("printf without -v, or a loop over words that only mention gh, sets none",
     "printf '%s' 'gh'; for c in 'the gh call' x; do \"$@\" y; done", [men("quoted")] * 2),
    ("an array or element that mentions gh after its start is no gh-valued variable",
     'a=("the gh call" x); b[$k]="x gh"; "$@" y', [men("quoted")] * 2),
    ("a message that mentions gh after its start is no gh-valued variable",
     'msg="the gh call failed"; "$@" x; $CMD y; source "$F"', [men("quoted")]),
    ("an assignment-shaped argument or a gh-prefixed word is no gh-valued variable",
     "echo CMD='gh'; X=ghost; Y=gh-x; $CMD y", [men("quoted")]),
    ("gh-valued variable: a quoted path to gh", "CMD='/usr/bin/gh'; $CMD api x",
     [men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: a path to gh under an expansion",
     'GH="$RUNNER_TEMP/gh"; "$GH" api x', [men("quoted"), dis("dynamic-command")]),
    ("gh-valued variable: positional parameters set by set --",
     "set -- 'gh' api x; \"$@\"", [men("quoted"), dis("dynamic-command")]),
    ("a path through a gh directory, or set -- with a message, sets none",
     'u="https://x/gh/releases"; set -- "the gh call"; "$@" y', [men("quoted")]),
    # A function whose body runs its arguments runs the gh it is called with
    # (owner decision on #890, 2026-11-26; found by the code review of #1268).
    ("a function running \"$@\" called with a quoted gh", "retry() { \"$@\"; }; retry 'gh' api x",
     [dis("dynamic-command")]),
    ("function NAME running \"$@\" called with a bare gh and a quoted one",
     'function run { "$@"; }; run gh api x; run \'gh\' api y', [dis("dynamic-command")] * 2),
    ("a function running timeout 30 \"$@\" called with a gh-valued variable",
     'GH_BIN=\'gh\'; try() { timeout 30 "$@"; }; try "$GH_BIN" api x',
     [men("quoted"), dis("dynamic-command"), dis("dynamic-command")]),
    ("function NAME() running command \"$@\" after other arguments, or a body defined later",
     'function f() { local n=$1; shift; command "$@"; }\nf 3 /usr/bin/gh x\n'
     "o() { i \"$@\"; }; i() { \"$@\"; }; o 'gh' x",
     [dis("dynamic-command")] * 2),
    ("a function evaluating its arguments, or running $1 as sh -c, called with \"gh ...\"",
     'run() { eval "$@"; }; run "gh api x"; s() { sh -c "$1"; }; s "gh api y"',
     [dis("dynamic-command")] * 2),
    ("a function that only echoes its arguments, or tests for one, runs none",
     "say() { echo \"$@\"; }; say 'gh' api x; c() { command -v \"$1\"; }; c 'gh'",
     [men("quoted")] * 2),
    # A body may hold its arguments in a variable first (review-until-clean
    # pass 1 of #1275): any expansion it runs or evaluates counts as one.
    ("a function running its arguments through a local, an array or eval",
     'run() { local cmd=("$@"); "${cmd[@]}"; }; run \'gh\' api x\n'
     'r() { local c=$1; shift; "$c" "$@"; }; r \'/usr/bin/gh\' y\n'
     'e() { local c="$1"; eval "$c"; }; e "gh api z"',
     [dis("dynamic-command")] * 3),
    # `timeout "$@"` takes its duration from the arguments too (pass 2).
    ("a function running timeout \"$@\" called with a duration and gh",
     'w() { timeout "$@"; }; w 30 gh api x; w 30 \'gh\' y', [dis("dynamic-command")] * 2),
    ("top-level timeout \"$@\" runs a duration and gh held in the arguments",
     'set -- 30 gh api x; timeout "$@"', [dis("dynamic-command")]),
    ("a function running \"$@\" called with a message that mentions gh runs none",
     'log() { "$@"; }; log "gh failed"; w() { bash v.sh "$1"; }; w "gh x"; f() { :; }; f \'gh\'',
     [men("quoted")] * 3),
    # A _shared script that runs its arguments (RUNNER_SCRIPTS) makes `gh ...`
    # after it a call; any other script's arguments stay data (found by the
    # code review of #1275).
    ("a _shared runner script run with a gh call as its arguments",
     'bash "$GITHUB_ACTION_PATH/../_shared/lifecycle-issue-state.sh" gh issue view "$N"',
     [C_ST]),
    ("a _shared runner script given a quoted gh message, or another script given gh",
     'bash "$A/../_shared/lifecycle-issue-state.sh" \'gh e f\'; bash "$A/../_shared/x.sh" gh y',
     [men("quoted")]),
]


def fmt(tok):
    if tok.kind == "mention":
        return ("mention", tok.mention_clause)
    if tok.position == "disallowed":
        return ("call", "disallowed:" + tok.reason)
    return ("call", tok.position)


SCALING_CASES = (
    ("a large quoted heredoc", lambda n: "cat <<'EOF'\n" + "a b c\n" * n + "EOF\ngh a b"),
    ("many words", lambda n: "echo " + "a " * n + "\ngh a b"),
    ("nested brace lists", lambda n: "{x," * n + "a" + "}" * n + " api x"),
    ("unclosed substitutions", lambda n: "echo $( " * (n // 100) + "x " * n),
    ("a long literal script a shell runs", lambda n: "bash -c '" + "a b; " * n + "'"),
    ("many sudo words", lambda n: "sudo " * n + "x\ngh a b"),
    ("many sudo -u options", lambda n: "sudo -u " * n + "x\ngh a b"),
)


class CopyCounting(list):
    """A word list that counts the words its slices copy: C-level copying
    makes no profile event, so steps_ratio cannot see it."""
    copied = 0

    def __getitem__(self, i):
        got = list.__getitem__(self, i)
        if isinstance(i, slice):
            CopyCounting.copied += len(got)
        return got


def stdin_copies(n=2000):
    """Words _reads_stdin copies for an n-word command ending in a shell."""
    words = CopyCounting(loc._Word(w, w, 0, True, w, "", False, w)
                         for w in ["echo"] + ["a"] * n + ["bash"])
    CopyCounting.copied = 0
    loc._reads_stdin(words)
    return CopyCounting.copied


def steps_ratio(make, n=2000):
    """Python calls made by locate(make(4n)) over locate(make(n)). Counting
    calls instead of seconds keeps the check the same on a loaded runner."""
    def steps(script):
        count = [0]

        def prof(frame, event, arg):
            count[0] += event == "call"
        sys.setprofile(prof)
        try:
            loc.locate(script)
        finally:
            sys.setprofile(None)
        return count[0]
    return steps(make(4 * n)) / max(steps(make(n)), 1)


def run_locator_cases():
    bad = []
    for name, script, expected in LOCATOR_CASES:
        t0 = time.time()
        got = [fmt(t) for t in loc.locate(script)]
        took = time.time() - t0
        if took > 120:      # a hang guard only; linearity is judged by steps_ratio
            bad.append((name, [f"took {took:.1f}s: locate() does not finish"]))
        elif expected is not None and got != expected:
            bad.append((name, [f"expected {expected}", f"got      {got}"]))
    for name, make in SCALING_CASES:
        ratio = steps_ratio(make)
        if ratio > 6:       # 4x the input: linear is about 4, quadratic about 16
            bad.append((f"scaling: {name}", [f"4x the input took {ratio:.1f}x the steps"]))
    # Regex time makes no profile event either: a word-character run must
    # not be retried from each of its characters (review-until-clean pass 3;
    # quadratic took about 12s here, linear well under 0.1s).
    t0 = time.time()
    loc.locate("echo " + "a" * 50000 + "\ngh a b")
    took = time.time() - t0
    if took > 2:
        bad.append(("scaling: a 50,000-character word", [f"took {took:.1f}s"]))
    copies = stdin_copies()
    if copies > 2 * 2002:   # one copy of the words is linear; one per word is not
        bad.append(("scaling: _reads_stdin copies", [f"{copies} words copied for a "
                                                     f"2,002-word command"]))
    toks = loc.locate('GH_TOKEN="$T" timeout 30 gh api -iX POST "repos/$R/issues" '
                      '-f a="$b" --jq .x')
    argv = toks[0].argv if toks else []
    if not (toks and toks[0].prefix_token == '"$T"' and toks[0].timeout
            and [str(w) for w in argv[:3]] == ["api", "-iX", "POST"]
            and [type(w) for w in argv[3:]] == [loc.Dynamic, str, loc.Dynamic, str, str]
            and argv[4] == "-f"):
        bad.append(("token fields", [f"got {toks}"]))
    for args, want in (
            (["-XPOST", "p"], ("p", ["POST"])),
            (["-X", "PATCH", "p"], ("p", ["PATCH"])),
            (["-iX", "PUT", "p"], ("p", ["PUT"])),
            (["--method", "DELETE", "p"], ("p", ["DELETE"])),
            (["--method=POST", "p"], ("p", ["POST"])),
            (["p", "-X", "POST", "-X", "GET"], ("p", ["POST", "GET"])),
            (["-H", "Accept: x", "-i", "p"], ("p", [])),
            (["-f", "a=-X POST", "p"], ("p", [])),
            (["--", "-p"], ("-p", [])),
            ([], (None, []))):
        path, methods = loc.api_parts(args)
        if (None if path is None else str(path), [str(m) for m in methods]) != want:
            bad.append((f"api_parts {args}", [f"got {(path, methods)}, want {want}"]))
    bad += merge_key_problems()
    return bad


# A step that inherits its `run:` through a YAML merge key (#889, found by
# the code review of #1004): yaml.safe_load folds it in, so the run: readers
# must too, or Gate 28 never scans it and Gate 12 reports it at line 1.
MERGE_KEY_WORKFLOW = _N.join((
    "name: w", "on: workflow_dispatch", "x-steps:",
    "  cancel: &cancel", "    name: cancel", "    run: gh run cancel 1",
    "  both: &both", "    run: gh api -X DELETE x",
    "jobs:", "  work:", "    runs-on: ubuntu-latest", "    steps:",
    "      - <<: *cancel", "      - <<: [*both, *cancel]", ""))


def merge_key_problems():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "w.yml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(MERGE_KEY_WORKFLOW)
        blocks = [str(b) for b in loc.run_blocks(path)]
        steps = {k: (str(v), v.line(1)) for k, v in loc.step_runs(path, True).items()}
    want = {("work", 0): ("gh run cancel 1", 6), ("work", 1): ("gh api -X DELETE x", 8)}
    bad = []
    if blocks.count("gh run cancel 1") < 2 or "gh api -X DELETE x" not in blocks:
        bad.append(("run_blocks: a step's merged run:", [f"got {blocks}"]))
    if steps != want:
        bad.append(("step_runs: a step's merged run:", [f"got {steps}", f"want {want}"]))
    return bad


# -------------------------------------------------------------- gate runner

def write_tree(case_dir, files):
    # The gate checks that the heading its failures point at exists.
    files = {"CONTRIBUTING.md": f"### {AUTHORING_RULE}\n", **files}
    for relpath, body in files.items():
        body = re.sub(r"@@REPEAT:(.*?):(\d+)@@",
                      lambda m: m.group(1) * int(m.group(2)), body)
        full = os.path.join(case_dir, *relpath.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(body)


def run_gate(gate, files, root):
    """-> (fired, output, timed_out) for the gate run over a synthetic tree."""
    case_dir = tempfile.mkdtemp(prefix="case_", dir=root)
    write_tree(case_dir, files)
    try:
        proc = subprocess.run([sys.executable, gate], cwd=case_dir,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=CASE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return False, "", True
    return proc.returncode != 0, (proc.stdout or "") + (proc.stderr or ""), False


def judge(name, fired, out, timed_out, expect_fail, must_mention, changed=False):
    """-> problems for one scenario's verdict."""
    if timed_out:
        return [f"the gate did not finish within {CASE_TIMEOUT_S}s"]
    problems = []
    if changed and not expect_fail and fired:
        # The one change FR-014 allows: pass -> disallowed form, and nothing
        # else firing alongside it.
        errors = [ln for ln in out.splitlines() if ln.startswith("::error")]
        if errors and all(DISALLOWED in ln for ln in errors):
            return problems
    if fired != expect_fail:
        problems.append(f"expected the gate to {'FAIL' if expect_fail else 'PASS'}, "
                        f"it {'FAILED' if fired else 'PASSED'}")
    for token in must_mention:
        if token not in out:
            problems.append(f"error text never mentions {token!r}")
    return problems


def run_scenarios(gate, scenarios, root):
    """scenarios: (name, files, expect_fail, must_mention, changed) tuples
    -> [(name, problems, output)] for those behaving wrongly."""
    def one(sc):
        name, files, expect_fail, must, changed = sc
        fired, out, timed = run_gate(gate, files, root)
        return name, judge(name, fired, out, timed, expect_fail, must, changed), out

    workers = min(8, os.cpu_count() or 2)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return [r for r in pool.map(one, scenarios) if r[1]]


def load_corpus():
    with open(CORPUS, encoding="utf-8") as fh:
        data = json.load(fh)
    scenarios, errors = [], []
    for c in data:
        expect_fail = c["expect"] == "fail"
        changed = bool(c.get("changed_from_969"))
        if changed and expect_fail:
            errors.append(f"{c['id']}: changed_from_969 on a scenario that "
                          f"expects a failure (only pass -> disallowed may change)")
        scenarios.append((f"{c['id']} {c['name']}", c["files"], expect_fail,
                          tuple(c.get("must_mention") or ()), changed))
    return scenarios, errors


def report(title, results, limit=12):
    for name, problems, out in results[:limit]:
        print(f"FAIL  {title}: {name[:150]}")
        for p in problems:
            print(f"        - {p[:300]}")
        for line in (out or "").strip().splitlines()[:3]:
            print(f"        | {line[:300]}")
    if len(results) > limit:
        print(f"FAIL  {title}: ... and {len(results) - limit} more")
    return len(results)


# ------------------------------------------------------------ differential

def exec_method(argv):
    """The HTTP method a recorded `gh api` argv names (gh keeps the last)."""
    meth, k = "GET", 1
    # Written out here rather than imported: the oracle must not share the
    # locator's reading of gh's flags.
    valued = {"-H", "--header", "-f", "--raw-field", "-F", "--field", "-q", "--jq",
              "-t", "--template", "-p", "--preview", "--hostname", "--input", "--cache"}
    while k < len(argv):
        a = argv[k]
        if a in ("-X", "--method") or re.fullmatch(r"-i+X", a):
            meth = argv[k + 1] if k + 1 < len(argv) else meth
            k += 2
            continue
        if a in valued or re.fullmatch(r"-i+[HfFqtp]", a):
            k += 2
            continue
        glued = re.fullmatch(r"-i*X(.+)", a)
        if a.startswith("--method="):
            meth = a.split("=", 1)[1]
        elif glued:
            meth = glued.group(1)
        k += 1
    return meth


# A word bash may turn into other or several words without splitting: an
# array or positional expansion (`"$@"`, `"${A[@]}"`), a brace list, a
# glob or a leading tilde (review-until-clean pass 3).
MANY_WORDS = re.compile(r"\$\{?[@*]|\[[@*]\]")
EXPANDS = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}|[*?[]|^~")


def could_be(located, argv):
    """Whether a located call's words could have run as `argv`: each literal
    word equal, each quoted expansion one word starting with its literal
    text, and from the first word the shell may split on or otherwise expand
    (MANY_WORDS, EXPANDS), anything."""
    for k, w in enumerate(located):
        if (w.split or MANY_WORDS.search(w)) if isinstance(w, loc.Dynamic) else (
                EXPANDS.search(w)):
            return True
        if k >= len(argv) or (argv[k] != str(w) if not isinstance(w, loc.Dynamic)
                              else not argv[k].startswith(w.pre)):
            return False
    return len(argv) == len(located)


def accounted(tokens, argv):
    """How the locator accounts for this invocation bash actually ran:
    "exact" (a located call matches it), "blanket" (it matches none, but
    the script holds a call rejected as disallowed, which US3 scenario 2
    accepts) or None (a miss)."""
    calls = [t for t in tokens if t.kind == "call"]
    for t in calls:
        if not could_be(t.argv, argv):
            continue
        if argv[:1] == ["api"]:
            methods = [str(m) for m in loc.api_parts(t.argv[1:])[1]]
            if (methods[-1] if methods else "GET") == exec_method(argv):
                return "exact"
        else:
            return "exact"
    if any(t.position == "disallowed" for t in calls):
        return "blanket"
    return None


def bash_run(bash, bin_dir, script):
    """-> recorded argv list per gh bash ran, or None when the script is not
    a valid, terminating one."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "s.sh")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(script)
        if subprocess.run([bash, "-n", path], capture_output=True).returncode:
            return None
        log = os.path.join(td, "log")
        open(log, "w").close()
        try:
            subprocess.run([bash, path], cwd=td, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=3,
                           env={"PATH": bin_dir + os.pathsep + "/usr/bin" + os.pathsep
                                + "/bin", "GHLOG": log})
        except subprocess.TimeoutExpired:
            return None
        with open(log, encoding="utf-8", errors="replace") as fh:
            return harness.gh_argv_calls(fh.read())


def differential():
    """-> (failures, scripts run under bash, invocations bash ran)."""
    import gen
    bash = harness.resolve_bash()
    exprs = gen.EXPRS
    scripts = []
    for seed in range(FUZZ_SEED, FUZZ_SEED + FUZZ_COUNT):
        r = random.Random(seed)
        kind = r.choice(["verb", "api"])
        scripts.append((f"seed {seed} ({kind})", gen.G(r).script(kind)))
    for fname in sorted(os.listdir(FUZZ_DIR)):
        if fname.endswith(".jsonl"):
            with open(os.path.join(FUZZ_DIR, fname), encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    rec = json.loads(line)
                    scripts.append((f"{fname}:{n} ({rec['kind']})", rec["min"]))
    failures, ran, invoked, exact = [], 0, 0, 0
    # The oracle itself: a located call with a variable path vouches only for
    # calls it could be, never for every invocation in its script (code
    # review of the option (c) rewrite).
    if accounted(loc.locate('gh api "$P"'), ["issue", "close", "1"]) is not None:
        failures.append(("oracle", ["accounted() vouches for `gh issue close 1` "
                                    "from an unrelated `gh api \"$P\"` call"], ""))
    # Nor does a sibling with the same verbs or method (review-until-clean
    # pass 2): only a call whose words could be the invocation's.
    for script, argv in (("gh issue close 1", ["issue", "close", "2"]),
                         ("gh api repos/a", ["api", "repos/b"]),
                         ('gh api "repos/$R/a"', ["api", "x/a"])):
        if accounted(loc.locate(script), argv) is not None:
            failures.append(("oracle", [f"accounted() vouches for `gh {' '.join(argv)}` "
                                        f"from the unrelated call `{script}`"], ""))
    # But it does vouch where bash expands one word into others (pass 3).
    for script, argv in (('gh issue close "$@"', ["issue", "close", "1", "2"]),
                         ('gh issue close "${A[@]}"', ["issue", "close", "1", "2"]),
                         ("gh issue close {1,2}", ["issue", "close", "1", "2"]),
                         ("gh issue close *", ["issue", "close", "log", "s.sh"]),
                         ("gh issue view ~/x", ["issue", "view", "/home/u/x"])):
        if accounted(loc.locate(script), argv) != "exact":
            failures.append(("oracle", [f"accounted() misses `gh {' '.join(argv)}`, "
                                        f"which bash runs for `{script}`"], ""))
    with open(os.path.join(FUZZ_DIR, "manifest.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    on_disk = {f for f in os.listdir(FUZZ_DIR) if f.endswith(".jsonl")}
    if on_disk != set(manifest):
        failures.append(("manifest", [
            f"gate-12-fuzz/manifest.json and the .jsonl files disagree: "
            f"unlisted {sorted(on_disk - set(manifest))}, "
            f"missing {sorted(set(manifest) - on_disk)}"], ""))
    with tempfile.TemporaryDirectory() as td:
        bin_dir = harness.gh_argv_recording_stub(td)
        for label, script in scripts:
            under_bash = script
            for e in exprs:
                under_bash = under_bash.replace(e, "EXPRV")
            if "${{" in under_bash:
                continue
            try:
                calls = bash_run(bash, bin_dir, under_bash)
            except ValueError as e:
                failures.append((label, [str(e), f"script: {script!r}"], ""))
                continue
            if calls is None:
                continue
            ran += 1
            tokens = loc.locate(script)
            for argv in calls:
                invoked += 1
                how = accounted(tokens, argv)
                exact += how == "exact"
                if how is None:
                    failures.append((label, [
                        f"bash ran `gh {' '.join(argv)[:80]}` but the locator "
                        f"neither found it nor rejected the script",
                        f"script: {script!r}"], ""))
                    break
    return failures, ran, invoked, exact


# ---------------------------------------------------------------- mutation

def mutation(scenarios, root):
    """A locator that calls a real call a mention must turn the corpus red
    (FR-016). -> (survived: bool, replayed count)."""
    with open(LOCATOR, encoding="utf-8") as fh:
        src = fh.read()
    needle = 'self._note(m.start() if m else head.off, "call", reason=reason,'
    if needle not in src:
        return True, 0               # the mutation target moved: fail loudly
    mdir = tempfile.mkdtemp(prefix="mutant_", dir=root)
    shutil.copy(GATE, mdir)
    shutil.copy(STEP_SCRIPTS, mdir)
    with open(os.path.join(mdir, "wc_gh_callsites.py"), "w", encoding="utf-8") as fh:
        fh.write(src.replace(needle, needle.replace('"call"', '"mention"')))
    sample = [s for s in scenarios if s[2] and s[3]][:MUTATION_SAMPLE]
    red = run_scenarios(os.path.join(mdir, os.path.basename(GATE)), sample, root)
    return not red, len(sample)


def gate_mutations(root, mutations=GATE_MUTATIONS):
    """-> [(mutation name, problem)] for each mutation the fixtures do
    not catch. A fixture that goes wrong only because the mutant crashed
    or hung is not a catch (CRASH_CANARY)."""
    with open(GATE, encoding="utf-8") as fh:
        src = fh.read()
    by_name = {n: (n, f, e, m, False) for n, f, e, m in FIXTURES}
    out = []
    for name, needle, repl, targets in mutations:
        if src.count(needle) != 1:
            out.append((name, f"the mutation target is gone or not unique "
                              f"({src.count(needle)} matches)"))
            continue
        gone = [t for t in targets if not any(n.startswith(t) for n in by_name)]
        if gone:
            out.append((name, f"a fixture it names is gone: {gone}"))
            continue
        chosen = [sc for n, sc in by_name.items()
                  if any(n.startswith(t) for t in targets)]
        mutant = src.replace(needle, repl)
        try:
            # A mutant that does not compile exits 1 with a SyntaxError and
            # no traceback, which every fixture would read as a catch.
            compile(mutant, GATE, "exec")
        except SyntaxError as e:
            out.append((name, f"the mutant crashed or hung: it does not "
                              f"compile ({e.msg}, line {e.lineno})"))
            continue
        mdir = tempfile.mkdtemp(prefix="gate_mutant_", dir=root)
        shutil.copy(LOCATOR, mdir)
        shutil.copy(STEP_SCRIPTS, mdir)
        mgate = os.path.join(mdir, os.path.basename(GATE))
        with open(mgate, "w", encoding="utf-8") as fh:
            fh.write(mutant)
        red = set()
        for rname, problems, rout in run_scenarios(mgate, chosen, root):
            if ("Traceback (most recent call last)" in (rout or "")
                    or any("did not finish" in p for p in problems)):
                out.append((name, f"the mutant crashed or hung on fixture "
                                  f"{rname[:80]!r}, which checks nothing"))
            else:
                red.add(rname)
        for sc in chosen:
            if sc[0] not in red:
                out.append((name, f"fixture {sc[0][:80]!r} stays right"))
    return out


def main():
    failed = 0
    root = tempfile.mkdtemp(prefix="verify_gate12_")
    try:
        bad = run_locator_cases()
        failed += report("locator", [(n, p, "") for n, p in bad])
        print(f"locator: {len(LOCATOR_CASES)} snippet(s), "
              f"{len(bad)} behaving wrongly")

        fixtures = [(n, f, e, m, False) for n, f, e, m in FIXTURES]
        res = run_scenarios(GATE, fixtures, root)
        failed += report("fixture", res)
        print(f"fixtures: {len(fixtures)} scenario(s), {len(res)} behaving wrongly")

        corpus, errors = load_corpus()
        for e in errors:
            print(f"FAIL  corpus: {e}")
        failed += len(errors)
        res = run_scenarios(GATE, corpus, root)
        failed += report("corpus", res)
        print(f"corpus: {len(corpus)} scenario(s) from PR #969, "
              f"{len(res)} behaving wrongly")

        diffs, ran, invoked, exact = differential()
        failed += report("differential", diffs)
        print(f"differential: {ran} generated script(s) run under real bash, "
              f"{invoked} gh invocation(s) recorded ({exact} matched exactly), "
              f"{len(diffs)} unaccounted")
        if invoked and exact * 100 < invoked * MIN_EXACT_PERCENT:
            print(f"FAIL  differential: only {exact} of {invoked} invocation(s) "
                  f"matched a located call; the rest were covered only by a "
                  f"disallowed call elsewhere in their script, so the oracle is "
                  f"mostly vouching for the gate's failures, not its locating")
            failed += 1
        if not invoked:
            print("FAIL  differential: bash ran no gh invocation at all, so the "
                  "oracle checked nothing")
            failed += 1

        gm = gate_mutations(root)
        for name, problem in gm:
            print(f"FAIL  gate mutation: {name}: {problem}")
        failed += len(gm)
        print(f"gate mutations: {len(GATE_MUTATIONS)} rule(s) disabled one at a "
              f"time, {len(gm)} not caught")
        canary = gate_mutations(root, CRASH_CANARY)
        for cname, *_ in CRASH_CANARY:
            if not any(n == cname and "crashed or hung" in p for n, p in canary):
                print(f"FAIL  gate mutation canary: {cname}: a mutant gate "
                      f"that crashes was counted as caught")
                failed += 1

        survived, n = mutation(corpus, root)
        print(f"mutation: a locator hiding real calls as mentions was "
              f"{'NOT caught' if survived else 'caught'} ({n} scenario(s) replayed)")
        if survived:
            print("FAIL  mutation: the corpus stays green when the locator "
                  "calls a real call a mention, so it cannot fail its subject")
            failed += 1
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if failed:
        print(f"::error file=.github/workflows/lint-workflows.yml::Gate 12 "
              f"self-test: {failed} check(s) behaved wrongly. Gate 12's detection "
              f"logic does not do what its name claims, so a green Gate 12 on the "
              f"real fleet means nothing.")
        return 1
    print("Gate 12 self-test: every check behaved as expected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
