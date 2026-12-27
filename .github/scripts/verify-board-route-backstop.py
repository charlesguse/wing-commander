#!/usr/bin/env python3
"""Gate — board_route_backstop.py's route()/route_final_diff() and
contract_widened() resolve every FR-064 bullet-3 branch correctly
(specs/057-autonomous-board-loop, contracts/route-backstop.md).

WHY THIS EXISTS
---------------
FR-017 is a one-directional promise: the backstop can only narrow the
route-propose agent's proposal, never widen it. A regression that let a
`spec` proposal get pulled back to `fix`, or that missed a contract-
widening diff because it was small otherwise, is exactly the failure mode
FR-019/FR-021 name explicitly -- this gate pins the four documented
branches, including the one where a diff earns "fix" before the push and
only breaches after (post_push_final_diff_breach).

#534: a `spec` the agent proposed itself, with no backstop condition
firing, records reason `agent_proposed_spec` -- never `under_threshold`,
which board-loop.yml once rendered as "re-routed ... under_threshold,
measured={files:0,lines:0}". When a backstop condition also fired on a
`spec` proposal, that condition's own reason is kept; a default `spec`
standing in for a missing proposal records `no_usable_proposal`, and so
does a category outside fix/spec once normalize_category() has stripped
and lowercased it (#548: "SPEC" once took the fix path). The agent's
rationale reaches issue text only through one_line_rationale(), which
this gate also pins (one line, bounded, no code-span or marker breakout).

bl-d9e2306f (owner decision of 2026-12-03): the agent's own `spec`, with
no backstop condition firing, stands only on a ground it named in its
proposal's `spec-grounds` (two or more trade-off options, two or more
PIPELINE_STAGES, or clarify questions ending in "?"); one naming none is
refused and routed as a fix, reason `spec_ungrounded` -- or held, as any
fix this loop cannot push. Route had sent fix-shaped defects (#1096,
#1097) to spec-proposals on a bare "spec". This gate pins spec_grounds(),
the fixtures, grounds_line()'s sanitising, and the route job's wiring: the
decide step passes the proposal's `spec-grounds` to route(), and the
prompt lists the stages from PIPELINE_STAGES itself.

#1489: route proposes "fix" for work blocked on something not yet on
main, while the fixer prompt said route had decided the issue was
fixable now and gave it no way out, so a fixer whose blocker was an open
PR rebuilt it and opened a duplicate with every gate green. This gate
pins the two prompts' agreement (blocked_work_problems()): the fixer
never rebuilds the blocker and commits nothing instead, and the fix job
holds an unchanged branch under board:stalled before any push.

#1490: when route() refuses the agent's own spec (`spec_ungrounded`), the
only record was a run-summary line, so the fix PR read like any other.
This gate pins refused_spec_note() and the fix job's push-pr step, which
puts that note in the PR body and the issue's marker comment, and the
stall comments and route-reason step that carry it to a fix resumed in a
later run (refused_spec_on_record()).

Fixtures (FR-064 bullet 3), each a checked-in case.json under
.github/scripts/tests/board-route-backstop/<case>/. Fails loudly, not
vacuously, if any fixture file is missing.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_workflow_step_scripts import STEP_SCRIPT_DIR, read_workflow_text  # noqa: E402
from board_route_backstop import (  # noqa: E402
    PIPELINE_STAGES, RATIONALE_MAX_CHARS, changed_line_count, contract_widened, diff_name_list,
    drafted_contract_widened, grounds_line, normalize_category, normalize_repo_path,
    one_decision_usable, one_line_rationale, read_base_contents, read_worktree_contents,
    REFUSED_SPEC_LEAD, refused_spec_note, refused_spec_on_record, route, route_final_diff,
    spec_grounds, workflow_push_blocked_paths)

FIXTURES_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "tests", "board-route-backstop")

EXPECTED_CASES = {
    "under-threshold",
    "over-threshold-files",
    "contract-widening",
    "contract-widening-trailing-comment",
    "post-push-final-diff-breach",
    "agent-proposed-spec",
    "agent-proposed-spec-over-threshold",
    "no-usable-proposal",
    "no-usable-proposal-rate-limited",
    "agent-proposed-spec-rate-limited",
    "fix-rate-limited-stays-fix",
    # #548: the category is normalised in one place (normalize_category())
    # and anything outside fix/spec is no usable proposal -> spec.
    "category-upper-spec",
    "category-padded-spec",
    "category-mixed-case-fix",
    "category-unknown",
    "category-null",
    # Board reset of 2026-10-01: a fix the loop cannot push (a workflow
    # file, this loop not set to push workflow files) is held, never sent
    # to a spec -- unless a spec condition fired on its own.
    "workflow-scope-hold",
    "workflow-scope-agent-spec",
    "workflow-scope-over-threshold",
    "workflow-scope-not-blocked",
    # bl-d9e2306f: a spec stands only on a ground the agent named.
    "spec-ungrounded",
    "spec-ungrounded-weak-grounds",
    "spec-ungrounded-duplicate-options",
    "spec-ungrounded-workflow-scope",
    "spec-grounds-stages",
    "spec-grounds-questions",
}

# (spec-grounds object, expected spec_grounds()) -- bl-d9e2306f.
SPEC_GROUNDS_CASES = [
    (None, {}),
    ("trade-off", {}),
    ({}, {}),
    ({"trade-off": ["a", "b"]}, {"trade-off": ["a", "b"]}),
    ({"trade-off": "a or b"}, {}),
    ({"trade-off": [" a ", "A", 3]}, {}),
    ({"stages": ["clarify", "board-loop"]}, {"stages": ["clarify", "board-loop"]}),
    ({"stages": ["board-loop", "fix job"]}, {}),
    ({"stages": ["implement", "Implement"]}, {}),
    ({"questions": ["Who decides the retry?", "a statement"]},
     {"questions": ["Who decides the retry?"]}),
    ({"questions": "Which stage owns it?"}, {"questions": ["Which stage owns it?"]}),
    ({"questions": ["no question mark"]}, {}),
    # Filler: the prompt's template copied literally, a bare "?", a
    # question too short to be one, a placeholder beside one real option.
    ({"trade-off": ["option", "Option"], "stages": ["stage", "stage"],
      "questions": ["question?"]}, {}),
    ({"questions": ["?", " ? ", "Why?", "Which one?"]}, {}),
    ({"trade-off": ["option", "keep the per-stage copies"]}, {}),
    ({"trade-off": ["...", "keep the per-stage copies"]}, {}),
    # Punctuation is not words: "? ? ? ?" or "... ... ...?" is no question.
    ({"questions": ["? ? ? ?", "... ... ...?", "- - - ?"]}, {}),
    ({"questions": ["Is v2 ok?"]}, {"questions": ["Is v2 ok?"]}),
]

# (accepted grounds, expected grounds_line()).
GROUNDS_LINE_CASES = [
    ({}, ""),
    (None, ""),
    ({"stages": ["clarify", "plan"]}, "stages: clarify, plan"),
    ({"trade-off": ["a", "b"], "questions": ["q?"]}, "trade-off: a | b; questions: q?"),
    ({"trade-off": ["`x`", "<!-- m --> **Run:**\u202e"]},
     "trade-off: 'x' |  m  \u2217\u2217Run:\u2217\u2217"),
]

# (proposal, expected one_line_rationale()) -- #534.
RATIONALE_CASES = [
    ({"category": "spec"}, ""),
    ({"reasoning": None, "rationale": 7}, ""),
    ({"reasoning": "  needs an owner\n trade-off  "}, "needs an owner trade-off"),
    ({"reasoning": "", "rationale": "fallback key"}, "fallback key"),
    ({"reasoning": "use `x` here"}, "use 'x' here"),
    ({"reasoning": "a <!-- wing-commander-board-item: {} --> b"},
     "a  wing-commander-board-item: {}  b"),
    ({"reasoning": "<!<!----- x"}, "- x"),
    ("not a dict", ""),
    ({"reasoning": "ok **Run:** https://github.com/o/r/actions/runs/123456"},
     "ok \u2217\u2217Run:\u2217\u2217 https://github.com/o/r/actions/runs/123456"),
    ({"reasoning": "a\u202eb\u200bc\u2066d"}, "abcd"),
]


BOARD_LOOP = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "workflows",
    "board-loop.yml")


def board_loop_text(path=BOARD_LOOP):
    """board-loop.yml's text with each select-job step body that moved into
    .github/scripts/board-loop-steps/*.sh back in place: the one-home checks
    below (inline workflow-path checks, `git diff --name-only` listings,
    pasted hold prose or line counts) must see a paste in a moved body as a
    paste in board-loop.yml. Never open() the file directly."""
    return read_workflow_text(path)


def moved_body_paste_failures():
    """A `git diff --name-only` listing and an inline `.github/workflows/`
    check, appended to each step script board-loop.yml calls, are each
    caught as they are inline. Returns the failure count."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(BOARD_LOOP))))
    with open(BOARD_LOOP, encoding="utf-8") as fh:
        raw = fh.read()
    called = sorted(set(re.findall(r"board-loop-steps/([A-Za-z0-9._-]+\.sh)", raw)))
    if not called:
        print("::error::verify-board-route-backstop: board-loop.yml calls no step script; "
              "retire moved_body_paste_failures()")
        return 1
    pastes = ('changed_paths="$(git diff --name-only "$BASE_SHA" HEAD)"\n',
              "if grep -q '^\\.github/workflows/' <<<\"$changed_paths\"; then exit 0; fi\n")
    missed = []
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(os.path.join(root, STEP_SCRIPT_DIR), os.path.join(tmp, STEP_SCRIPT_DIR))
        os.makedirs(os.path.join(tmp, ".github", "workflows"))
        workflow = os.path.join(tmp, ".github", "workflows", "board-loop.yml")
        with open(workflow, "w", encoding="utf-8") as fh:
            fh.write(raw)

        def problems():
            text = board_loop_text(workflow)
            return len(workflow_scope_single_home_problems(yaml.safe_load(text), text))

        baseline = problems()
        for name in called:
            script = os.path.join(tmp, STEP_SCRIPT_DIR, name)
            with open(script, encoding="utf-8") as fh:
                original = fh.read()
            for paste in pastes:
                with open(script, "w", encoding="utf-8") as fh:
                    fh.write(original + paste)
                if problems() <= baseline:
                    missed.append((name, paste.strip()))
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(original)
    for name, paste in missed:
        print("::error::verify-board-route-backstop: `{0}` pasted into the moved step body "
              "{1} was NOT caught".format(paste, name))
    if not missed:
        print("[ok] a listing or workflow-path check pasted into any moved step body is caught")
    return len(missed)


EXTRACTED_ASSIGN_RE = re.compile(r"^\s*extracted = (?!False\s*$)(.*)$",
                                 re.MULTILINE)
NORMALIZE_IMPORT = "from board_route_backstop import normalize_category"


def extract_step_problems(workflow_text):
    """#548 review: the route job's extract step must decide `extracted`
    through normalize_category(), the one home route() also reads the
    category through, and import it in that same step. Fails closed when
    the step or its assignment cannot be found."""
    try:
        doc = yaml.safe_load(workflow_text)
        steps = doc["jobs"]["route"]["steps"]
    except (yaml.YAMLError, KeyError, TypeError) as exc:
        return ["board-loop.yml: cannot read jobs.route.steps ({0})".format(exc)]
    runs = [st.get("run", "") for st in steps
            if isinstance(st, dict) and st.get("id") == "extract"]
    if len(runs) != 1:
        return ["board-loop.yml: expected one route step with id extract, "
                "found {0}".format(len(runs))]
    run = runs[0]
    problems = []
    assigns = EXTRACTED_ASSIGN_RE.findall(run)
    if not assigns:
        problems.append("board-loop.yml route extract step: no `extracted = "
                        "...` assignment found")
    for rhs in assigns:
        if "normalize_category(" not in rhs:
            problems.append("board-loop.yml route extract step: `extracted "
                            "= {0}` does not call normalize_category(), so "
                            "it can disagree with route() (#548)".format(rhs))
    if NORMALIZE_IMPORT not in run:
        problems.append("board-loop.yml route extract step does not import "
                        "normalize_category itself")
    # Round-3 review of #1532: the extract and decide steps read
    # `backlog_line` from one_decision_usable() alone, so a proposal is
    # never counted extracted by one and unusable by the other.
    decide = [st.get("run", "") for st in steps
              if isinstance(st, dict) and st.get("id") == "decide"]
    for name, text in (("extract", run), ("decide", decide[0] if decide else "")):
        code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        if ("backlog_line=one_decision_usable(" not in "".join(code.split())
                or re.search(r"backlog_line\s*=\s*(?!one_decision_usable\()", code)):
            problems.append("board-loop.yml route {0} step: normalize_category()/route() "
                            "`backlog_line` is not one_decision_usable(...), its one "
                            "home".format(name))
    if decide and "can_push_workflows=can_push_workflows" not in decide[0]:
        problems.append("board-loop.yml route decide step: route() is not given "
                        "can_push_workflows, so a one-decision option this loop cannot push "
                        "is offered")
    return problems


# Round-3 review of #1532: board_route_backstop.changed_line_count() is the
# one home of the changed-line count; a pasted copy in board-loop.yml drifts.
LINE_COUNT_COPY_RE = re.compile(r"""startswith\(\(\s*["']\+\+\+["']""")


def changed_line_count_problems(workflow_text):
    if LINE_COUNT_COPY_RE.search(workflow_text):
        return ["board-loop.yml counts a diff's changed lines inline -- use "
                "board_route_backstop.changed_line_count(), its one home"]
    if workflow_text.count("changed_line_count(") < 3:
        return ["board-loop.yml: route's decide step, fix's final-diff backstop and "
                "readiness's final-diff check must each count with changed_line_count()"]
    return []


WORKFLOWS_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "workflows")
GROUNDS_ARG = 'grounds=proposal.get("spec-grounds")'
STAGES_PROMPT_REF = "${{ steps.route-stages.outputs.stages }}"
STAGES_IMPORT = "from board_route_backstop import PIPELINE_STAGES"
# A refused spec is routed as a fix and measured by its draft before any
# fix runs, so the prompt asks for a draft for a spec too; and it must not
# tell the agent the gate never widens, which would make "spec" the safe
# hedge this check refuses.
SPEC_DRAFT_ASK = 'for a "spec" as well as a "fix"'
PROMPT_FORBIDDEN = ('empty array when category is "spec"', "never widen it")


def route_grounds_wiring_problems(workflow_text, workflows_dir=WORKFLOWS_DIR):
    """bl-d9e2306f: the route job's decide step hands the proposal's
    `spec-grounds` to route() (without it every agent spec is refused, or,
    with the check removed, none is), the route-stages step reads the
    stage names from PIPELINE_STAGES, the propose prompt lists that output
    and asks for `spec-grounds`, and every PIPELINE_STAGES name is a
    workflow under .github/workflows/. Fails closed when a step is not
    found."""
    try:
        doc = yaml.safe_load(workflow_text)
        steps = {st.get("id"): st for st in doc["jobs"]["route"]["steps"]
                 if isinstance(st, dict) and st.get("id")}
    except (yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:
        return ["board-loop.yml: cannot read jobs.route.steps ({0})".format(exc)]
    problems = []
    decide = (steps.get("decide") or {}).get("run", "")
    code_lines = [ln for ln in decide.splitlines() if not ln.lstrip().startswith("#")]
    if (not any(GROUNDS_ARG in ln for ln in code_lines)
            or not any("grounds_line(" in ln for ln in code_lines)):
        problems.append("board-loop.yml route decide step: route() is not passed `{0}`, or the "
                        "decision record has no grounds_line() (bl-d9e2306f)".format(GROUNDS_ARG))
    stages_step = (steps.get("route-stages") or {}).get("run", "")
    if STAGES_IMPORT not in stages_step:
        problems.append("board-loop.yml route: no route-stages step reading PIPELINE_STAGES "
                        "from board_route_backstop.py")
    prompt = (((steps.get("propose") or {}).get("with") or {}).get("prompt")) or ""
    if STAGES_PROMPT_REF not in prompt or '"spec-grounds"' not in prompt:
        problems.append("board-loop.yml route-propose prompt does not list {0} or ask for "
                        '"spec-grounds"'.format(STAGES_PROMPT_REF))
    prompt_flat = " ".join(prompt.split())
    if SPEC_DRAFT_ASK not in prompt_flat:
        problems.append("board-loop.yml route-propose prompt does not ask for a file-changes "
                        "draft {0}: a refused spec would reach the fix job unmeasured "
                        "(FR-018's pre-push check)".format(SPEC_DRAFT_ASK))
    for phrase in PROMPT_FORBIDDEN:
        if phrase in prompt_flat:
            problems.append("board-loop.yml route-propose prompt still says {0!r}, which a "
                            "refused spec contradicts (bl-d9e2306f)".format(phrase))
    for stage in PIPELINE_STAGES:
        if not os.path.isfile(os.path.join(workflows_dir, stage + ".yml")):
            problems.append("PIPELINE_STAGES names {0!r}, but .github/workflows/{0}.yml does not "
                            "exist".format(stage))
    return problems


# #1489: route proposes "fix" for work blocked on something not yet on
# main, so the fixer must be told it may get such work and must never
# rebuild the blocker (which, with the blocker an open PR, opened a silent
# duplicate of that PR's work); its way out -- committing nothing -- must
# be held by the fix job, never pushed. The route prompt must say the same.
ROUTE_BLOCKED_RULE = ('The fixer never rebuilds work that is not yet on main; when nothing '
                      'can be built without it, the fixer commits nothing and the loop holds '
                      'the item for a person')
FIXER_BLOCKED_ASK = ('Never rebuild or duplicate work that is not yet on main',
                     'When nothing can be built without that work, commit nothing',
                     # The fixer is told to commit as it goes, and the hold
                     # compares trees, so a fixer that committed before it
                     # found the blocker must undo it (code review of #1552).
                     'If you already committed changes before you found that, undo them '
                     'with Edit or Write and commit the undo',
                     # It cannot delete a file it added, only empty it.
                     'empty a file you added (write it with no content)')
FIXER_FORBIDDEN = ("Route already decided this issue is fix-shaped and small",)
# The comparison lives in board_no_change.py: a file the fixer added and
# then emptied (it cannot delete one) is no change, which a plain
# `git diff --quiet "$BASE_SHA" HEAD --` would push as one (code review
# of #1552).
NO_CHANGE_DIFF = 'python3 -I "$RUNNER_TEMP/wc-pristine/scripts/board_no_change.py" --base-sha "$BASE_SHA"'
NO_CHANGE_GATE = "steps.no-change-hold.outputs.held == 'false'"
# The hold posts the fixer's "issue" part as its reason, so the schema
# must ask for the blocker there (code review of #1552).
FIXER_ISSUE_PART = ('"issue": "what the issue is, in one sentence; when you commit nothing, '
                    'why (what the fix waits on, or that main already fixes it)"')
# A fixer that ran unhealthy (a 429, the turn ceiling) and committed
# nothing made no choice: it fails the step and is never stalled, and
# its verdict reaches fix through a fix-agent output (code review of #1552).
AGENT_VERDICT_OUTPUT = ("agent-verdict", "${{ steps.fix-verdict.outputs.verdict }}")
AGENT_VERDICT_ENV = ("AGENT_VERDICT", "${{ needs.fix-agent.outputs.agent-verdict }}")
UNHEALTHY_CHECK = 'if [ "${AGENT_VERDICT:-}" != "healthy" ]; then'
STALL_CALL = 'board_item_marker.py" --step stalled'
# A fixer that ran unhealthy and committed nothing is labelled as that,
# not as a broken check (code review of #1552, pass 3).
NO_CHANGE_UNHEALTHY_OUTPUT = 'echo "unhealthy=true" >> "$GITHUB_OUTPUT"'
NO_CHANGE_UNHEALTHY_LABEL = ("steps.no-change-hold.outputs.unhealthy == 'true' && "
                             "'fix: no change (fixer unhealthy)'")
# A failed no-change check must not read as a gate-suite pass either.
NO_CHANGE_FAILED_LABEL = "steps.no-change-hold.outcome == 'failure' && 'fix: no-change check failed'"
# Only a real change (git diff exit 1) is held=false; any other non-zero
# exit fails the step (code review of #1552).
NO_CHANGE_BRANCHES = (('if [ "$rc" -eq 1 ]; then', 'echo "held=false" >> "$GITHUB_OUTPUT"'),
                      ('elif [ "$rc" -ne 0 ]; then', None))
# A held run's outcome record must not read as a pushed fix.
NO_CHANGE_RUN_LABEL = "steps.no-change-hold.outputs.held == 'true' && 'fix: no change (held)'"


REFUSED_NOTE_CALL = 'board_route_backstop.py" --refused-spec-note "${ROUTE_REASON:-}")"'
REFUSED_NOTE_REASON_ENV = "ROUTE_REASON: ${{ steps.route-reason.outputs.reason }}"
REFUSED_NOTE_BODY = "pr_body=\"$(printf '%s\\n\\n%s' \"$pr_body\" \"$refused_note\")\""
REFUSED_NOTE_MARKER = "printf '%s\\n\\n%s\\n' \"$issue_note\" \"$marker\" > \"$RUNNER_TEMP/board-fix-marker.txt\""
# Code review of #1641, pass 1: the issue's copy names the PR and the
# backlog line; a render failure warns; a final-diff breach (which files
# its own spec-proposal) gets no note asking for one.
REFUSED_NOTE_ISSUE_CALL = ('board_route_backstop.py" --refused-spec-note "${ROUTE_REASON:-}" '
                           '"$pr_url" "${BOARD_LINE_ID:-}")"')
REFUSED_NOTE_WARNING = "::warning::board-loop fix: the refused-spec note could not be rendered"
REFUSED_NOTE_BREACH_ENV = "FINAL_DIFF_BREACH: ${{ steps.final-diff-backstop.outputs.breach }}"
REFUSED_NOTE_BREACH_GUARD = 'if [ "${FINAL_DIFF_BREACH:-}" != "true" ]; then'
# Code review of #1641, pass 2: a fix resumed in a later run skips route,
# so the fix job reads the reason in one step (route-reason): route's own
# when route ran, else the stall comment's record. Both stall comments
# open with the note, so the record exists to read back.
ROUTE_REASON_STEP = "route-reason"
ROUTE_REASON_ENV = {"ROUTE_RESULT": "${{ needs.route.result }}",
                    "ROUTE_REASON": "${{ needs.route.outputs.reason }}",
                    "BRANCH": "${{ steps.base.outputs.branch }}"}
ROUTE_REASON_SAME_RUN = 'if [ "${ROUTE_RESULT:-}" = "success" ]; then'
ROUTE_REASON_RECORD_CALL = ('board_route_backstop.py" --refused-spec-on-record '
                            '"$RUNNER_TEMP/board-fix-route-comments.json" "$BOT_LOGIN" "$BRANCH")"')
# Code review of #1641, pass 3: the comments are fetched to the file the
# record call reads, and every step that reads the reason (the PR's note
# and the final-diff backstop's answered_option check) reads route-reason's
# output, after it -- route's raw output is empty on a resumed fix.
ROUTE_REASON_FETCH = '| jq -s \'.\' > "$RUNNER_TEMP/board-fix-route-comments.json"'
ROUTE_REASON_READERS = ("push-pr", "final-diff-backstop")
STALL_STEPS = ("Comment the failing gate on the issue (fixer, gate suite red)",
               "Hold a fix the fixer made no change for (fix)")
STALL_NOTE_CALL = ('board_route_backstop.py" --refused-spec-note-stalled "${ROUTE_REASON:-}" '
                   '"${BOARD_LINE_ID:-}")"')
STALL_NOTE_PREPEND = '[ -z "$stall_note" ] || body="$(printf \'%s\\n\\n%s\' "$stall_note" "$body")"'
STALL_NOTE_POST = 'gh issue comment "$ISSUE_NUMBER" -R "$GITHUB_REPOSITORY" --body "$body"'


def refused_spec_note_problems(workflow_text):
    """#1490: when route() refused the agent's own spec (`spec_ungrounded`)
    the fix job's "Open the PR" step (id push-pr) reads route's reason,
    asks refused_spec_note() for the note, and puts it in the PR body and
    the issue's marker comment. Without this, a wrongly refused spec opened
    an ordinary-looking fix PR. Fails closed when the step is not found."""
    try:
        doc = yaml.safe_load(workflow_text)
        steps = {st.get("id"): st for st in doc["jobs"]["fix"]["steps"]
                 if isinstance(st, dict) and st.get("id")}
    except (yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:
        return ["board-loop.yml: cannot read jobs.fix.steps ({0})".format(exc)]
    step = steps.get("push-pr")
    if not step:
        return ["board-loop.yml fix job: no push-pr step (#1490)"]
    env = step.get("env") or {}
    run_text = step.get("run") or ""
    code = "\n".join(ln for ln in run_text.splitlines() if not ln.lstrip().startswith("#"))
    problems = []
    if "ROUTE_REASON: " + str(env.get("ROUTE_REASON")) != REFUSED_NOTE_REASON_ENV:
        problems.append("board-loop.yml fix push-pr: env ROUTE_REASON is not route's reason (#1490)")
    if "FINAL_DIFF_BREACH: " + str(env.get("FINAL_DIFF_BREACH")) != REFUSED_NOTE_BREACH_ENV:
        problems.append("board-loop.yml fix push-pr: env FINAL_DIFF_BREACH is not the final-diff "
                        "backstop's breach (#1490)")
    for needle, what in ((REFUSED_NOTE_CALL, "does not ask refused_spec_note() for the note"),
                         (REFUSED_NOTE_BODY, "does not add the note to the PR body"),
                         (REFUSED_NOTE_ISSUE_CALL, "does not name the PR and line in the issue's note"),
                         (REFUSED_NOTE_MARKER, "does not put the note in the issue's marker comment"),
                         (REFUSED_NOTE_WARNING, "drops a note that failed to render without a warning"),
                         (REFUSED_NOTE_BREACH_GUARD,
                          "adds the note on a final-diff breach, which files its own spec-proposal")):
        if needle not in code:
            problems.append("board-loop.yml fix push-pr: {0} (#1490)".format(what))
    if code.find(REFUSED_NOTE_BODY) > code.find("gh pr create") >= 0:
        problems.append("board-loop.yml fix push-pr: the note is added after the PR is opened (#1490)")
    return problems + route_reason_problems(doc)


def _code(step):
    return "\n".join(ln for ln in (step.get("run") or "").splitlines()
                     if not ln.lstrip().startswith("#"))


def route_reason_problems(doc):
    """Code review of #1641, pass 2: the reason push-pr reads survives a
    resumed fix. Step route-reason passes route's reason through when route
    ran and otherwise asks refused_spec_on_record() about the issue's
    comments; both stall comments open with the stalled note, and the step
    precedes them. Fails closed when a step is not found."""
    steps = [st for st in doc["jobs"]["fix"]["steps"] if isinstance(st, dict)]
    ids = [st.get("id") for st in steps]
    names = [st.get("name") for st in steps]
    if ROUTE_REASON_STEP not in ids:
        return ["board-loop.yml fix: no route-reason step -- a resumed fix loses a refused "
                "spec's note (#1490)"]
    step = steps[ids.index(ROUTE_REASON_STEP)]
    problems = []
    env = step.get("env") or {}
    for key, want in ROUTE_REASON_ENV.items():
        if str(env.get(key)) != want:
            problems.append("board-loop.yml fix route-reason: env {0} is not {1} (#1490)".format(key, want))
    code = _code(step)
    if ROUTE_REASON_SAME_RUN not in code:
        problems.append("board-loop.yml fix route-reason: does not pass route's reason through "
                        "when route ran (#1490)")
    if ROUTE_REASON_RECORD_CALL not in code:
        problems.append("board-loop.yml fix route-reason: does not read a resumed fix's reason "
                        "back from the issue (#1490)")
    if ROUTE_REASON_FETCH not in code:
        problems.append("board-loop.yml fix route-reason: does not fetch the comments to the file "
                        "it reads (#1490)")
    for reader in ROUTE_REASON_READERS:
        if reader not in ids:
            problems.append("board-loop.yml fix: no {0} step (#1490)".format(reader))
            continue
        if ids.index(reader) < ids.index(ROUTE_REASON_STEP):
            problems.append("board-loop.yml fix {0}: runs before route-reason (#1490)".format(reader))
        if ("ROUTE_REASON: " + str((steps[ids.index(reader)].get("env") or {}).get("ROUTE_REASON"))
                != REFUSED_NOTE_REASON_ENV):
            problems.append("board-loop.yml fix {0}: env ROUTE_REASON is not route-reason's -- "
                            "route's own is empty on a resumed fix (#1490)".format(reader))
    for name in STALL_STEPS:
        if name not in names:
            problems.append("board-loop.yml fix: no step {0!r} (#1490)".format(name))
            continue
        stall = steps[names.index(name)]
        if names.index(name) < ids.index(ROUTE_REASON_STEP):
            problems.append("board-loop.yml fix {0!r}: runs before route-reason (#1490)".format(name))
        if "ROUTE_REASON: " + str((stall.get("env") or {}).get("ROUTE_REASON")) != REFUSED_NOTE_REASON_ENV:
            problems.append("board-loop.yml fix {0!r}: env ROUTE_REASON is not route-reason's "
                            "(#1490)".format(name))
        code = _code(stall)
        for needle, what in ((STALL_NOTE_CALL, "does not ask for the stalled note"),
                             (STALL_NOTE_PREPEND, "does not open the comment with the note"),
                             (STALL_NOTE_POST, "does not post the body carrying the note")):
            if needle not in code:
                problems.append("board-loop.yml fix {0!r}: {1} (#1490)".format(name, what))
    return problems


def refused_spec_record_failures():
    """Code review of #1641, pass 2: refused_spec_on_record() reads a
    resumed fix's refusal back from the newest loop-authored comment whose
    marker names the branch, and the CLI forms the fix job runs agree."""
    failures = 0
    bot = "wc[bot]"
    stalled = refused_spec_note("spec_ungrounded", stalled=True)

    def comment(body, branch, at, login=bot, kind="Bot"):
        marker = '<!-- wing-commander-board-item: {0} -->'.format(
            json.dumps({"step": "stalled", "branch": branch}))
        return {"body": "{0}\n\n{1}".format(body, marker) if body else marker,
                "created_at": at, "user": {"login": login, "type": kind}}

    cases = (
        ("stall comment opens with the note", [comment(stalled, "fix/9-a", "2")], True),
        ("stall comment has no note", [comment("The fixer made no change", "fix/9-a", "2")], False),
        ("an older attempt's note on the same branch",
         [comment(stalled, "fix/9-a", "1"), comment("The fixer made no change", "fix/9-a", "2")], False),
        ("a newer stall still carries it",
         [comment("x", "fix/9-a", "1"), comment(stalled, "fix/9-a", "3")], True),
        ("another branch's note", [comment(stalled, "fix/9-b", "2")], False),
        ("a newer comment on another branch does not hide it",
         [comment(stalled, "fix/9-a", "2"), comment("x", "fix/9-b", "3")], True),
        ("not the loop's author", [comment(stalled, "fix/9-a", "2", login="someone")], False),
        ("the note only quoted inside the body",
         [comment("The fixer made no change:\n\n" + stalled, "fix/9-a", "2")], False),
        ("no comments", [], False),
    )
    for label, comments, want in cases:
        if refused_spec_on_record(comments, bot, "fix/9-a") != want:
            failures += 1
            print("::error::verify-board-route-backstop: refused_spec_on_record ({0}) is not "
                  "{1} (#1490).".format(label, want))
    if refused_spec_on_record([comment(stalled, "", "2")], bot, ""):
        failures += 1
        print("::error::verify-board-route-backstop: refused_spec_on_record() matched an empty branch.")
    if not (stalled.startswith(REFUSED_SPEC_LEAD) and "close this PR" not in stalled
            and refused_spec_note("under_threshold", stalled=True) == ""):
        failures += 1
        print("::error::verify-board-route-backstop: the stalled note is not the lead without a PR "
              "(#1490).")
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_route_backstop.py")
    tmp = tempfile.mkdtemp()
    try:
        good = os.path.join(tmp, "comments.json")
        with open(good, "w", encoding="utf-8") as fh:
            json.dump([comment(stalled, "fix/9-a", "2")], fh)
        bad = os.path.join(tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        for args, want_rc, want_out in (
                (["--refused-spec-on-record", good, bot, "fix/9-a"], 0, "spec_ungrounded"),
                (["--refused-spec-on-record", good, bot, "fix/9-b"], 0, ""),
                (["--refused-spec-on-record", bad, bot, "fix/9-a"], 2, ""),
                (["--refused-spec-on-record", os.path.join(tmp, "missing.json"), bot, "fix/9-a"], 2, ""),
                (["--refused-spec-note-stalled", "spec_ungrounded", ""], 0, stalled),
                (["--refused-spec-note-stalled", "spec_ungrounded", "L-3"], 0,
                 refused_spec_note("spec_ungrounded", line_id="L-3", stalled=True)),
                (["--refused-spec-note-stalled", "under_threshold", ""], 0, "")):
            proc = subprocess.run([sys.executable, "-I", script] + args,
                                  capture_output=True, text=True, check=False)
            if proc.returncode != want_rc or proc.stdout.strip() != want_out:
                failures += 1
                print("::error::verify-board-route-backstop: board_route_backstop.py {0!r} exited "
                      "{1} with {2!r}, want {3} with {4!r} (#1490).".format(
                          args, proc.returncode, proc.stdout.strip(), want_rc, want_out))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return failures


def blocked_work_problems(workflow_text):
    """#1489: the route-propose prompt (blocked work is a "fix") and the
    fixer prompt agree -- the fixer is told it may get blocked work, never
    rebuilds it and commits nothing instead -- and the fix job holds a
    branch with no change (stalled, never pushed) before any push step.
    Fails closed when a step is not found."""
    try:
        doc = yaml.safe_load(workflow_text)
        route_steps = {st.get("id"): st for st in doc["jobs"]["route"]["steps"]
                       if isinstance(st, dict) and st.get("id")}
        agent_steps = {st.get("id"): st for st in doc["jobs"]["fix-agent"]["steps"]
                       if isinstance(st, dict) and st.get("id")}
        fix_steps = {st.get("id"): st for st in doc["jobs"]["fix"]["steps"]
                     if isinstance(st, dict) and st.get("id")}
    except (yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:
        return ["board-loop.yml: cannot read the route, fix-agent or fix job's steps "
                "({0})".format(exc)]
    problems = []

    def flat_prompt(steps, step_id):
        return " ".join(((((steps.get(step_id) or {}).get("with") or {}).get("prompt"))
                         or "").split())

    route_prompt = flat_prompt(route_steps, "propose")
    fixer_prompt = flat_prompt(agent_steps, "fixer")
    if ROUTE_BLOCKED_RULE not in route_prompt:
        problems.append("board-loop.yml route-propose prompt does not say what the fixer does "
                        "with blocked work ({0!r}) (#1489)".format(ROUTE_BLOCKED_RULE))
    for phrase in FIXER_BLOCKED_ASK:
        if phrase not in fixer_prompt:
            problems.append("board-loop.yml fixer prompt does not say {0!r}: route proposes "
                            "\"fix\" for blocked work, and a fixer with no way out rebuilds "
                            "the blocker (#1489)".format(phrase))
    if FIXER_ISSUE_PART not in fixer_prompt:
        problems.append("board-loop.yml fixer prompt's explanation schema does not ask for "
                        "what the fix waits on in \"issue\" ({0!r}), which the no-change "
                        "hold posts as the fixer's reason (#1489)".format(FIXER_ISSUE_PART))
    for phrase in FIXER_FORBIDDEN:
        if phrase in fixer_prompt:
            problems.append("board-loop.yml fixer prompt still says {0!r}, which the route "
                            "prompt's blocked-work rule contradicts (#1489)".format(phrase))
    hold = fix_steps.get("no-change-hold") or {}
    hold_code = [ln for ln in str(hold.get("run", "")).splitlines()
                 if not ln.lstrip().startswith("#")]
    if (not any(NO_CHANGE_DIFF in ln for ln in hold_code)
            or not any("--step stalled" in ln and '--add-label "board:stalled"' in ln
                       for ln in hold_code)
            or not any('echo "held=true"' in ln for ln in hold_code)):
        problems.append("board-loop.yml fix job: no no-change-hold step that compares the "
                        "branch with its base ({0}) and stalls an unchanged one (#1489)".format(
                            NO_CHANGE_DIFF))
    stripped = [ln.strip() for ln in hold_code]
    for cond, then in NO_CHANGE_BRANCHES:
        at = stripped.index(cond) if cond in stripped else -1
        if at < 0 or at + 1 >= len(stripped) or (
                then is not None and stripped[at + 1] != then) or (
                then is None and not any(ln == "exit 1" for ln in stripped[at + 1:at + 4])):
            problems.append("board-loop.yml fix job: no-change-hold does not branch {0!r} -> "
                            "{1!r}: only a real change may be pushed, and an unreadable diff "
                            "must fail the step (#1489)".format(cond, then or "exit 1"))
    agent_outputs = doc["jobs"]["fix-agent"].get("outputs") or {}
    hold_env = hold.get("env") or {}
    if (agent_outputs.get(AGENT_VERDICT_OUTPUT[0]) != AGENT_VERDICT_OUTPUT[1]
            or hold_env.get(AGENT_VERDICT_ENV[0]) != AGENT_VERDICT_ENV[1]):
        problems.append("board-loop.yml: no-change-hold does not read the fixer's agent verdict "
                        "(fix-agent output {0}: {1}; step env {2}: {3}) (#1489)".format(
                            *(AGENT_VERDICT_OUTPUT + AGENT_VERDICT_ENV)))
    at = stripped.index(UNHEALTHY_CHECK) if UNHEALTHY_CHECK in stripped else -1
    stall_at = next((i for i, ln in enumerate(stripped) if STALL_CALL in ln), -1)
    if (at < 0 or stall_at < 0 or at > stall_at
            or not any(ln == "exit 1" for ln in stripped[at + 1:at + 4])
            or NO_CHANGE_UNHEALTHY_OUTPUT not in stripped[at + 1:at + 4]):
        problems.append("board-loop.yml fix job: no-change-hold does not fail on an unhealthy "
                        "fixer ({0!r} -> exit 1) before it stalls the item: a 429 or a turn "
                        "ceiling would be held as a choice to commit nothing (#1489)".format(
                            UNHEALTHY_CHECK))
    label = " ".join(str(((next((st for st in doc["jobs"]["fix"]["steps"]
                                  if isinstance(st, dict)
                                  and st.get("name") == "Record run outcome (fix)"), {})
                            .get("with") or {}).get("run-label")) or "").split())
    if NO_CHANGE_RUN_LABEL not in label:
        problems.append("board-loop.yml fix job: the run-outcome record does not label a "
                        "no-change hold ({0!r}), so a stall reads as 'fix: gate-suite pass' "
                        "(#1489)".format(NO_CHANGE_RUN_LABEL))
    if NO_CHANGE_UNHEALTHY_LABEL not in label or (
            NO_CHANGE_FAILED_LABEL in label
            and label.index(NO_CHANGE_UNHEALTHY_LABEL) > label.index(NO_CHANGE_FAILED_LABEL)):
        problems.append("board-loop.yml fix job: the run-outcome record does not label an "
                        "unhealthy fixer's unchanged branch ({0!r}) ahead of a failed check, so "
                        "a 429 or turn ceiling reads as 'fix: no-change check failed' "
                        "(#1489)".format(NO_CHANGE_UNHEALTHY_LABEL))
    if NO_CHANGE_FAILED_LABEL not in label:
        problems.append("board-loop.yml fix job: the run-outcome record does not label a failed "
                        "no-change check ({0!r}), so it reads as 'fix: gate-suite pass' "
                        "(#1489)".format(NO_CHANGE_FAILED_LABEL))
    if NO_CHANGE_GATE not in str((fix_steps.get("push-hold") or {}).get("if", "")):
        problems.append("board-loop.yml fix job: push-hold (and so the push) does not wait on "
                        "{0} (#1489)".format(NO_CHANGE_GATE))
    return problems


def hold_wiring_problems(workflow_text):
    """Board reset of 2026-10-01: route's decide step passes
    workflow_push_blocked_paths()'s result into route() and the drafted
    diff's own contract check (drafted_contract_widened()) as its
    widened paths, and a `hold` verdict is acted on by a step that stalls
    the issue -- otherwise a hold verdict would fall through every step
    and leave the item silently unrouted. Fails closed when either step
    cannot be found."""
    try:
        doc = yaml.safe_load(workflow_text)
        steps = doc["jobs"]["route"]["steps"]
    except (yaml.YAMLError, KeyError, TypeError) as exc:
        return ["board-loop.yml: cannot read jobs.route.steps ({0})".format(exc)]
    problems = []
    decide = [st for st in steps if isinstance(st, dict) and st.get("id") == "decide"]
    if len(decide) != 1:
        return ["board-loop.yml: expected one route step with id decide, "
                "found {0}".format(len(decide))]
    run = str(decide[0].get("run", ""))
    for needle, why in (
            ("workflow_push_blocked_paths(", "computes the paths this loop cannot push"),
            ("workflow_push_blocked=blocked", "passes them into route()"),
            ("drafted_contract_widened(file_changes, read_text, unknown=contract_unknown)",
             "checks the drafted diff for a contract change"),
            ("contract_unknown_paths=contract_unknown",
             "tells a hold which paths' contract effect went unchecked"),
            ("widened_paths_override=widened", "passes that check into route()"),
            ('agent_rate_limited=os.environ.get("ROUTE_AGENT_VERDICT") == "rate-limited"',
             "defers a rate-limited agent's missing proposal instead of filing a spec")):
        if needle not in run:
            problems.append("board-loop.yml route decide step: `{0}` not found -- it no "
                            "longer {1}".format(needle, why))
    env = decide[0].get("env") or {}
    if str(env.get("ROUTE_AGENT_VERDICT", "")).replace(" ", "") != "${{steps.route-verdict.outputs.verdict}}":
        problems.append("board-loop.yml route decide step: ROUTE_AGENT_VERDICT is not "
                        "the route agent's own verdict (steps.route-verdict.outputs.verdict) "
                        "-- a rate-limited route would default to spec again")
    holds = [st for st in steps if isinstance(st, dict)
             and "steps.decide.outputs.verdict == 'hold'" in str(st.get("if", ""))]
    if len(holds) != 1:
        problems.append("board-loop.yml route job: expected exactly one step gated on "
                        "`steps.decide.outputs.verdict == 'hold'`, found {0}".format(len(holds)))
    return problems + workflow_scope_single_home_problems(doc, workflow_text)


# The three workflow-scope hold sites (found by the code review of #921):
# (job, --site value, step name). board_workflow_scope_hold.py is the one
# home of the path check and the hold sequence; each site calls it.
# spec 095 split the fix and review-fixup holds into their own steps ahead
# of the hardened push, in the publishing jobs.
HOLD_SITES = (
    ("route", "route", "Hold a workflow-file fix for a maintainer"),
    ("fix", "fix", "Hold a workflow-file fix for a maintainer (fix)"),
    ("review-fixup-publish", "review-fixup",
     "Hold a workflow-file follow-up for a maintainer (review-fixup)"),
)
HOLD_HELPER = "board_workflow_scope_hold.py"
CAN_PUSH_EXPR = "${{ vars.WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS == 'true' }}"
# An inline copy of the check: a shell test of a path against
# .github/workflows/ (grep, case or [[ ]]), anywhere in board-loop.yml.
INLINE_CHECK_RE = re.compile(
    r"^[^#\n]*(?:\bgrep\b|\bcase\b|\[\[)[^#\n]*\.github/workflows/", re.MULTILINE)
# An inline copy of the hold comment's prose.
INLINE_HOLD_PROSE = "which this loop cannot push"


def workflow_scope_single_home_problems(doc, workflow_text):
    """Each hold site calls board_workflow_scope_hold.py with its own
    --site, the board:stalled label named at the call site, and the
    maintainer's CAN_PUSH_WORKFLOWS switch; and board-loop.yml carries no
    second copy of the check or of the hold comment."""
    problems = []
    jobs = (doc or {}).get("jobs") or {}
    for job, site, name in HOLD_SITES:
        steps = [st for st in (jobs.get(job) or {}).get("steps") or []
                 if isinstance(st, dict) and st.get("name") == name]
        if len(steps) != 1:
            problems.append("board-loop.yml {0} job: expected one step named {1!r}, found "
                            "{2}".format(job, name, len(steps)))
            continue
        run = str(steps[0].get("run", ""))
        if not re.search(re.escape(HOLD_HELPER) + r'"? --site ' + re.escape(site) + " ", run):
            problems.append("board-loop.yml {0} job, {1!r}: no `{2} --site {3}` call -- the "
                            "workflow-scope check and hold must go through it".format(
                                job, name, HOLD_HELPER, site))
        for needle in ('--add-label "board:stalled"',
                       '--can-push-workflows "$CAN_PUSH_WORKFLOWS"'):
            if needle not in run:
                problems.append("board-loop.yml {0} job, {1!r}: `{2}` not found -- the "
                                "workflow-scope check and hold must go through {3}".format(
                                    job, name, needle, HOLD_HELPER))
        if site == "route" and "--route-decision " not in run:
            problems.append("board-loop.yml route job, {0!r}: the helper is not given "
                            "--route-decision, so contract-unchecked paths go unnamed".format(name))
        if site != "route" and not re.search(r'--diff-base "\$[A-Z_]+"', run):
            problems.append("board-loop.yml {0} job, {1!r}: the helper is not given "
                            "--diff-base, so it never lists the real diff itself (#889: "
                            "quotePath, renames) nor checks its contract".format(job, name))
        if '[ "$held"' not in run:
            problems.append("board-loop.yml {0} job, {1!r}: the helper's held/clear answer "
                            "is never read".format(job, name))
        env = steps[0].get("env") or {}
        if str(env.get("CAN_PUSH_WORKFLOWS", "")).replace(" ", "") != CAN_PUSH_EXPR.replace(" ", ""):
            problems.append("board-loop.yml {0} job, {1!r}: CAN_PUSH_WORKFLOWS is not "
                            "`{2}`".format(job, name, CAN_PUSH_EXPR))
    for m in INLINE_CHECK_RE.finditer(workflow_text):
        problems.append("board-loop.yml:{0}: an inline `.github/workflows/` path check -- "
                        "use {1}, the check's one home".format(
                            workflow_text.count("\n", 0, m.start()) + 1, HOLD_HELPER))
    if INLINE_HOLD_PROSE in workflow_text:
        problems.append("board-loop.yml: an inline copy of the workflow-scope hold comment "
                        "(`{0}`) -- {1} is its one home".format(INLINE_HOLD_PROSE, HOLD_HELPER))
    return problems + diff_listing_problems(doc, workflow_text)


# A changed-path listing spelled in board-loop.yml (#889): `git diff
# --name-only` C-quotes a non-ASCII path under core.quotePath and detects
# renames, so a `.github/workflows/é.yml` edit, or a workflow_call workflow
# moved out of .github/workflows/, read as no workflow file / no contract
# removed. board_route_backstop.diff_name_list() is the listing's one home.
NAME_LISTING_RE = re.compile(r"^[^#\n]*\bgit\b[^#\n]*\bdiff\b[^#\n]*--name-(?:only|status)",
                             re.MULTILINE)
# (job, step id) of the final-diff checks that read a patch and its paths.
FINAL_DIFF_STEPS = (("fix", "final-diff-backstop"), ("readiness", "final-diff-backstop"))


def diff_listing_problems(doc, workflow_text):
    problems = []
    for m in NAME_LISTING_RE.finditer(workflow_text):
        problems.append("board-loop.yml:{0}: a `git diff --name-only` listing -- use "
                        "board_route_backstop.diff_name_list() (-z, --no-renames), the "
                        "listing's one home (#889)".format(
                            workflow_text.count("\n", 0, m.start()) + 1))
    jobs = (doc or {}).get("jobs") or {}
    for job, step_id in FINAL_DIFF_STEPS:
        steps = [st for st in (jobs.get(job) or {}).get("steps") or []
                 if isinstance(st, dict) and st.get("id") == step_id]
        if len(steps) != 1:
            problems.append("board-loop.yml {0} job: expected one step with id {1}, found "
                            "{2}".format(job, step_id, len(steps)))
            continue
        run = str(steps[0].get("run", ""))
        if "diff_name_list(" not in run:
            problems.append("board-loop.yml {0} job, {1}: its paths are not listed by "
                            "diff_name_list()".format(job, step_id))
        diffs = [line for line in run.splitlines()
                 if re.search(r"\bgit\b.*\bdiff\b", line) and not line.lstrip().startswith("#")]
        if not diffs:
            problems.append("board-loop.yml {0} job, {1}: no `git diff` patch found".format(
                job, step_id))
        for line in diffs:
            if "--no-renames" not in line or "core.quotePath=false" not in line:
                problems.append("board-loop.yml {0} job, {1}: `{2}` lacks --no-renames or "
                                "core.quotePath=false, so its patch disagrees with its "
                                "paths (#889)".format(job, step_id, line.strip()))
    return problems


LABELS_CONTRACT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "specs",
    "057-autonomous-board-loop", "contracts", "labels-and-cross-links.md")
# What the board:stalled row must say of each HOLD_SITES site, in order.
STALLED_ROW_SOURCES = ("route's `hold` verdict", "the fix job's pre-push check",
                       "review-fixup's pre-push check")


def stalled_sources_problems(text=None):
    """Spec 057's labels contract lists every source of board:stalled; each
    workflow-scope hold site is one (review-fixup's, added by #901, was
    missing -- found by the code review of #953)."""
    if text is None:
        try:
            with open(LABELS_CONTRACT, encoding="utf-8") as fh:
                text = fh.read()
        except OSError as exc:
            return ["cannot read {0}: {1}".format(LABELS_CONTRACT, exc)]
    rows = [line for line in text.splitlines() if line.startswith("| `board:stalled` |")]
    if len(rows) != 1:
        return ["labels-and-cross-links.md: expected one `board:stalled` row, found "
                "{0}".format(len(rows))]
    return ["labels-and-cross-links.md: the `board:stalled` row does not name {0!r} as a "
            "source, though board-loop.yml's {1} site holds with it".format(phrase, site[1])
            for phrase, site in zip(STALLED_ROW_SOURCES, HOLD_SITES) if phrase not in rows[0]]


# bl-bfd2e139 (found by the code review of #1307): the hold comments and the
# comments above the three hold sites said the App "holds no Workflows
# permission", but the App has held it since July and the real condition is
# that this loop is not set to push workflow files
# (`WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` off). The retired claim is
# refused in every file that described the hold; the alternation is spelled
# so this file's own source does not match it. The constitution (Principle
# X) joined the list with its 3.0.1 amendment, which corrected the same
# claim there; its amendment history keeps the old wording verbatim and is
# not listed.
RETIRED_WORKFLOWS_CLAIM = re.compile(
    r"\b(?:holds|has|holding|having)(?:\s+|\s*#\s*)no(?:\s+|\s*#\s*)Workflows"
    r"(?:\s+|\s*#\s*)permission", re.IGNORECASE)
RETIRED_CLAIM_FILES = tuple(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, *parts)
    for parts in ((".github", "workflows", "board-loop.yml"),
                  (".github", "scripts", "board_workflow_scope_hold.py"),
                  (".github", "scripts", "board_route_backstop.py"),
                  (".github", "scripts", "verify-board-review-fixup-push.py"),
                  ("docs", "architecture.md"),
                  (".specify", "memory", "constitution.md")))
CONSTITUTION = RETIRED_CLAIM_FILES[-1]
# Principle X's held-change clause as 3.0.1 reads, and as 3.0.0 read: the
# self-test puts the retired wording back into the real constitution text.
CONSTITUTION_CORRECTED_CLAUSE = (
    "A fix-shaped change the loop is not set to push (a workflow file, while the "
    "repository setting `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` is off; a push also "
    "needs the App's Workflows permission) stays fix-shaped")
CONSTITUTION_RETIRED_CLAUSE = (
    "A fix-shaped change the loop's own credential cannot push (a workflow file, while "
    "the App " + "holds no" + " Workflows permission) stays fix-shaped")


def retired_claim_problems(text, name):
    """One problem per place `text` says the App holds (or has) no Workflows
    permission, including a comment wrapped across two lines."""
    return ["{0}:{1}: says the App holds no Workflows permission; the hold is the loop "
            "not being set to push workflow files (`WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` "
            "off; a push also needs the App's Workflows permission) -- bl-bfd2e139".format(
                name, text.count("\n", 0, match.start()) + 1)
            for match in RETIRED_WORKFLOWS_CLAIM.finditer(text)]


class _Proc:
    def __init__(self, returncode):
        self.returncode = returncode


def _git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t"]
                          + list(args), check=True, capture_output=True).stdout


def _make_repo(tmp, base_files, head_files, renames=()):
    """A git repository at tmp/repo: `base_files` ({path: text}) committed,
    then `renames` ((old, new) `git mv`s) and `head_files` ({path: text, or
    None to delete}) committed on top. Returns (repo, base sha)."""
    repo = os.path.join(tmp, "repo")
    os.makedirs(repo)
    _git(repo, "init", "-q")

    def write(files):
        for path, text in files.items():
            full = os.path.join(repo, path)
            if text is None:
                _git(repo, "rm", "-q", "--", path)
                continue
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)
            _git(repo, "add", "--", path)

    write(dict(base_files or {}, **{"README": "r\n"}))
    _git(repo, "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD").decode().strip()
    for old, new in renames:
        os.makedirs(os.path.dirname(os.path.join(repo, new)), exist_ok=True)
        _git(repo, "mv", old, new)
    write(head_files or {})
    _git(repo, "commit", "-q", "--allow-empty", "-m", "head")
    return repo, base


def _run_hold(argv, head_files=None, fail_on=None, decision=None, decision_text=None,
              base_files=None, renames=()):
    """Runs board_workflow_scope_hold.main() with a recording `gh` stub;
    `fail_on` ("edit" or "comment") makes that gh call fail. Fix and
    review-fixup run in a real repository whose head commit changes
    `head_files` (and `renames`) from `base_files`, passed as --diff-base;
    route reads `decision` (or the raw `decision_text`, "" for a missing
    file). Returns (rc, stdout, gh calls, step-summary text, stderr)."""
    import io
    import tempfile
    from contextlib import redirect_stderr, redirect_stdout
    import board_workflow_scope_hold as hold_mod
    calls = []

    def run(args, **_kwargs):
        calls.append(list(args))
        return _Proc(1 if fail_on and args[:3] == ["gh", "issue", fail_on] else 0)

    cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        summary = os.path.join(tmp, "summary")
        open(summary, "w").close()
        decision_path = os.path.join(tmp, "decision.json")
        if decision is not None:
            with open(decision_path, "w", encoding="utf-8") as fh:
                json.dump({"decision": decision}, fh)
        elif decision_text:
            with open(decision_path, "w", encoding="utf-8") as fh:
                fh.write(decision_text)
        if "route" in argv:
            argv = argv + ["--route-decision", decision_path]
        else:
            repo, base = _make_repo(tmp, base_files, head_files, renames)
            argv = argv + ["--diff-base", base]
            os.chdir(repo)
        saved = {k: os.environ.get(k) for k in ("GITHUB_REPOSITORY", "GITHUB_STEP_SUMMARY")}
        os.environ.update(GITHUB_REPOSITORY="o/r", GITHUB_STEP_SUMMARY=summary)
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = hold_mod.main(argv, run=run)
        finally:
            os.chdir(cwd)
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        with open(summary, encoding="utf-8") as fh:
            return rc, out.getvalue().strip(), calls, fh.read(), err.getvalue()


WC_STAGE = "name: s\non:\n  workflow_call:\n    inputs:\n      a:\n        type: string\njobs: {}\n"


def hold_helper_failures():
    """board_workflow_scope_hold.py, executed: the check and the hold
    sequence every workflow-scope hold site shares (found by the code
    review of #921), and the fix sites' own listing and contract check of
    the real diff (#889)."""
    import board_workflow_scope_hold as hold_mod
    failures = 0
    base = ["--issue", "7", "--add-label", "board:stalled"]
    wf = {".github/workflows/x.yml": "on: push\n", "src/a.py": "a\n"}

    def ck(title, cond, detail=""):
        nonlocal failures
        if cond:
            print("[ok] board_workflow_scope_hold: {0}".format(title))
        else:
            failures += 1
            print("::error::verify-board-route-backstop: board_workflow_scope_hold: {0} -- "
                  "{1}".format(title, detail))

    rc, out, calls, _, _ = _run_hold(
        ["--site", "fix", "--can-push-workflows", "false"] + base,
        {"src/a.py": "a\n", ".github/actions/wing-commander-x/action.yml": "name: x\n"})
    ck("no workflow file -> clear, nothing posted", rc == 0 and out == "clear" and calls == [],
       "rc={0} out={1!r} calls={2!r}".format(rc, out, calls))
    rc, out, calls, _, _ = _run_hold(["--site", "fix", "--can-push-workflows", "true"] + base, wf)
    ck("a workflow file with the App's Workflows permission -> clear",
       rc == 0 and out == "clear" and calls == [], "rc={0} out={1!r}".format(rc, out))
    rc, out, calls, summary, _ = _run_hold(
        ["--site", "fix", "--can-push-workflows", "false", "--branch", "board/fix-7",
         "--base-sha", "abc"] + base, dict(wf, **{".github/workflows/sub/y`z.yml": "on: push\n"}))
    body = calls[1][-1] if len(calls) == 2 else ""
    ck("a workflow file -> label first, then one comment, then the summary line",
       rc == 0 and out == "held" and len(calls) == 2
       and calls[0][:3] == ["gh", "issue", "edit"] and "board:stalled" in calls[0]
       and calls[1][:4] == ["gh", "issue", "comment", "7"]
       and "`.github/workflows/x.yml`" in body and "y`z" not in body
       and "src/a.py" not in body and '"step": "stalled"' in body
       and '"branch": "board/fix-7"' in body
       and "fix (workflow-scope hold)" in summary,
       "rc={0} out={1!r} calls={2!r} summary={3!r}".format(rc, out, calls, summary))
    rc, out, calls, summary, _ = _run_hold(
        ["--site", "review-fixup", "--can-push-workflows", "false", "--pr", "70"] + base, wf)
    ck("review-fixup's comment names its PR",
       rc == 0 and out == "held" and "PR #70" in calls[-1][-1]
       and "review-fixup (workflow-scope hold)" in summary,
       "rc={0} calls={1!r}".format(rc, calls))
    rc, out, calls, summary, _ = _run_hold(
        ["--site", "route", "--can-push-workflows", "false"] + base,
        decision={"measured": {"workflow_paths": ["./.github/workflows/a b.yml"]}})
    ck("an unrenderable path falls back to naming the directory",
       rc == 0 and "a file under `.github/workflows/`" in calls[-1][-1]
       and "a b" not in calls[-1][-1] and "unchecked" not in calls[-1][-1],
       "calls={0!r}".format(calls))
    rc, out, calls, summary, _ = _run_hold(
        ["--site", "route", "--can-push-workflows", "false"] + base,
        decision={"measured": {"workflow_paths": [".github/workflows/x.yml"],
                               "contract_unknown_paths": [".github/actions/wing-commander-m/action.yml"]}})
    body = calls[-1][-1] if calls else ""
    ck("route names a held change's unchecked composite and its inputs:/outputs:",
       rc == 0 and out == "held" and "`.github/actions/wing-commander-m/action.yml`" in body
       and "`inputs:`/`outputs:`" in body, "rc={0} calls={1!r}".format(rc, calls))
    rc, out, calls, summary, _ = _run_hold(
        ["--site", "route", "--can-push-workflows", "false"] + base,
        decision={"measured": {"workflow_paths": [".github/workflows/x.yml", ".github/workflows/y.yml"],
                               "contract_unknown_paths": [".github/workflows/y.yml"]}})
    body = calls[-1][-1] if calls else ""
    ck("route names the paths whose contract effect went unchecked",
       rc == 0 and out == "held" and "for `.github/workflows/y.yml` to main" in body
       and "unchecked" in body and "route (workflow-scope hold)" in summary,
       "rc={0} calls={1!r}".format(rc, calls))
    for refused in (True, False):
        rc, out, calls, summary, _ = _run_hold(
            ["--site", "route", "--can-push-workflows", "false"] + base,
            decision={"spec_refused": refused,
                      "measured": {"workflow_paths": [".github/workflows/x.yml"]}})
        body = calls[-1][-1] if calls else ""
        ck("route's hold comment {0} the refused-spec note when spec_refused is {1}".format(
               "carries" if refused else "omits", refused),
           rc == 0 and out == "held" and ("spec_ungrounded" in body) == refused,
           "rc={0} calls={1!r}".format(rc, calls))
    rc, out, calls, summary, _ = _run_hold(["--site", "fix", "--can-push-workflows", "false"] + base,
                                           wf, fail_on="edit")
    ck("a failed label add posts nothing and fails (#604)",
       rc == 1 and out == "" and len(calls) == 1 and summary == "",
       "rc={0} out={1!r} calls={2!r}".format(rc, out, calls))
    rc, out, calls, summary, _ = _run_hold(["--site", "fix", "--can-push-workflows", "false"] + base,
                                           wf, fail_on="comment")
    ck("a failed comment fails and records no summary line (FR-011)",
       rc == 1 and out == "" and summary == "", "rc={0} out={1!r} summary={2!r}".format(rc, out, summary))

    # #889 (code review of #953): a non-ASCII workflow path, which a plain
    # `git diff --name-only` C-quotes ("\303\251") under core.quotePath.
    rc, out, calls, _, _ = _run_hold(["--site", "fix", "--can-push-workflows", "false"] + base,
                                     {".github/workflows/\u00e9.yml": "on: push\n"})
    ck("a non-ASCII workflow path is held (core.quotePath)",
       rc == 0 and out == "held" and len(calls) == 2, "rc={0} out={1!r}".format(rc, out))
    # #889 (code review of #955): a workflow renamed out of
    # .github/workflows/ still changes a workflow path.
    rc, out, calls, _, _ = _run_hold(
        ["--site", "review-fixup", "--can-push-workflows", "false", "--pr", "70"] + base,
        base_files={".github/workflows/stage.yml": WC_STAGE},
        renames=((".github/workflows/stage.yml", "docs/stage.yml"),))
    body = calls[-1][-1] if calls else ""
    ck("a workflow renamed away is held and its contract removal named",
       rc == 0 and out == "held" and "`.github/workflows/stage.yml`" in body
       and "published contract of `.github/workflows/stage.yml`" in body,
       "rc={0} out={1!r} calls={2!r}".format(rc, out, calls))
    # #889 (code review of #953): route drafted no workflow file, the
    # fixer's real change edits one -- the fix site lists and checks the
    # real diff itself, and says what its contract effect is.
    rc, out, calls, _, _ = _run_hold(
        ["--site", "fix", "--can-push-workflows", "false"] + base,
        {".github/workflows/stage.yml": WC_STAGE.replace("type: string", "type: boolean")},
        base_files={".github/workflows/stage.yml": WC_STAGE})
    body = calls[-1][-1] if calls else ""
    ck("fix's real diff changing a workflow_call input is named as a contract change",
       rc == 0 and out == "held" and "published contract of `.github/workflows/stage.yml`" in body
       and "spec-shaped" in body, "rc={0} calls={1!r}".format(rc, calls))
    rc, out, calls, _, _ = _run_hold(
        ["--site", "fix", "--can-push-workflows", "false"] + base,
        {".github/workflows/stage.yml": WC_STAGE.replace("jobs: {}", "jobs: {} # x")},
        base_files={".github/workflows/stage.yml": WC_STAGE})
    body = calls[-1][-1] if calls else ""
    ck("fix's real diff leaving the contract alone says so",
       rc == 0 and out == "held" and "changes no published contract" in body
       and "spec-shaped" not in body, "rc={0} calls={1!r}".format(rc, calls))
    # #889 (code review of #955): an unreadable or malformed decision is
    # an ::error:: naming the site, never a traceback.
    for title, text in (("missing", ""), ("not JSON", "{"), ("not an object", "[1]"),
                        ("no measured", '{"decision": {"measured": 3}}'),
                        ("paths not a list", '{"decision": {"measured": {"workflow_paths": "x"}}}')):
        try:
            rc, out, calls, _, err = _run_hold(
                ["--site", "route", "--can-push-workflows", "false"] + base, decision_text=text)
        except Exception as exc:  # the defect: a traceback out of main()
            rc, out, calls, err = "raised", "", [], repr(exc)
        ck("route decision {0}: ::error:: naming the site, nothing posted".format(title),
           rc == 1 and out == "" and calls == []
           and "::error::board-loop route (workflow-scope hold): cannot read route's decision" in err,
           "rc={0!r} err={1!r}".format(rc, err))
    # diff_name_list() itself, against real git output.
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        repo, sha = _make_repo(tmp, {".github/workflows/stage.yml": WC_STAGE},
                               {".github/workflows/\u00e9.yml": "on: push\n"},
                               renames=((".github/workflows/stage.yml", "docs/stage.yml"),))
        cwd = os.getcwd()
        os.chdir(repo)
        try:
            listed = sorted(diff_name_list(sha))
            widened = contract_widened(listed, "", read_worktree_contents(listed),
                                       read_base_contents(sha, listed))
        finally:
            os.chdir(cwd)
    ck("diff_name_list(): unquoted, a rename as both paths",
       listed == sorted([".github/workflows/\u00e9.yml", ".github/workflows/stage.yml",
                         "docs/stage.yml"]), "listed={0!r}".format(listed))
    ck("the final-diff check sees a workflow_call workflow moved away",
       widened == [".github/workflows/stage.yml"], "widened={0!r}".format(widened))

    # The check is workflow_push_blocked_paths(), not a copy: a helper
    # that never blocks must fail the held case above.
    original = hold_mod.workflow_push_blocked_paths
    hold_mod.workflow_push_blocked_paths = lambda paths, can_push: []
    try:
        rc, out, _, _, _ = _run_hold(["--site", "fix", "--can-push-workflows", "false"] + base, wf)
    finally:
        hold_mod.workflow_push_blocked_paths = original
    ck("mutation caught (the helper's check never blocks)", out != "held")
    # The listing is diff_name_list(): the old quoted, rename-detecting
    # listing must fail the non-ASCII case.
    original = hold_mod.diff_name_list
    hold_mod.diff_name_list = lambda b: subprocess.run(
        ["git", "diff", "--name-only", b, "HEAD"], capture_output=True, text=True,
        check=True).stdout.splitlines()
    try:
        rc, out, _, _, _ = _run_hold(["--site", "fix", "--can-push-workflows", "false"] + base,
                                     {".github/workflows/\u00e9.yml": "on: push\n"})
    finally:
        hold_mod.diff_name_list = original
    ck("mutation caught (a quoted `git diff --name-only` listing)", out != "held")
    return failures


def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _measure_from(spec):
    def measure(_file_changes, _max_files, _max_lines):
        return spec["over_threshold"], spec["files"], spec["lines"]
    return measure


ONE_DECISION_CORPUS = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "tests", "fixtures", "one-decision", "sc001",
    "corpus.json")


def _drafts(entry):
    """The corpus entry's options as route()'s `options`, plus the stand-ins
    for the size and contract backstops keyed by each option's drafted path."""
    vet = {o["draft_path"]: o["vet"] for o in entry["options"]}
    options = [{"key": o["key"], "summary": o["summary"], "implications": o["implications"],
                "draft_diff": [{"path": o["draft_path"], "diff": "@@ -1 +1 @@\n-a\n+b\n"}]}
               for o in entry["options"]]

    def measure(file_changes, _max_files, _max_lines):
        over = any(vet.get(fc["path"], {}).get("over_threshold") for fc in file_changes or [])
        return over, len(file_changes or []), 2

    def widened(file_changes):
        return [fc["path"] for fc in file_changes if vet.get(fc["path"], {}).get("widened")]

    return options, measure, widened


def one_decision_failures():
    """specs/149 SC-001, FR-001, FR-001a, FR-007: the replay corpus gives
    its recorded verdicts; the backstop overrides the agent; an issue given
    `fix-one-decision` keeps today's routing."""
    failures = 0

    def ck(name, ok, detail=""):
        nonlocal failures
        if ok:
            print("[ok] one-decision: {0}".format(name))
        else:
            failures += 1
            print("::error::verify-board-route-backstop: one-decision: {0} {1}".format(name, detail))

    corpus = _load(ONE_DECISION_CORPUS)
    for entry in corpus["entries"]:
        options, measure, widened = _drafts(entry)
        got = route("fix-one-decision", None, corpus["board_max_files"], corpus["board_max_lines"],
                    measure, backlog_line=True, options=options, option_widened=widened)
        ck("{0} replays to {1}".format(entry["line"], entry["expected"]),
           got["backstop_verdict"] == entry["expected"]
           and got["reason"] == entry.get("reason", "options_vetted"), repr(got))
        # A draft that passed or failed is recorded either way (SC-001).
        ck("{0} records every dropped draft".format(entry["line"]),
           len(got["measured"].get("dropped_options", []))
           == sum(1 for o in entry["options"] if o["vet"]["over_threshold"] or o["vet"]["widened"]),
           repr(got["measured"]))
    options, measure, widened = _drafts(corpus["entries"][0])
    # The proposal itself widening a contract or going over size overrides the agent.
    ck("contract_widening overrides the agent",
       route("fix-one-decision", None, 3, 40, measure, backlog_line=True, options=options,
             widened_paths_override=[".github/workflows/w.yml"])["reason"] == "contract_widening")
    ck("over_threshold overrides the agent",
       route("fix-one-decision", None, 3, 40, lambda *_a: (True, 9, 900), backlog_line=True,
             options=options)["reason"] == "over_threshold")
    # Fewer than two options never asks, however many keys are repeated or malformed.
    ck("one option is not a decision",
       route("fix-one-decision", None, 3, 40, measure, backlog_line=True,
             options=options[:1])["reason"] == "one_decision_options_failed")
    ck("duplicate keys count once",
       route("fix-one-decision", None, 3, 40, measure, backlog_line=True,
             options=[options[0], dict(options[1], key=options[0]["key"])])["reason"]
       == "one_decision_options_failed")
    ck("malformed options are dropped",
       route("fix-one-decision", None, 3, 40, measure, backlog_line=True,
             options=[options[0], {"key": "x"}, "junk"])["reason"] == "one_decision_options_failed")
    # FR-006a: an answered line's pushed diff is judged again as a fix.
    asked = route("fix-one-decision", None, 3, 40, measure, backlog_line=True, options=options)
    after_over = route_final_diff(asked, None, 3, 40, lambda *_a: (True, 9, 900))
    after_ok = route_final_diff(asked, None, 3, 40, lambda *_a: (False, 1, 2))
    ck("a final diff over the threshold is a spec verdict",
       after_over["backstop_verdict"] == "spec"
       and after_over["reason"] in ("over_threshold", "post_push_final_diff_breach"),
       repr(after_over))
    ck("a final diff within bounds stays a fix",
       after_ok["backstop_verdict"] == "fix", repr(after_ok))
    # Round-3 review of #1532: an option whose drafted diff edits a workflow
    # file this loop cannot push is never offered; when that leaves fewer
    # than two, the line is held (workflow_scope), never asked or specced.
    wf = dict(options[1], draft_diff=[{"path": ".github/workflows/x.yml",
                                       "diff": "@@ -1 +1 @@\n-a\n+b\n"}])
    blocked = route("fix-one-decision", None, 3, 40, measure, backlog_line=True,
                    options=[options[0], wf], option_widened=widened, can_push_workflows=False)
    ck("an option this loop cannot push holds the line",
       blocked["backstop_verdict"] == "hold" and blocked["reason"] == "workflow_scope"
       and blocked["measured"].get("workflow_paths") == [".github/workflows/x.yml"],
       repr(blocked))
    pushable = route("fix-one-decision", None, 3, 40, measure, backlog_line=True,
                     options=[options[0], wf], option_widened=widened, can_push_workflows=True)
    ck("an option is offered when this loop may push workflow files",
       pushable["backstop_verdict"] == "fix-one-decision", repr(pushable))
    third = dict(options[0], key="third-opt")
    some = route("fix-one-decision", None, 3, 40, measure, backlog_line=True,
                 options=[options[0], third, wf], option_widened=widened, can_push_workflows=False)
    ck("an unpushable option is dropped from the ones asked",
       some["backstop_verdict"] == "fix-one-decision" and wf["key"] not in some["options"]
       and {"key": wf["key"], "reason": "workflow_scope", "paths": [".github/workflows/x.yml"]}
       in some["measured"]["dropped_options"], repr(some))
    ck("a proposal whose own draft this loop cannot push is held",
       route("fix-one-decision", None, 3, 40, measure, backlog_line=True, options=options,
             workflow_push_blocked=[".github/workflows/w.yml"])["reason"] == "workflow_scope")
    ck("changed_line_count() skips file headers",
       changed_line_count("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n c\n") == 2)
    ck("one_decision_usable() refuses a bound line",
       one_decision_usable("bl-1", "") and not one_decision_usable("bl-1", "custom")
       and not one_decision_usable("", ""))
    # An issue (not a backlog line) given the category keeps today's routing.
    issue = route("fix-one-decision", None, 3, 40, measure, options=options)
    ck("an issue keeps today's routing",
       issue["backstop_verdict"] == "spec" and issue["reason"] == "no_usable_proposal"
       and normalize_category("fix-one-decision") is None
       and normalize_category("Fix-One-Decision", backlog_line=True) == "fix-one-decision",
       repr(issue))
    return failures


def run():
    failures = 0

    if not os.path.isdir(FIXTURES_DIR):
        print("::error::verify-board-route-backstop: fixtures directory "
              "{0} does not exist.".format(FIXTURES_DIR))
        return 1

    cases_found = {
        os.path.basename(path)
        for path in glob.glob(os.path.join(FIXTURES_DIR, "*"))
        if os.path.isdir(path)
    }
    missing_cases = sorted(EXPECTED_CASES - cases_found)
    if missing_cases:
        print("::error::verify-board-route-backstop: missing fixture "
              "case(s): {0}".format(", ".join(missing_cases)))
        return 1

    for case in sorted(EXPECTED_CASES - {"post-push-final-diff-breach"}):
        case_path = os.path.join(FIXTURES_DIR, case, "case.json")
        if not os.path.isfile(case_path):
            failures += 1
            print("::error::verify-board-route-backstop: {0} is missing "
                  "case.json.".format(case_path))
            continue
        spec = _load(case_path)
        got = route(
            spec["agent_proposal"], file_changes=None,
            board_max_files=spec["board_max_files"],
            board_max_lines=spec["board_max_lines"],
            measure_backstop=_measure_from(spec["measure"]),
            diff_paths=spec.get("diff_paths"), diff_text=spec.get("diff_text"),
            file_contents=spec.get("file_contents"),
            proposal_extracted=spec.get("proposal_extracted", True),
            workflow_push_blocked=spec.get("workflow_push_blocked"),
            agent_rate_limited=spec.get("agent_rate_limited", False),
            grounds=spec.get("grounds"))
        expected = spec["expected"]
        ok = (got["backstop_verdict"] == expected["backstop_verdict"]
              and got["reason"] == expected["reason"]
              and got.get("spec_refused", False) == expected.get("spec_refused", False))
        if "spec_grounds" in expected:
            ok = ok and got.get("spec_grounds") == expected["spec_grounds"]
        if "agent_proposal" in expected:
            ok = ok and got["agent_proposal"] == expected["agent_proposal"]
        if "contract_touched_paths" in expected:
            ok = ok and (got["measured"].get("contract_touched_paths") == expected["contract_touched_paths"])
        if "workflow_paths" in expected:
            ok = ok and (got["measured"].get("workflow_paths") == expected["workflow_paths"])
        if not ok:
            failures += 1
            print("::error::verify-board-route-backstop: {0}: expected {1!r}, "
                  "got {2!r}.".format(case, expected, got))
        else:
            print("[ok] {0}: route() == verdict={1!r} reason={2!r}".format(
                case, got["backstop_verdict"], got["reason"]))

    case = "post-push-final-diff-breach"
    case_path = os.path.join(FIXTURES_DIR, case, "case.json")
    if not os.path.isfile(case_path):
        failures += 1
        print("::error::verify-board-route-backstop: {0} is missing "
              "case.json.".format(case_path))
    else:
        spec = _load(case_path)
        initial = route(
            spec["agent_proposal"], file_changes=None,
            board_max_files=spec["board_max_files"],
            board_max_lines=spec["board_max_lines"],
            measure_backstop=_measure_from(spec["initial_measure"]),
            diff_paths=spec.get("diff_paths"), diff_text=spec.get("diff_text"))
        got = route_final_diff(
            initial, final_diff=None,
            board_max_files=spec["board_max_files"],
            board_max_lines=spec["board_max_lines"],
            measure_backstop=_measure_from(spec["final_measure"]),
            diff_paths=spec.get("diff_paths"), diff_text=spec.get("diff_text"))
        expected = spec["expected"]
        ok = (got["backstop_verdict"] == expected["backstop_verdict"]
              and got["reason"] == expected["reason"])
        if not ok:
            failures += 1
            print("::error::verify-board-route-backstop: {0}: expected "
                  "{1!r}, got {2!r} (initial={3!r}).".format(
                      case, expected, got, initial))
        else:
            print("[ok] {0}: route_final_diff() == verdict={1!r} "
                  "reason={2!r}".format(case, got["backstop_verdict"], got["reason"]))

    for grounds, expected in SPEC_GROUNDS_CASES:
        got = spec_grounds(grounds)
        if got != expected:
            failures += 1
            print("::error::verify-board-route-backstop: spec_grounds({0!r}) == {1!r}, "
                  "expected {2!r}.".format(grounds, got, expected))
    for accepted, expected in GROUNDS_LINE_CASES:
        got = grounds_line(accepted)
        if got != expected:
            failures += 1
            print("::error::verify-board-route-backstop: grounds_line({0!r}) == {1!r}, "
                  "expected {2!r}.".format(accepted, got, expected))
    long_grounds = grounds_line({"questions": ["why? " * 400]})
    if len(long_grounds) > 2 * RATIONALE_MAX_CHARS or not long_grounds.endswith("..."):
        failures += 1
        print("::error::verify-board-route-backstop: grounds_line() did not truncate long "
              "grounds (got {0} chars).".format(len(long_grounds)))
    for args, want_rc, want_out in (
            (["spec_ungrounded"], 0, refused_spec_note("spec_ungrounded")),
            (["spec_ungrounded", "https://github.com/o/r/pull/7", "L-3"], 0,
             REFUSED_SPEC_LEAD + "fix PR https://github.com/o/r/pull/7 (backlog line L-3). If it "
             "needs a design decision, close that PR and file a spec-proposal."),
            (["spec_ungrounded", "https://github.com/o/r/pull/7", ""], 0,
             REFUSED_SPEC_LEAD + "fix PR https://github.com/o/r/pull/7. If it needs a design "
             "decision, close that PR and file a spec-proposal."),
            (["under_threshold", "https://github.com/o/r/pull/7"], 0, ""),
            ([""], 0, ""),
            ([], 2, "")):
        proc = subprocess.run(
            [sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                 "board_route_backstop.py"),
             "--refused-spec-note"] + args, capture_output=True, text=True, check=False)
        if proc.returncode != want_rc or proc.stdout.strip() != want_out:
            failures += 1
            print("::error::verify-board-route-backstop: board_route_backstop.py --refused-spec-note "
                  "{0!r} exited {1} with {2!r}, want {3} with {4!r} (#1490).".format(
                      args, proc.returncode, proc.stdout.strip(), want_rc, want_out))
    failures += refused_spec_record_failures()
    for reason, want in (("spec_ungrounded", True), ("under_threshold", False),
                         ("agent_proposed_spec", False), ("", False), (None, False)):
        if bool(refused_spec_note(reason)) != want:
            failures += 1
            print("::error::verify-board-route-backstop: refused_spec_note({0!r}) "
                  "{1} a note (#1490).".format(reason, "gave no" if want else "gave"))
    workflow_text = board_loop_text()
    for label, old, new in (
            ("push-pr reads no route reason",
             "explain-parts }}\n          " + REFUSED_NOTE_REASON_ENV,
             "explain-parts }}\n          ROUTE_REASON: ''"),
            ("push-pr never asks for the note", REFUSED_NOTE_CALL, 'board_route_backstop.py" --refused-spec-note ""'),
            ("the PR body drops the note", REFUSED_NOTE_BODY, "true"),
            ("the marker comment drops the note", REFUSED_NOTE_MARKER, "true"),
            ("the issue's note names no PR", REFUSED_NOTE_ISSUE_CALL,
             'board_route_backstop.py" --refused-spec-note "${ROUTE_REASON:-}")"'),
            ("a failed render is dropped silently", REFUSED_NOTE_WARNING, "::debug::x"),
            ("push-pr reads no breach", REFUSED_NOTE_BREACH_ENV, "FINAL_DIFF_BREACH: ''"),
            ("the note is added on a breach", REFUSED_NOTE_BREACH_GUARD, "if true; then"),
            ("a resumed fix reads no recorded refusal", ROUTE_REASON_RECORD_CALL, "true)\""),
            ("route-reason ignores this run's route", ROUTE_REASON_SAME_RUN, "if false; then"),
            ("push-pr reads route's raw reason",
             "explain-parts }}\n          " + REFUSED_NOTE_REASON_ENV,
             "explain-parts }}\n          ROUTE_REASON: ${{ needs.route.outputs.reason }}"),
            ("the final-diff backstop reads route's raw reason",
             "decision }}\n          " + REFUSED_NOTE_REASON_ENV,
             "decision }}\n          ROUTE_REASON: ${{ needs.route.outputs.reason }}"),
            ("route-reason fetches to another file than it reads", ROUTE_REASON_FETCH,
             '| jq -s \'.\' > "$RUNNER_TEMP/board-fix-comments.json"'),
            ("a stall comment drops the note", STALL_NOTE_PREPEND, "true"),
            ("a stall never asks for the note", STALL_NOTE_CALL,
             'board_route_backstop.py" --refused-spec-note-stalled "")"')):
        # The stall-note lines sit in both stall steps: each copy is
        # mutated on its own.
        want = len(STALL_STEPS) if old in (STALL_NOTE_PREPEND, STALL_NOTE_CALL) else 1
        if workflow_text.count(old) != want:
            failures += 1
            print("::error::verify-board-route-backstop: mutation {0!r} no longer applies -- "
                  "update it.".format(label))
            continue
        at = -1
        for nth in range(want):
            at = workflow_text.index(old, at + 1)
            mutated = workflow_text[:at] + new + workflow_text[at + len(old):]
            if not refused_spec_note_problems(mutated):
                failures += 1
                print("::error::verify-board-route-backstop: mutation {0!r} (copy {1}) was NOT "
                      "caught.".format(label, nth + 1))
            else:
                print("[ok] mutation caught ({0}, copy {1})".format(label, nth + 1))
    for problem in (route_grounds_wiring_problems(board_loop_text())
                    + blocked_work_problems(board_loop_text())
                    + refused_spec_note_problems(board_loop_text())):
        failures += 1
        print("::error::verify-board-route-backstop: {0}".format(problem))

    for proposal, expected in RATIONALE_CASES:
        got = one_line_rationale(proposal)
        if got != expected:
            failures += 1
            print("::error::verify-board-route-backstop: one_line_rationale("
                  "{0!r}) == {1!r}, expected {2!r}.".format(proposal, got, expected))
    long_text = one_line_rationale({"reasoning": "word " * 200})
    if len(long_text) > RATIONALE_MAX_CHARS or not long_text.endswith("..."):
        failures += 1
        print("::error::verify-board-route-backstop: one_line_rationale() "
              "did not truncate a long rationale to {0} chars with '...' "
              "(got {1} chars).".format(RATIONALE_MAX_CHARS, len(long_text)))
    for proposal, _expected in RATIONALE_CASES:
        got = one_line_rationale(proposal)
        if ("\n" in got or "`" in got or "*" in got or "<!--" in got
                or "-->" in got
                or any(unicodedata.category(c) == "Cf" for c in got)):
            failures += 1
            print("::error::verify-board-route-backstop: one_line_rationale("
                  "{0!r}) left a newline, backtick, `*`, Cf character or "
                  "comment delimiter "
                  "in {1!r}.".format(proposal, got))
    if not failures:
        print("[ok] one_line_rationale(): {0} case(s) + truncation".format(
            len(RATIONALE_CASES)))

    # workflow_push_blocked_paths(): any file under .github/workflows/ is
    # held (GitHub refuses the push for all of them), a composite or script
    # never is, and the maintainer's can-push statement empties the list.
    paths = [".github/workflows/watchdog.yml", "./.github/workflows/x.yaml",
             ".github/actions/wing-commander-context/action.yml",
             ".github/scripts/board_eligibility.py", "docs/setup.md",
             "b/.github/workflows/README.md", "github/workflows/not-it.yml"]
    for can_push, want in ((False, [".github/workflows/watchdog.yml", ".github/workflows/x.yaml",
                                    ".github/workflows/README.md"]),
                           (True, [])):
        got = workflow_push_blocked_paths(paths, can_push)
        if got != want:
            failures += 1
            print("::error::verify-board-route-backstop: workflow_push_blocked_paths("
                  "can_push={0}) == {1!r}, expected {2!r}.".format(can_push, got, want))
        else:
            print("[ok] workflow_push_blocked_paths(can_push={0})".format(can_push))

    for raw, want in (("./.github/workflows/a.yml", ".github/workflows/a.yml"),
                      ("a/.github/actions/x/action.yml", ".github/actions/x/action.yml"),
                      (".\\.github\\workflows\\b.yml", ".github/workflows/b.yml"),
                      ("a/docs/x.md", "a/docs/x.md"), (None, "")):
        got = normalize_repo_path(raw)
        if got != want:
            failures += 1
            print("::error::verify-board-route-backstop: normalize_repo_path({0!r}) == "
                  "{1!r}, expected {2!r}.".format(raw, got, want))

    # drafted_contract_widened(): the pre-push contract check on the route
    # agent's drafted diff, applied to main's file content by the hunks'
    # own lines (never their header numbers), then contract blocks compared.
    stage = ("name: x\n"
             "on:\n"
             "  workflow_call:\n"
             "    inputs:\n"
             "      a:\n"
             "        type: string\n"
             "permissions: {}\n"
             "jobs:\n"
             "  j:\n"
             "    runs-on: ubuntu-latest\n"
             "    steps:\n"
             "      - run: echo one\n"
             "      - run: echo two\n")
    wrapper = ("name: w\non:\n  push:\npermissions: {}\njobs:\n  j:\n    uses: ./x.yml\n")
    composite = ("name: c\ninputs:\n  a:\n    description: d\noutputs:\n  o:\n"
                 "    value: v\nruns:\n  using: composite\n  steps:\n    - run: echo hi\n"
                 "      shell: bash\n")
    bare_composite = "name: d\nruns:\n  using: composite\n  steps: []\n"
    main_files = {".github/workflows/stage.yml": stage,
                  ".github/workflows/wrapper.yml": wrapper,
                  ".github/actions/wing-commander-c/action.yml": composite,
                  ".github/actions/wing-commander-d/action.yml": bare_composite}

    def read_main(path):
        return main_files.get(path)

    add_input = ("@@ -5,2 +5,4 @@\n       a:\n         type: string\n"
                 "+      b:\n+        type: string\n")
    for title, changes, want in (
            ("a run: edit far from on: is not a contract change",
             [{"path": ".github/workflows/stage.yml",
               "diff": "@@ -12,1 +12,1 @@\n-      - run: echo one\n+      - run: echo uno\n"}], []),
            ("adding a workflow_call input is",
             [{"path": ".github/workflows/stage.yml", "diff": add_input}],
             [".github/workflows/stage.yml"]),
            ("wrong hunk line numbers do not hide it (located by content)",
             [{"path": "./.github/workflows/stage.yml", "diff": add_input.replace("@@ -5,2 +5,4 @@", "@@ -40,2 +40,4 @@")}],
             [".github/workflows/stage.yml"]),
            ("removing the workflow_call trigger is",
             [{"path": ".github/workflows/stage.yml",
               "diff": "@@ -2,5 +2,2 @@\n on:\n-  workflow_call:\n-    inputs:\n-      a:\n-        type: string\n+  push:\n"}],
             [".github/workflows/stage.yml"]),
            # #936: an unappliable diff is an unknown, left to the
            # final-diff check, unless its own changed lines name the
            # contract.
            ("an unlocatable run: hunk in a file with a contract is not (#936)",
             [{"path": ".github/workflows/stage.yml", "diff": "@@ -12,1 +12,1 @@\n-      - run: echo nope\n+      - run: echo x\n"}],
             []),
            ("no hunk header at all, likewise",
             [{"path": ".github/workflows/stage.yml", "diff": "-x\n+y\n"}],
             []),
            ("an unlocatable hunk that removes workflow_call is",
             [{"path": ".github/workflows/stage.yml",
               "diff": "@@ -2,2 +2,2 @@\n on:\n-  workflow_call: # gone\n+  push:\n"}],
             [".github/workflows/stage.yml"]),
            ("an unlocatable hunk in a composite that adds an outputs: key is",
             [{"path": ".github/actions/wing-commander-d/action.yml",
               "diff": "@@ -9,1 +9,3 @@\n missing: context\n+outputs:\n+  o:\n"}],
             [".github/actions/wing-commander-d/action.yml"]),
            ("an unlocatable runs: hunk in a composite with a contract is not",
             [{"path": ".github/actions/wing-commander-c/action.yml",
               "diff": "@@ -11,1 +11,1 @@\n-    - run: echo nope\n+    - run: echo x\n"}], []),
            ("a wrapper with no workflow_call and an ordinary edit is not",
             [{"path": ".github/workflows/wrapper.yml",
               "diff": "@@ -7,1 +7,1 @@\n-    uses: ./x.yml\n+    uses: ./y.yml\n"}], []),
            ("an unlocatable hunk in a wrapper with no contract is not",
             [{"path": ".github/workflows/wrapper.yml", "diff": "@@ -1 +1 @@\n-nope\n+x\n"}], []),
            ("adding workflow_call to a wrapper is",
             [{"path": ".github/workflows/wrapper.yml",
               "diff": "@@ -2,2 +2,3 @@\n on:\n+  workflow_call:\n   push:\n"}],
             [".github/workflows/wrapper.yml"]),
            ("a new wing-commander-* composite adds published surface",
             [{"path": ".github/actions/wing-commander-new/action.yml",
               "diff": "@@ -0,0 +1,2 @@\n+name: n\n+runs:\n"}],
             [".github/actions/wing-commander-new/action.yml"]),
            ("a new workflow without workflow_call does not",
             [{"path": ".github/workflows/new.yml", "diff": "@@ -0,0 +1,2 @@\n+name: n\n+on: push\n"}], []),
            ("deleting a composite with no inputs/outputs removes published surface",
             [{"path": ".github/actions/wing-commander-d/action.yml",
               "diff": "@@ -1,4 +0,0 @@\n-name: d\n-runs:\n-  using: composite\n-  steps: []\n"}],
             [".github/actions/wing-commander-d/action.yml"]),
            ("a composite gaining an inputs: block is",
             [{"path": ".github/actions/wing-commander-d/action.yml",
               "diff": "@@ -1,2 +1,5 @@\n name: d\n+inputs:\n+  a:\n+    description: x\n runs:\n"}],
             [".github/actions/wing-commander-d/action.yml"]),
            ("a composite's runs: steps are not its contract",
             [{"path": ".github/actions/wing-commander-c/action.yml",
               "diff": "@@ -11,1 +11,1 @@\n-    - run: echo hi\n+    - run: echo hello\n"}], []),
            ("a composite's outputs: are",
             [{"path": ".github/actions/wing-commander-c/action.yml",
               "diff": "@@ -6,2 +6,2 @@\n   o:\n-    value: v\n+    value: w\n"}],
             [".github/actions/wing-commander-c/action.yml"]),
            ("a script is never a contract change",
             [{"path": ".github/scripts/x.py", "diff": "-a\n+b\n"}], []),
            ("a malformed entry is skipped, not a crash",
             ["not-a-dict", {"path": None}], [])):
        got = drafted_contract_widened(changes, read_main)
        if got != want:
            failures += 1
            print("::error::verify-board-route-backstop: drafted_contract_widened: {0}: "
                  "got {1!r}, expected {2!r}.".format(title, got, want))
        else:
            print("[ok] drafted_contract_widened: {0}".format(title))

    # contract_widened()'s base_contents: the post-push check sees a
    # contract removed, which the new side alone cannot show.
    dropped = stage.replace("  workflow_call:\n    inputs:\n      a:\n        type: string\n", "  push:\n")
    for title, base, new_side, want in (
            ("a dropped workflow_call: is a breach", stage, dropped, [".github/workflows/stage.yml"]),
            ("an unchanged contract block is not", stage, stage.replace("echo one", "echo uno"), [])):
        got = contract_widened([".github/workflows/stage.yml"], "",
                               {".github/workflows/stage.yml": new_side},
                               {".github/workflows/stage.yml": base})
        if got != want:
            failures += 1
            print("::error::verify-board-route-backstop: contract_widened(base_contents): {0}: "
                  "got {1!r}, expected {2!r}.".format(title, got, want))
        else:
            print("[ok] contract_widened(base_contents): {0}".format(title))
    got = contract_widened([".github/actions/wing-commander-d/action.yml"], "", {},
                           {".github/actions/wing-commander-d/action.yml": bare_composite})
    if got != [".github/actions/wing-commander-d/action.yml"]:
        failures += 1
        print("::error::verify-board-route-backstop: contract_widened(base_contents): a deleted "
              "composite is not a breach (got {0!r}).".format(got))
    else:
        print("[ok] contract_widened(base_contents): a deleted composite is a breach")

    # #548: the extract step's `extracted` and route() read the category
    # through the same function, so they agree on every spelling.
    for raw, want in (("SPEC", "spec"), (" spec ", "spec"), ("Fix", "fix"),
                      ("fix", "fix"), ("banana", None), (None, None),
                      ("", None), (3, None), (["spec"], None)):
        got = normalize_category(raw)
        if got != want:
            failures += 1
            print("::error::verify-board-route-backstop: normalize_category("
                  "{0!r}) == {1!r}, expected {2!r}.".format(raw, got, want))

    failures += hold_helper_failures()
    failures += one_decision_failures()

    # An unappliable drafted diff on a held workflow file never reaches
    # route_final_diff() (a hold never pushes): route() records it.
    unknown = []
    unappliable = [{"path": ".github/workflows/w.yml", "diff": "@@ -1 +1 @@\n-nope\n+x\n"}]
    got_widened = drafted_contract_widened(unappliable, lambda _p: "on:\n  workflow_call:\n",
                                           unknown=unknown)
    held = route("fix", unappliable, 3, 40, lambda *_a: (False, 1, 2),
                 widened_paths_override=got_widened, workflow_push_blocked=[".github/workflows/w.yml"],
                 contract_unknown_paths=unknown)
    fixed = route("fix", unappliable, 3, 40, lambda *_a: (False, 1, 2),
                  widened_paths_override=got_widened, contract_unknown_paths=unknown)
    if (got_widened == [] and unknown == [".github/workflows/w.yml"]
            and held["measured"].get("contract_unknown_paths") == [".github/workflows/w.yml"]
            and "contract_unknown_paths" not in fixed["measured"]):
        print("[ok] a held path whose drafted diff could not be applied is recorded as contract-unchecked")
    else:
        failures += 1
        print("::error::verify-board-route-backstop: contract_unknown_paths: widened={0!r} "
              "unknown={1!r} held={2!r} fixed={3!r}".format(got_widened, unknown, held, fixed))

    # A composite in a held change is never pushed either: an unappliable
    # drafted diff that adds an input under its existing inputs: (no
    # column-0 signal) is recorded too, not only the held workflow file.
    unknown = []
    mixed = [{"path": ".github/workflows/w.yml", "diff": "@@ -1 +1 @@\n-on: push\n+on: [push]\n"},
             {"path": ".github/actions/wing-commander-m/action.yml",
              "diff": "@@ -3,1 +3,2 @@\n missing: context\n+  new-input:\n"}]
    mains = {".github/workflows/w.yml": "on: push\n",
             ".github/actions/wing-commander-m/action.yml": "inputs:\n  a:\n    description: a\n"}
    got_widened = drafted_contract_widened(mixed, mains.get, unknown=unknown)
    held = route("fix", mixed, 3, 40, lambda *_a: (False, 2, 3),
                 widened_paths_override=got_widened, workflow_push_blocked=[".github/workflows/w.yml"],
                 contract_unknown_paths=unknown)
    if (got_widened == [] and held["reason"] == "workflow_scope"
            and held["measured"].get("contract_unknown_paths")
            == [".github/actions/wing-commander-m/action.yml"]):
        print("[ok] a held change's unappliable composite diff is recorded as contract-unchecked")
    else:
        failures += 1
        print("::error::verify-board-route-backstop: held composite contract_unknown_paths: "
              "widened={0!r} unknown={1!r} held={2!r}".format(got_widened, unknown, held))

    for problem in stalled_sources_problems():
        failures += 1
        print("::error::verify-board-route-backstop: " + problem)
    if os.path.isfile(LABELS_CONTRACT):
        with open(LABELS_CONTRACT, encoding="utf-8") as fh:
            labels_text = fh.read()
        if stalled_sources_problems(labels_text.replace(STALLED_ROW_SOURCES[2], "")):
            print("[ok] mutation caught (review-fixup dropped from the board:stalled sources)")
        else:
            failures += 1
            print("::error::verify-board-route-backstop: mutation 'review-fixup dropped from "
                  "the board:stalled sources' was NOT caught.")

    for path in RETIRED_CLAIM_FILES:
        try:
            with open(path, encoding="utf-8") as fh:
                claim_text = fh.read()
        except OSError as exc:
            failures += 1
            print("::error::verify-board-route-backstop: cannot read {0}: {1}".format(path, exc))
            continue
        for problem in retired_claim_problems(claim_text, os.path.basename(path)):
            failures += 1
            print("::error::verify-board-route-backstop: " + problem)
    # The refusal must be able to fail: the retired phrase, re-added in the
    # three spellings the sites used, is caught; the corrected wording is not.
    retired = ("          # would refuse (the App " + "holds no" + " Workflows permission) -- held\n",
               "Held: the App " + "has no" + " Workflows permission.\n",
               "  # while the App " + "holds no\n  # Workflows" + " permission) is held\n")
    corrected = ("          # not set to make (`WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` off; a\n"
                 "          # push also needs the App's Workflows permission) -- held the\n")
    if (all(retired_claim_problems(sample, "x") for sample in retired)
            and not retired_claim_problems(corrected, "x")):
        print("[ok] mutation caught (the retired 'App holds no Workflows permission' claim)")
    else:
        failures += 1
        print("::error::verify-board-route-backstop: the retired Workflows-permission claim "
              "is not caught, or the corrected wording is flagged.")
    # The constitution's own clause: re-adding the retired wording to the
    # real file is caught, and the corrected clause is still there to mutate.
    try:
        with open(CONSTITUTION, encoding="utf-8") as fh:
            constitution_text = fh.read()
    except OSError as exc:
        constitution_text = ""
        failures += 1
        print("::error::verify-board-route-backstop: cannot read {0}: {1}".format(
            CONSTITUTION, exc))
    if constitution_text:
        if CONSTITUTION_CORRECTED_CLAUSE not in constitution_text:
            failures += 1
            print("::error::verify-board-route-backstop: mutation 'constitution re-adds the "
                  "retired Workflows-permission claim' no longer applies -- update it.")
        elif retired_claim_problems(constitution_text.replace(
                CONSTITUTION_CORRECTED_CLAUSE, CONSTITUTION_RETIRED_CLAUSE), "constitution.md"):
            print("[ok] mutation caught (constitution re-adds the retired "
                  "Workflows-permission claim)")
        else:
            failures += 1
            print("::error::verify-board-route-backstop: mutation 'constitution re-adds the "
                  "retired Workflows-permission claim' was NOT caught.")

    failures += moved_body_paste_failures()
    try:
        workflow_text = board_loop_text()
    except OSError as exc:
        workflow_text = ""
        failures += 1
        print("::error::verify-board-route-backstop: cannot read {0}: "
              "{1}".format(BOARD_LOOP, exc))
    if workflow_text:
        for problem in (extract_step_problems(workflow_text) + hold_wiring_problems(workflow_text)
                        + changed_line_count_problems(workflow_text)):
            failures += 1
            print("::error::verify-board-route-backstop: " + problem)
        for label, old, new in (
                ("hold paths no longer passed", "workflow_push_blocked=blocked", "workflow_push_blocked=None"),
                ("rate-limited defer dropped", 'agent_rate_limited=os.environ.get("ROUTE_AGENT_VERDICT") == "rate-limited"',
                 "agent_rate_limited=False"),
                ("defer reads the wrong verdict", "ROUTE_AGENT_VERDICT: ${{ steps.route-verdict.outputs.verdict }}",
                 "ROUTE_AGENT_VERDICT: ${{ steps.triage-verdict.outputs.verdict }}"),
                ("pre-push contract check dropped", "widened_paths_override=widened",
                 "widened_paths_override=[]"),
                ("drafted contract check never run",
                 "widened = drafted_contract_widened(file_changes, read_text, unknown=contract_unknown)",
                 "widened = []"),
                ("unchecked contract paths not passed to route()",
                 "contract_unknown_paths=contract_unknown,", "contract_unknown_paths=None,"),
                ("route's hold not given its decision",
                 ' --route-decision "$RUNNER_TEMP/board-route-decision.json"', ""),
                ("hold step gated off", "steps.decide.outputs.verdict == 'hold'",
                 "steps.decide.outputs.verdict == 'held'"),
                ("hold step stops stalling", "board_workflow_scope_hold.py --site route ",
                 "board_item_marker.py --step route "),
                ("fix's pre-push check pasted back inline",
                 '          held="$(python3 -I "$RUNNER_TEMP/wc-pristine/scripts/board_workflow_scope_hold.py" --site fix ',
                 '          if [ "$CAN_PUSH_WORKFLOWS" != "true" ] && grep -q \'^\\.github/workflows/\' <<<"$changed_paths"; then exit 0; fi\n'
                 '          held="$(python3 -I "$RUNNER_TEMP/wc-pristine/scripts/board_workflow_scope_hold.py" --site fix '),
                ("review-fixup's call names the wrong site",
                 "board_workflow_scope_hold.py\" --site review-fixup ", "board_workflow_scope_hold.py\" --site fix "),
                ("review-fixup ignores the answer",
                 '            || exit 1\n          if [ "$held" = "held" ]; then\n'
                 '            echo "held=true" >> "$GITHUB_OUTPUT"\n          else\n'
                 '            echo "held=false" >> "$GITHUB_OUTPUT"\n          fi\n',
                 '            || exit 1\n          echo "held=false" >> "$GITHUB_OUTPUT"\n'),
                ("a hold comment pasted back inline",
                 "          # off; a push also needs the App's Workflows permission).\n",
                 "          # off; a push also needs the App's Workflows permission).\n"
                 "          # The follow-up changes a workflow file, which this loop cannot push.\n"),
                ("fix's listing pasted back as `git diff --name-only`",
                 '          held="$(python3 -I "$RUNNER_TEMP/wc-pristine/scripts/board_workflow_scope_hold.py" --site fix ',
                 '          changed_paths="$(git diff --name-only "$BASE_SHA" HEAD)"\n'
                 '          held="$(python3 -I "$RUNNER_TEMP/wc-pristine/scripts/board_workflow_scope_hold.py" --site fix '),
                ("review-fixup's --diff-base dropped",
                 ' --diff-base "$REVIEWED_SHA"', ""),
                ("fix's final diff detects renames again",
                 'git -c core.quotePath=false diff --no-renames "$BASE_SHA" HEAD',
                 'git diff "$BASE_SHA" HEAD'),
                ("the final diffs list their own paths",
                 'diff_paths = diff_name_list(os.environ["BASE_SHA"])', "diff_paths = []"),
                ("fix's switch dropped",
                 "          BASE_SHA: ${{ steps.base.outputs.base-sha }}\n          CAN_PUSH_WORKFLOWS: ${{ vars.WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS == 'true' }}\n",
                 "          BASE_SHA: ${{ steps.base.outputs.base-sha }}\n          CAN_PUSH_WORKFLOWS: 'false'\n")):
            if old not in workflow_text:
                failures += 1
                print("::error::verify-board-route-backstop: mutation {0!r} "
                      "no longer applies -- update it.".format(label))
            elif not hold_wiring_problems(workflow_text.replace(old, new)):
                failures += 1
                print("::error::verify-board-route-backstop: mutation {0!r} "
                      "was NOT caught.".format(label))
            else:
                print("[ok] mutation caught ({0})".format(label))
        # The check must be able to fail: the pre-#548 line, and the
        # import dropped, are both caught.
        good = ("extracted = normalize_category(\n"
                "                          parsed.get(\"category\"),\n")
        usable = ("backlog_line=one_decision_usable(os.environ.get(\"BOARD_LINE_ID\"),\n"
                  "                                                           os.environ.get(\"BOUND_OPTION\"))) is not None")
        for label, old, new in (
                ("exact-match extracted line",
                 good, 'extracted = parsed.get("category") in ("fix", "spec") and (\n'),
                ("import dropped", NORMALIZE_IMPORT, "import board_route_backstop as _brb"),
                # Round-3 review of #1532: the pre-fix extract line.
                ("extract ignores a bound answer", usable,
                 'backlog_line=bool(os.environ.get("BOARD_LINE_ID"))) is not None'),
                ("decide computes its own backlog_line",
                 'backlog_line=one_decision_usable(os.environ.get("BOARD_LINE_ID"), bound_option),',
                 'backlog_line=bool(os.environ.get("BOARD_LINE_ID")) and not bound_option,'),
                ("route() not told whether workflow files can be pushed",
                 "              can_push_workflows=can_push_workflows)", "              )")):
            if old not in workflow_text:
                failures += 1
                print("::error::verify-board-route-backstop: mutation {0!r} "
                      "no longer applies -- update it.".format(label))
            elif not extract_step_problems(workflow_text.replace(old, new)):
                failures += 1
                print("::error::verify-board-route-backstop: mutation {0!r} "
                      "was NOT caught.".format(label))
            else:
                print("[ok] mutation caught ({0})".format(label))
        # Round-3 review of #1532: a pasted changed-line count is caught.
        old = "          lines = changed_line_count(diff_text)\n"
        pasted = ("          lines = sum(1 for line in diff_text.splitlines()\n"
                  "                      if line.startswith((\"+\", \"-\")) and not line.startswith((\"+++\", \"---\")))\n")
        if old not in workflow_text:
            failures += 1
            print("::error::verify-board-route-backstop: mutation 'changed-line count pasted back' "
                  "no longer applies -- update it.")
        elif not changed_line_count_problems(workflow_text.replace(old, pasted, 1)):
            failures += 1
            print("::error::verify-board-route-backstop: mutation 'changed-line count pasted back' "
                  "was NOT caught.")
        else:
            print("[ok] mutation caught (changed-line count pasted back)")
        # bl-d9e2306f: the grounds wiring check must be able to fail.
        for label, old, new in (
                ("grounds not passed to route()", "              " + GROUNDS_ARG + ",\n", ""),
                ("grounds line dropped from the decision record",
                 '"grounds": grounds_line(decision.get("spec_grounds"))', '"grounds": ""'),
                ("prompt lists no stages", STAGES_PROMPT_REF, "intake, clarify"),
                ("prompt asks for no grounds", '"spec-grounds"', '"grounds"'),
                ("stages step pasted inline", STAGES_IMPORT, "PIPELINE_STAGES = ('plan',)"),
                ("grounds argument moved into a comment",
                 "              " + GROUNDS_ARG + ",\n",
                 "              # " + GROUNDS_ARG + ",\n"),
                ("prompt no longer asks a spec for a draft",
                 '"spec" as well as a "fix" (a refused spec is',
                 '"fix" only (a refused spec is'),
                ("prompt says the gate never widens",
                 "final say: it narrows a",
                 "final say and can only narrow your proposal, never widen it. It narrows a")):
            if old not in workflow_text:
                failures += 1
                print("::error::verify-board-route-backstop: mutation {0!r} "
                      "no longer applies -- update it.".format(label))
            elif not route_grounds_wiring_problems(workflow_text.replace(old, new)):
                failures += 1
                print("::error::verify-board-route-backstop: mutation {0!r} "
                      "was NOT caught.".format(label))
            else:
                print("[ok] mutation caught ({0})".format(label))

        # #1489: the blocked-work agreement check must be able to fail; the
        # first mutation is the pre-#1489 fixer prompt.
        for label, old, new in (
                ("fixer prompt back to 'Route already decided'",
                 "Route proposed this issue\n            as a fix; that includes work blocked on something not yet on\n            main.",
                 "Route already decided this\n            issue is fix-shaped and small."),
                ("fixer prompt loses its way out",
                 "When nothing can be built without that\n            work, commit nothing",
                 "When nothing can be built without that\n            work, build it anyway"),
                ("fixer never told to undo work committed before the blocker",
                 " If you\n            already committed changes before you found that, undo them\n"
                 "            with Edit or Write and commit the undo: the loop holds the\n"
                 "            item only when the branch's files match its base again.", ""),
                ("fixer never told to empty a file it added",
                 " You\n            cannot delete a file, so empty a file you added (write it with\n"
                 "            no content); the loop counts an empty added file as no change.", ""),
                ("no-change hold back to a plain tree comparison",
                 NO_CHANGE_DIFF, 'git diff --quiet "$BASE_SHA" HEAD --'),
                ("fixer told it may rebuild the blocker",
                 "Never rebuild or duplicate work", "Rebuild or duplicate work"),
                ("route prompt drops the fixer's rule",
                 "The fixer never rebuilds work\n            that is not yet on main;",
                 "The fixer rebuilds work\n            that is not yet on main;"),
                ("no-change hold never compares", NO_CHANGE_DIFF, "false"),
                ("no-change hold never stalls",
                 '--from-step "fix (no change)"\n          echo "held=true"',
                 '--from-step "fix (no change)"\n          echo "held=false"'),
                ("fixer schema's issue part drops the blocker",
                 FIXER_ISSUE_PART, '"issue": "what the issue is, in one sentence"'),
                ("fix-agent exports no agent verdict",
                 "      agent-verdict: ${{ steps.fix-verdict.outputs.verdict }}\n", ""),
                ("no-change hold stalls an unhealthy fixer",
                 UNHEALTHY_CHECK, 'if false; then'),
                ("an unhealthy fixer is labelled a failed check",
                 "                " + NO_CHANGE_UNHEALTHY_LABEL + " ||\n", ""),
                ("an unhealthy fixer sets no output",
                 "            " + NO_CHANGE_UNHEALTHY_OUTPUT + "\n", ""),
                ("a failed no-change check is labelled a gate-suite pass",
                 "                " + NO_CHANGE_FAILED_LABEL + " ||\n", ""),
                ("no-change hold pushes an unchanged branch",
                 'if [ "$rc" -eq 1 ]; then', 'if [ "$rc" -eq 0 ]; then'),
                ("no-change hold pushes on an unreadable diff",
                 'elif [ "$rc" -ne 0 ]; then', 'elif false; then'),
                ("a no-change hold is labelled a gate-suite pass",
                 "                " + NO_CHANGE_RUN_LABEL + " ||\n", ""),
                ("push no longer waits on the no-change hold",
                 "        if: " + NO_CHANGE_GATE + "\n",
                 "        if: steps.gate-suite.outputs.outcome == 'pass'\n")):
            if workflow_text.count(old) != 1:
                failures += 1
                print("::error::verify-board-route-backstop: mutation {0!r} "
                      "no longer applies -- update it.".format(label))
            elif not blocked_work_problems(workflow_text.replace(old, new)):
                failures += 1
                print("::error::verify-board-route-backstop: mutation {0!r} "
                      "was NOT caught.".format(label))
            else:
                print("[ok] mutation caught ({0})".format(label))

    print("verify-board-route-backstop: {0} failure(s).".format(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())
