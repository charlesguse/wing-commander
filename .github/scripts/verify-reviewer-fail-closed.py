#!/usr/bin/env python3
"""Gate 95 -- board-loop.yml's reviewer fail-closed wiring actually works.

WHY THIS EXISTS
----------------
#499 code review, round 4 (BLOCKER): "Extract and validate the review
findings" only set `parse_failed = True` inside branches reached through
`if os.path.isfile(path):` -- a reviewer step that died before ever
writing claude-execution-output.json (crashed, was OOM-killed, hit a
runner failure) left `parse_failed` at its initial `False`, and
`in-scope-count` at `0`, which "Decide the round outcome" read as
`converged` -- a PR advanced to readiness having never actually been
reviewed. That fix (this same PR, same round) is only as good as
something that keeps checking it stayed fixed: a static/structural check
here would have stayed green through the fix being silently reverted
(`if [ "$PARSE_FAILED" != "false" ]` replaced with `if false`, or the new
`else: parse_failed = True` branch deleted) as long as the *shape* of the
code looked right. This gate instead EXECUTES the three real steps
("Extract and validate the review findings", "Decide the round outcome",
"Compose the review body" -- read out of board-loop.yml at run time, so
there is no second copy to drift) end to end, chained through the same
$RUNNER_TEMP and step-output relationships the real job uses, against
four scenarios a reviewer round can actually land in.

WHAT IT CHECKS
--------------
Four end-to-end scenarios, each run through all three steps in sequence
(extract's outputs feed round's env, both feed compose-review's env, and
extract's board-review-findings.json file is left in the same
$RUNNER_TEMP compose-review reads it from -- the exact wiring the real
job uses):

  1. missing transcript file: claude-execution-output.json never written
     at all. Must be parse-failed=true, outcome=stalled (not converged),
     and the posted body says "Inconclusive", never "No findings.".
  2. non-healthy agent verdict (a valid transcript, but
     steps.review-verdict.outputs.verdict != 'healthy'): same three
     assertions.
  3. every extracted finding malformed (dropped > 0, kept == 0 -- not the
     same as the agent genuinely returning `[]`): same three assertions.
  4. CONTROL -- a genuinely empty, well-formed findings array with a
     healthy verdict: parse-failed=false, outcome=converged, body says
     "No findings.". Proves the fail-closed wiring above does not also
     swallow the legitimate "reviewer found nothing" case.

Then THREE mutations, each reverting one of the three steps' shipped text
to the shape that let scenario 1 fail open, and asserting scenario 1's
own assertions now FAIL against the mutated step -- proving this gate
would actually catch each fix being silently reverted, not just that its
current shape happens to look right.

#580: six steps post reviewer- or fixer-agent text -- the review body,
the out-of-scope issue body, the budget-spent comment, both gate-
failure comments and the no-change hold's comment (#1489). Each is run against hostile text (a mention, #N, HTML,
a forged board item marker and `**Run:**` line, a lone 300-backtick line)
and nothing of it may render outside a well-formed fence; a mutation per
site that posts the text raw must be caught. The review body is also
capped: 30 and 60 oversized findings stay under 60000 UTF-16 units and
name how many were not shown.

#583: an out-of-scope finding's title is agent text written to
$GITHUB_OUTPUT. A title split by CR, LF, CRLF, U+2028 or NEL must not set
any other output (asserted on the raw $GITHUB_OUTPUT file), nor may a
lone surrogate crash the write; the real extract step flattens a title's
line breaks and tabs to spaces instead of dropping the finding; a finding
that is still dropped (a lone surrogate in `what`) stops the round
converging (stall-reason=malformed-findings) and is named in the review
body; each filing step reads its body from the fixed path the prepare
step writes, never from an output; and a finding that quotes
another finding's dedupe marker does not stop it being filed, run through
wing-commander-durable-failure-issue's real step against a stub gh. One
mutation per fix must be caught.

#889: a finding whose only fault is a title over the schema's maxLength
is kept with its title clipped, and noted, by all three consumers' real
extract steps (spec-pr-review.yml's too) and in the board loop's review
body; beside another violation it still fails the spec-pr-review round
and is still dropped by the other two.

T071 (specs/062-lifecycle-review-gate, FR-037/SC-008): this gate is also
the established home for lifecycle-review-gate.yml's own two unexercised
failure branches -- its "Extract and validate the review findings" step
(the same fail-closed shape as board-loop.yml's own step above, ported by
T021) and `disposition`'s "Partition, dedup, and render this round's
findings" step's round-budget short-circuit (which must write
`outcome: budget-exhausted` and return BEFORE reading the findings
artifact at all). Extended here rather than a second gate script
(CLAUDE.md's shared-logic rule; no new gate number registered, per T071).

Usage: python3 .github/scripts/verify-reviewer-fail-closed.py
Requires: bash. See wc_shell_harness.py for running this on Windows.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lifecycle_merge_preconditions import MERGER_CONDITIONS as LIFECYCLE_MERGE_CONDITIONS  # noqa: E402
from wc_shell_harness import (  # noqa: E402
    ensure_jq, find_step, resolve_bash, run_step, use_utf8_stdout)

WORKFLOW = os.path.join(".github", "workflows", "board-loop.yml")
EXTRACT_STEP = "Extract and validate the review findings"
ROUND_STEP = "Decide the round outcome"
COMPOSE_STEP = "Compose the review body"
BASH = None

# T071: lifecycle-review-gate.yml's own extract step and disposition's
# budget short-circuit.
LIFECYCLE_WORKFLOW = os.path.join(".github", "workflows", "lifecycle-review-gate.yml")
LIFECYCLE_EXTRACT_STEP = "Extract and validate the review findings"
LIFECYCLE_PARTITION_STEP = "Partition, dedup, and render this round's findings"

# wc_convergence.py/wc_review_finding_fingerprint.py: "Compose the review
# body" appends the round record spec 116's convergence signals read back.
SHARED_SCRIPTS = ("wc_fence_extract.py", "verify-board-review-finding-schema.py",
                  "wc_schema_pattern.py", "board_spec_request_body.py",
                  "wc_convergence.py", "wc_review_finding_fingerprint.py",
                  "wc_finding_triage.py", "wc_message_parts.py",
                  "board_backlog_lines.py")
SHARED_SCHEMAS = ("board-review-finding.schema.json",)
PRISTINE_DIR = "wc-pristine"
# board_eligibility.py: board_item_marker.py imports STALLED_LABEL from it
# for --step stalled (#604); wc_review_finding_fingerprint.py: the reviewer
# path's finding fingerprint (specs/062-lifecycle-review-gate). The real
# snapshot copies all of .github/scripts.
PRISTINE_SCRIPTS = SHARED_SCRIPTS + ("board_item_marker.py", "board_eligibility.py",
                                     "wc_step_output.py", "wc_review_finding_fingerprint.py",
                                     "board_no_change.py")


def _fenced_transcript(findings_json_text):
    """A minimal claude-execution-output.json transcript whose terminal
    result carries the given raw findings JSON text inside the fenced
    block the extract step looks for."""
    text = (
        "Here is my review.\n\n"
        "```wing-commander-review-findings\n"
        + findings_json_text + "\n"
        "```\n"
    )
    # Encode as a Python literal safely via json, then hand-assemble the
    # minimal transcript JSON (avoids importing json just for this one
    # call site's escaping).
    import json
    return json.dumps([{"type": "result", "result": text}])


VALID_FINDING = (
    '[{"title": "t", "what": "w", '
    '"evidence": {"file_paths": ["x.py"]}, "in_scope": true, '
    '"fingerprint_basis": {"file_path": "x.py", "gate_or_artifact": "g"}}]'
)


def prepare_workdir(tmproot):
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    scripts_dir = os.path.join(workdir, ".github", "scripts")
    os.makedirs(scripts_dir, exist_ok=True)
    for name in SHARED_SCRIPTS:
        shutil.copyfile(os.path.join(".github", "scripts", name),
                        os.path.join(scripts_dir, name))
    schemas_dir = os.path.join(workdir, ".github", "schemas")
    os.makedirs(schemas_dir, exist_ok=True)
    for name in SHARED_SCHEMAS:
        shutil.copyfile(os.path.join(".github", "schemas", name),
                        os.path.join(schemas_dir, name))
    stage_pristine(runner_temp)
    return workdir, runner_temp


def stage_pristine(runner_temp):
    """#583: the review job's steps import helpers from the snapshot its
    "Snapshot helper scripts" step takes into $RUNNER_TEMP/wc-pristine
    (Gate 98), not from the working tree."""
    base = os.path.join(runner_temp, PRISTINE_DIR)
    os.makedirs(os.path.join(base, "scripts"), exist_ok=True)
    os.makedirs(os.path.join(base, "schemas"), exist_ok=True)
    for name in PRISTINE_SCRIPTS:
        shutil.copyfile(os.path.join(".github", "scripts", name),
                        os.path.join(base, "scripts", name))
    for name in SHARED_SCHEMAS:
        shutil.copyfile(os.path.join(".github", "schemas", name),
                        os.path.join(base, "schemas", name))


def run_pipeline(extract_script, round_script, compose_script, tmproot,
                 transcript=None, review_verdict="healthy"):
    """Run the three steps end to end, chained the way the real job
    chains them. Returns (extract_outputs, round_outputs, body_text)."""
    workdir, runner_temp = prepare_workdir(tmproot)
    try:
        if transcript is not None:
            with open(os.path.join(runner_temp, "claude-execution-output.json"),
                      "w", encoding="utf-8") as fh:
                fh.write(transcript)

        rc1, out1, outputs1, _ = run_step(
            BASH, extract_script, workdir,
            {"REVIEW_VERDICT": review_verdict}, runner_temp)
        if rc1 != 0:
            return outputs1, {}, None, f"extract step exited {rc1}: {out1}"

        rc2, out2, outputs2, _ = run_step(
            BASH, round_script, workdir,
            {"PARSE_FAILED": outputs1.get("parse-failed", ""),
             "IN_SCOPE_COUNT": outputs1.get("in-scope-count", "0"),
             "DROPPED_COUNT": outputs1.get("dropped-count", ""),
             "ROUND": "1", "ROUND_BUDGET": "5"},
            runner_temp)
        if rc2 != 0:
            return outputs1, outputs2, None, f"round step exited {rc2}: {out2}"

        rc3, out3, _outputs3, _ = run_step(
            BASH, compose_script, workdir,
            {"PARSE_FAILED": outputs1.get("parse-failed", ""),
             "DROPPED_COUNT": outputs1.get("dropped-count", ""),
             "TITLE_CLIP_NOTE": outputs1.get("title-clip-note", ""),
             "ISSUE_NUMBER": "1"},
            runner_temp)
        body = None
        body_path = os.path.join(runner_temp, "board-review-body.md")
        if os.path.isfile(body_path):
            with open(body_path, encoding="utf-8") as fh:
                body = fh.read()
        if rc3 != 0:
            return outputs1, outputs2, body, f"compose step exited {rc3}: {out3}"

        return outputs1, outputs2, body, None
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


SCENARIOS = [
    ("missing transcript file",
     dict(transcript=None, review_verdict="healthy"),
     dict(parse_failed="true", outcome="stalled", body_has=("Inconclusive",),
          body_lacks=("No findings.",))),
    ("non-healthy agent verdict",
     dict(transcript=_fenced_transcript("[]"), review_verdict="rate_limited"),
     dict(parse_failed="true", outcome="stalled", body_has=("Inconclusive",),
          body_lacks=("No findings.",))),
    ("every extracted finding malformed",
     dict(transcript=_fenced_transcript('[{"not": "a valid finding"}]'),
          review_verdict="healthy"),
     dict(parse_failed="true", outcome="stalled", body_has=("Inconclusive",),
          body_lacks=("No findings.",))),
    ("control: genuinely zero findings, healthy verdict",
     dict(transcript=_fenced_transcript("[]"), review_verdict="healthy"),
     dict(parse_failed="false", outcome="converged", body_has=("Board loop review of `#1`",),
          body_lacks=("Inconclusive", "No findings."))),
]


def check_scenarios(extract_script, round_script, compose_script, tmproot, label_prefix=""):
    failures = []
    for name, kwargs, want in SCENARIOS:
        outputs1, outputs2, body, err = run_pipeline(
            extract_script, round_script, compose_script, tmproot, **kwargs)
        prefix = f"{label_prefix}{name}"
        if err:
            failures.append(f"{prefix}: {err}")
            continue
        if outputs1.get("parse-failed") != want["parse_failed"]:
            failures.append(
                f"{prefix}: extract's parse-failed={outputs1.get('parse-failed')!r}, "
                f"expected {want['parse_failed']!r}")
        if outputs2.get("outcome") != want["outcome"]:
            failures.append(
                f"{prefix}: round outcome={outputs2.get('outcome')!r}, "
                f"expected {want['outcome']!r}")
        for want_text in want["body_has"]:
            if not body or want_text not in body:
                failures.append(
                    f"{prefix}: review body does not contain {want_text!r}: {body!r}")
        for unwanted_text in want["body_lacks"]:
            if body and unwanted_text in body:
                failures.append(
                    f"{prefix}: review body unexpectedly contains {unwanted_text!r}: {body!r}")
    return failures


# The round step alone, isolated from the full pipeline: an EMPTY
# PARSE_FAILED (the extract step's output step never ran at all, or the
# output was dropped by the runner) must stall too, per the round-4
# review's explicit `!= "false"` requirement. This is deliberately
# separate from SCENARIOS above -- every one of those produces a literal
# "true"/"false" parse-failed value from a real extract run, none of them
# exercises the empty-string case the `!= "false"` (vs `= "true"`) test
# was specifically written to close.
ROUND_ALONE_SCENARIOS = [
    ("empty PARSE_FAILED (extract's output step never ran)",
     dict(PARSE_FAILED="", IN_SCOPE_COUNT="0", DROPPED_COUNT="0", ROUND="1", ROUND_BUDGET="5"),
     "stalled"),
    ("PARSE_FAILED=true overrides a nonzero in-scope-count too",
     dict(PARSE_FAILED="true", IN_SCOPE_COUNT="5", DROPPED_COUNT="0", ROUND="1", ROUND_BUDGET="5"),
     "stalled"),
    ("control: PARSE_FAILED=false, zero in-scope -> converged",
     dict(PARSE_FAILED="false", IN_SCOPE_COUNT="0", DROPPED_COUNT="0", ROUND="1", ROUND_BUDGET="5"),
     "converged"),
    # #583: a dropped finding may have been in scope.
    ("a dropped finding with zero in-scope does not converge",
     dict(PARSE_FAILED="false", IN_SCOPE_COUNT="0", DROPPED_COUNT="1", ROUND="1", ROUND_BUDGET="5"),
     "stalled"),
    ("an empty DROPPED_COUNT with zero in-scope does not converge",
     dict(PARSE_FAILED="false", IN_SCOPE_COUNT="0", DROPPED_COUNT="", ROUND="1", ROUND_BUDGET="5"),
     "stalled"),
    ("control: a dropped finding beside valid in-scope ones continues",
     dict(PARSE_FAILED="false", IN_SCOPE_COUNT="2", DROPPED_COUNT="1", ROUND="1", ROUND_BUDGET="5"),
     "continue"),
]


def check_round_alone(round_script, tmproot):
    failures = []
    for name, env, want_outcome in ROUND_ALONE_SCENARIOS:
        workdir = tempfile.mkdtemp(dir=tmproot)
        runner_temp = tempfile.mkdtemp(dir=tmproot)
        try:
            rc, out, outputs, _ = run_step(BASH, round_script, workdir, env, runner_temp)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
            shutil.rmtree(runner_temp, ignore_errors=True)
        if rc != 0:
            failures.append(f"round-alone {name}: step exited {rc}: {out}")
            continue
        if outputs.get("outcome") != want_outcome:
            failures.append(
                f"round-alone {name}: outcome={outputs.get('outcome')!r}, "
                f"expected {want_outcome!r}")
    return failures


# --- Mutations: each reverts one of the three steps to the shape that let
# scenario 1 (missing transcript file) fail open, and is asserted to make
# scenario 1's own assertions fail. -----------------------------------

EXTRACT_MISSING_ELSE_RE = re.compile(
    r"else:\n"
    r"(?:[ \t]*#[^\n]*\n)*"
    r'[ \t]*print\("::warning::board-loop reviewer: '
    r'claude-execution-output\.json does not exist[^\n]*"\)\n'
    r"[ \t]*parse_failed = True\n")


def mut_extract_missing_file(script):
    new_script, n = EXTRACT_MISSING_ELSE_RE.subn("else:\n    pass\n", script, count=1)
    if n != 1:
        sys.exit(f"::error::verify-reviewer-fail-closed: expected exactly one "
                 f"match for the extract step's missing-file branch in "
                 f"{WORKFLOW}, found {n} -- the step text may have changed "
                 f"shape; update this harness alongside it.")
    return new_script


ROUND_GOOD_TEST = 'if [ "$PARSE_FAILED" != "false" ]; then'
ROUND_BROKEN_TEST = 'if [ "$PARSE_FAILED" = "true" ]; then'


def mut_round_ordering(script):
    if script.count(ROUND_GOOD_TEST) != 1:
        sys.exit(f"::error::verify-reviewer-fail-closed: expected exactly one "
                 f"occurrence of {ROUND_GOOD_TEST!r} in {WORKFLOW}, found "
                 f"{script.count(ROUND_GOOD_TEST)} -- the step text may have "
                 f"changed shape; update this harness alongside it.")
    return script.replace(ROUND_GOOD_TEST, ROUND_BROKEN_TEST, 1)


COMPOSE_GOOD_RE = re.compile(
    r'parse_failed = os\.environ\.get\("PARSE_FAILED", ""\) != "false"\n')


def mut_compose_ignores_parse_failed(script):
    new_script, n = COMPOSE_GOOD_RE.subn("parse_failed = False\n", script, count=1)
    if n != 1:
        sys.exit(f"::error::verify-reviewer-fail-closed: expected exactly one "
                 f"match for the compose step's parse_failed read in "
                 f"{WORKFLOW}, found {n} -- the step text may have changed "
                 f"shape; update this harness alongside it.")
    return new_script


MUTATIONS = [
    ("extract's missing-file branch stops setting parse_failed (the #499 "
     "round-4 blocker itself, put back)",
     "extract", mut_extract_missing_file),
    ("round outcome reverts to testing = \"true\" instead of != \"false\" "
     "(an empty/missing output falls through to in-scope-count again)",
     "round", mut_round_ordering),
    ("compose-review stops reading parse_failed at all (posts \"No "
     "findings.\" even on a parse failure)",
     "compose", mut_compose_ignores_parse_failed),
]

MISSING_FILE_SCENARIO = SCENARIOS[0]


def check_mutations(extract_script, round_script, compose_script, tmproot):
    failures = []
    for label, target, mutate in MUTATIONS:
        scripts = {"extract": extract_script, "round": round_script,
                   "compose": compose_script}
        scripts[target] = mutate(scripts[target])

        if target == "round":
            # The round-ordering mutation (`= "true"` instead of
            # `!= "false"`) is invisible to scenario 1's full pipeline --
            # extract always emits a literal "true"/"false", never an
            # empty string, so both forms agree on every SCENARIOS case.
            # It is only visible against an EMPTY PARSE_FAILED, which is
            # exactly what ROUND_ALONE_SCENARIOS' first case exercises.
            workdir = tempfile.mkdtemp(dir=tmproot)
            runner_temp = tempfile.mkdtemp(dir=tmproot)
            try:
                rc, out, outputs, _ = run_step(
                    BASH, scripts["round"], workdir,
                    dict(PARSE_FAILED="", IN_SCOPE_COUNT="0", DROPPED_COUNT="0",
                         ROUND="1", ROUND_BUDGET="5"),
                    runner_temp)
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
                shutil.rmtree(runner_temp, ignore_errors=True)
            if rc != 0:
                failures.append(
                    f"mutation {label!r}: the mutated round step errored "
                    f"instead of demonstrating the regression: {out}")
                continue
            if outputs.get("outcome") == "stalled":
                failures.append(
                    f"mutation {label!r} did NOT change the empty-"
                    f"PARSE_FAILED outcome -- this gate would not catch "
                    f"this regression (outcome={outputs.get('outcome')!r}).")
            else:
                print(f"note: mutation {label!r} confirmed caught "
                      f"(empty-PARSE_FAILED outcome={outputs.get('outcome')!r}, "
                      f"expected != 'stalled').")
            continue

        name, kwargs, want = MISSING_FILE_SCENARIO
        outputs1, outputs2, body, err = run_pipeline(
            scripts["extract"], scripts["round"], scripts["compose"],
            tmproot, **kwargs)
        if err:
            failures.append(
                f"mutation {label!r}: the mutated pipeline errored instead "
                f"of demonstrating the regression: {err}")
            continue
        # The mutation must make AT LEAST ONE of the real assertions fail
        # -- proving this gate's scenario 1 would have caught it.
        broke_something = (
            outputs1.get("parse-failed") != want["parse_failed"]
            or outputs2.get("outcome") != want["outcome"]
            or not body or "Inconclusive" not in body
            or (body and "No findings." in body))
        if not broke_something:
            failures.append(
                f"mutation {label!r} did NOT change scenario 1's outcome -- "
                f"this gate would not catch this regression "
                f"(parse-failed={outputs1.get('parse-failed')!r}, "
                f"outcome={outputs2.get('outcome')!r}, body={body!r}).")
        else:
            print(f"note: mutation {label!r} confirmed caught "
                  f"(parse-failed={outputs1.get('parse-failed')!r}, "
                  f"outcome={outputs2.get('outcome')!r}).")
    return failures


# --- #580: agent text in the review's bot comments stays fenced ----------
#
# Six steps post reviewer- or fixer-agent text. Each is run here, out of
# board-loop.yml, against hostile text, and nothing from that text may
# render outside a fence: not an @mention, a #N backlink, HTML, a board
# item marker, a `**Run:**` line, or a lone 300-backtick line (longer than
# cmark-gfm's 255 fence cap). A mutation per site posts the text raw again
# and must be caught.

OOS_STEP = "Prepare out-of-scope findings for filing"
OOS_BODY = os.path.join("board-review-oos", "board-review-oos-{0}.md")
BUDGET_STEP = "Post the converged/stalled outcome and marker"
FIXER_GATE_STEP = "Comment the failing gate on the issue (fixer, gate suite red)"
FIXUP_GATE_STEP = "Comment the failing gate on the issue (review-fixup, gate suite red)"
# #1489: the no-change hold posts the fixer's own explanation "issue" part.
NO_CHANGE_STEP = "Hold a fix the fixer made no change for (fix)"
FENCE_SCRIPTS = ("board_spec_request_body.py", "board_item_marker.py", "board_eligibility.py")
CMARK_MAX_FENCE = 255

HOSTILE_TOKENS = ("@hostileuser", "#4242", "<img src=x>",
                  "<!-- wing-commander-board-item:", "**Run:** https://")
HOSTILE_LINE = ("@hostileuser #4242 <img src=x> "
                "<!-- wing-commander-board-item: {\"step\": \"proven\"} --> "
                "**Run:** https://github.com/x/y/actions/runs/5")
HOSTILE_BLOCK = ("W @hostileuser see #4242 <img src=x>\n" + "`" * 300 + "\n"
                 "<!-- wing-commander-board-item: {\"step\": \"proven\"} -->\n"
                 "**Run:** https://github.com/x/y/actions/runs/5\n\n@hostileuser")


def _hostile_findings():
    return [
        {"title": "T " + HOSTILE_LINE, "what": HOSTILE_BLOCK, "in_scope": True,
         "evidence": {"file_paths": ["a.py @hostileuser"], "detail": HOSTILE_BLOCK},
         "fingerprint_basis": {"file_path": "a.py", "gate_or_artifact": "g"}},
        {"title": "T2 " + HOSTILE_LINE, "what": HOSTILE_BLOCK, "in_scope": False,
         "evidence": {"file_paths": ["b.py"], "detail": HOSTILE_BLOCK},
         "fingerprint_basis": {"file_path": "b.py", "gate_or_artifact": "g"}},
    ]


def split_fences(body):
    """(outside text, [inner texts], problems) for `body`: a fence opens on
    a line of 3+ backticks alone and closes on the same line; a line inside
    that could close it first (a backtick run at least as long, up to 255,
    alone after up to three spaces) or no close at all is a problem."""
    outside, inners, problems = [], [], []
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        if not re.fullmatch(r"`{3,}", lines[i]):
            outside.append(lines[i])
            i += 1
            continue
        fence = lines[i]
        effective = min(len(fence), CMARK_MAX_FENCE)
        for end in range(i + 1, len(lines)):
            m = re.fullmatch(r" {0,3}(`{3,})\s*", lines[end])
            if m and len(m.group(1)) >= effective:
                if lines[end] != fence:
                    problems.append("a line inside a {0}-backtick fence closes "
                                    "it early: {1!r}".format(len(fence), lines[end][:40]))
                inners.append("\n".join(lines[i + 1:end]))
                i = end + 1
                break
        else:
            problems.append("a {0}-backtick fence is never closed".format(len(fence)))
            inners.append("\n".join(lines[i + 1:]))
            i = len(lines)
    return "\n".join(outside), inners, problems


def fence_problems(body, label):
    """Problems when any hostile token renders outside a fence in `body`,
    or never reaches it at all."""
    if body is None:
        return ["{0}: no body was produced".format(label)]
    # The loop's own write_marker() output (this harness's run 42) ends a
    # marker comment; it is the one Run line and marker allowed outside.
    body = OWN_MARKER_TAIL_RE.sub("", body, count=1)
    outside, inners, problems = split_fences(body)
    problems = ["{0}: {1}".format(label, p) for p in problems]
    inner = "\n".join(inners).replace("​", "")
    for token in HOSTILE_TOKENS:
        if token in outside:
            problems.append("{0}: {1!r} renders outside a fence".format(label, token))
        if token not in inner:
            problems.append("{0}: {1!r} is missing from the fenced text".format(label, token))
    if "`" * 300 in outside.replace("​", ""):
        problems.append("{0}: the 300-backtick line renders outside a fence".format(label))
    return problems


OWN_MARKER_TAIL_RE = re.compile(
    r"\n\n\*\*Run:\*\* https://github\.com/example/example/actions/runs/42\n\n"
    r"<!-- wing-commander-board-item: \{[^\n]*\} -->\Z")


STUB_GH_BODY = r"""#!/usr/bin/env bash
while [ $# -gt 0 ]; do
  if [ "$1" = "--body" ]; then printf '%s' "$2" > "$STUB_BODY"; shift; fi
  shift
done
exit 0
"""
# The no-change hold asks board_no_change.py, which reads
# `git diff-tree`, whether the branch changed; this stub answers "no
# change" (an empty raw diff) and hands every other git call on.
STUB_GIT_BODY = r"""#!/usr/bin/env bash
[ "${1:-}" = "diff-tree" ] && exit 0
exec "$REAL_GIT" "$@"
"""


def _prepare_fence_workdir(tmproot):
    workdir, runner_temp = prepare_workdir(tmproot)
    scripts_dir = os.path.join(workdir, ".github", "scripts")
    for name in FENCE_SCRIPTS:
        shutil.copyfile(os.path.join(".github", "scripts", name),
                        os.path.join(scripts_dir, name))
    bindir = os.path.join(workdir, "stub-bin")
    os.makedirs(bindir)
    with open(os.path.join(bindir, "gh"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(STUB_GH_BODY)
    os.chmod(os.path.join(bindir, "gh"), 0o755)
    with open(os.path.join(bindir, "git"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(STUB_GIT_BODY)
    os.chmod(os.path.join(bindir, "git"), 0o755)
    return workdir, runner_temp, bindir


def _run_fence_step(script, tmproot, env, findings=None, read=None):
    """Runs one step with `findings` staged as board-review-findings.json;
    returns (body, error). `read` names a RUNNER_TEMP file to return as
    the body; otherwise the stub gh's last --body is returned."""
    import json
    workdir, runner_temp, bindir = _prepare_fence_workdir(tmproot)
    try:
        if findings is not None:
            with open(os.path.join(runner_temp, "board-review-findings.json"),
                      "w", encoding="utf-8") as fh:
                json.dump(findings, fh)
        stub_body = os.path.join(workdir, "posted-body")
        full_env = dict(env, STUB_BODY=stub_body, REAL_GIT=shutil.which("git") or "git",
                        PATH=bindir + os.pathsep + os.environ["PATH"],
                        GITHUB_REPOSITORY="example/example",
                        GITHUB_SERVER_URL="https://github.com", GITHUB_RUN_ID="42")
        rc, out, _outputs, _ = run_step(BASH, script, workdir, full_env, runner_temp)
        if rc != 0:
            return None, "step exited {0}: {1}".format(rc, out)
        path = os.path.join(runner_temp, read) if read else stub_body
        if not os.path.isfile(path):
            return None, "{0} was never written".format(read or "a --body")
        with open(path, encoding="utf-8") as fh:
            return fh.read(), None
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


BUDGET_ENV = {"ISSUE_NUMBER": "1", "PR_NUMBER": "2", "BRANCH": "fix/1-a", "ROUND": "5",
              "ROUND_BUDGET": "5", "OUTCOME": "stalled", "STALL_REASON": "budget-spent"}
GATE_ENV = {"ISSUE_NUMBER": "1", "FIX_BRANCH": "fix/1-a", "BASE_SHA": "abc",
            "FIRST_FAILURE": "FAIL     1.0s  " + HOSTILE_LINE + " " + "`" * 300}

NO_CHANGE_ENV = {"ISSUE_NUMBER": "1", "BRANCH": "fix/1-a", "BASE_SHA": "abc",
                 "AGENT_VERDICT": "healthy",
                 "EXPLAIN_JSON": json.dumps({"issue": HOSTILE_BLOCK})}

RAW_FENCE_LAMBDA = "fenced_section = lambda heading, text, budget: heading + \"\\n\\n\" + text"
FENCE_IMPORT = "from board_spec_request_body import fenced_section\n"


def _unfence_python(script):
    """The step with fenced_section() rebound to a raw passthrough right
    after its import -- the fence removed."""
    if script.count(FENCE_IMPORT) != 1:
        sys.exit("::error::verify-reviewer-fail-closed: expected one "
                 "fenced_section import in a heredoc step; update this harness.")
    indent = re.search(r"^([ \t]*)" + re.escape(FENCE_IMPORT), script, re.M).group(1)
    return script.replace(FENCE_IMPORT, FENCE_IMPORT + indent + RAW_FENCE_LAMBDA + "\n", 1)


def _swap_arg(script, fenced, raw):
    """The step with its printf passing `raw` in place of `fenced`."""
    needle = '"{0}"'.format(fenced)
    if script.count(needle) != 1:
        sys.exit("::error::verify-reviewer-fail-closed: expected one {0} in a "
                 "comment step's printf; update this harness.".format(needle))
    return script.replace(needle, raw, 1)


RAW_TITLES = ('"$(jq -r \'[.[] | select(.in_scope == true) | .title] | join(", ")\' '
              '"$RUNNER_TEMP/board-review-findings.json")"')


def fence_sites(scripts):
    """(label, script, env, findings, read, mutate) for every site."""
    findings = _hostile_findings()
    return [
        ("review body", scripts["compose"], {"PARSE_FAILED": "false"}, findings,
         "board-review-body.md", _unfence_python),
        ("out-of-scope issue body", scripts["oos"], {"ISSUE_NUMBER": "1", "PR_NUMBER": "2"},
         findings, OOS_BODY.format(0), _unfence_python),
        ("budget-spent comment", scripts["budget"], BUDGET_ENV, findings, None,
         lambda s: _swap_arg(s, "$remaining", RAW_TITLES)),
        ("fixer gate-failure comment", scripts["fixer_gate"], GATE_ENV, None, None,
         lambda s: _swap_arg(s, "$failure", '"$FIRST_FAILURE"')),
        ("review-fixup gate-failure comment", scripts["fixup_gate"], GATE_ENV, None, None,
         lambda s: _swap_arg(s, "$failure", '"$FIRST_FAILURE"')),
        ("no-change hold comment", scripts["no_change"], NO_CHANGE_ENV, None, None,
         lambda s: _swap_arg(s, "$reason", '"$waits"')),
    ]


def check_fences(scripts, tmproot):
    """Every site keeps the hostile text fenced; every mutation is caught.
    The budget-spent comment must still read back its own marker."""
    import importlib
    marker_mod = importlib.import_module("board_item_marker")
    failures = []
    for label, script, env, findings, read, mutate in fence_sites(scripts):
        body, err = _run_fence_step(script, tmproot, env, findings, read)
        if err:
            failures.append("{0}: {1}".format(label, err))
            continue
        problems = fence_problems(body, label)
        failures.extend(problems)
        if not problems:
            print("[ok] #580 {0}: the hostile text stays inside its fence".format(label))
        if label == "budget-spent comment":
            got = marker_mod.read_marker(
                [{"created_at": "1", "body": body, "user": {"login": "b[bot]", "type": "Bot"}}],
                "b[bot]")
            if not got or got.get("step") != "stalled":
                failures.append("{0}: the loop's own marker was not read back "
                                "(got {1!r})".format(label, got))
        mbody, merr = _run_fence_step(mutate(script), tmproot, env, findings, read)
        if merr:
            failures.append("{0} mutation: the mutated step errored: {1}".format(label, merr))
        elif fence_problems(mbody, label):
            print("note: mutation caught (#580 {0} posted raw).".format(label))
        else:
            failures.append("mutation '#580 {0} posted raw' was NOT caught".format(label))
    return failures


def _oversized(n):
    return [{"title": "T{0}".format(i), "what": "w" * 5000, "in_scope": True,
             "evidence": {"file_paths": ["x.py"], "detail": "d" * 5000},
             "fingerprint_basis": {"file_path": "x.py", "gate_or_artifact": "g"}}
            for i in range(n)]


REVIEW_BODY_LIMIT = 60000


def check_review_body_cap(compose_script, tmproot):
    """#580 review: GitHub rejects a review body over 65536 characters, and
    a rejected POST repeats the review every run. 30 and 60 oversized
    findings must each stay under REVIEW_BODY_LIMIT, name how many were
    not shown, and keep every fence well formed."""
    sys.path.insert(0, os.path.join(".github", "scripts"))
    from board_spec_request_body import utf16_len
    failures = []
    for n, hidden in ((30, 5), (60, 35), (3, 0)):
        body, err = _run_fence_step(compose_script, tmproot, {"PARSE_FAILED": "false"},
                                    _oversized(n), "board-review-body.md")
        label = "review body with {0} oversized findings".format(n)
        if err:
            failures.append("{0}: {1}".format(label, err))
            continue
        _outside, _inners, problems = split_fences(body)
        failures.extend("{0}: {1}".format(label, p) for p in problems)
        if utf16_len(body) >= REVIEW_BODY_LIMIT:
            failures.append("{0}: {1} UTF-16 units, not under {2}".format(
                label, utf16_len(body), REVIEW_BODY_LIMIT))
        line = "{0} more finding(s) not shown".format(hidden)
        if hidden and line not in body:
            failures.append("{0}: no {1!r} line".format(label, line))
        if not hidden and "not shown" in body:
            failures.append("{0}: says findings were not shown".format(label))
        if not any(p for p in failures if p.startswith(label)):
            print("[ok] #580 {0}: {1} UTF-16 units, {2} not shown".format(
                label, utf16_len(body), hidden))
    return failures


def check_review_body_cap_mutation(compose_script, tmproot):
    """The pre-cap compose (every finding shown, max(2000, 60000 // n)
    each) must fail check_review_body_cap()."""
    old_cap, old_budget = "MAX_SHOWN = 25\n", _budget_anchor(compose_script)
    if compose_script.count(old_cap) != 1 or old_budget is None:
        return ["review body cap mutation: the compose step no longer has "
                "one {0!r} and one of {1!r}; update this harness".format(old_cap, BUDGET_ANCHORS)]
    mutated = compose_script.replace(old_cap, "MAX_SHOWN = 10 ** 9\n", 1).replace(
        old_budget, "budget = max(2000, 60000 // max(1, len(shown)))\n", 1)
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        caught = check_review_body_cap(mutated, tmproot)
    if caught:
        print("note: mutation caught (#580 review body uncapped: {0} problem(s)).".format(len(caught)))
        return []
    return ["mutation '#580 review body uncapped' was NOT caught"]



# --- spec 116: the round record and recurring section share the cap ------
#
# Both compose steps append, after the findings, a round record (up to
# MAX_RECORDED_FINDINGS entries, each a fingerprint plus the reviewer's
# path) and, on the board loop, a recurring-findings section. Their length
# comes out of the findings' 57000, so a full round still posts.

TAIL_BUDGET = 'budget = (57000 - utf16_len("\\n".join(tail))) // max(1, len(shown))\n'
# The board loop's compose step reserves the head and the tail through
# wc_message_parts.review_findings_budget() (spec 130); lifecycle-review-gate
# still spells the sum inline. Each compose step must carry exactly one.
BOARD_BUDGET = 'budget = review_findings_budget("\\n".join(lines), "\\n".join(tail), len(shown))\n'
BUDGET_ANCHORS = (TAIL_BUDGET, BOARD_BUDGET)


def _budget_anchor(script):
    """The one budget line a compose step carries, or None."""
    counts = [script.count(a) for a in BUDGET_ANCHORS]
    if sorted(counts) != [0, 1]:
        return None
    return BUDGET_ANCHORS[counts.index(1)]
UNRESERVED_BUDGET = "budget = 57000 // max(1, len(shown))\n"


def _tail_round_findings(n):
    return [{"title": "T{0:02d} ".format(i) + "t" * 115, "what": "w" * 5000, "in_scope": True,
             "line": 100 + i,
             "evidence": {"file_paths": ["x.py"], "detail": "d" * 5000},
             # The longest record round_record_marker writes: every path
             # character escaped (`<` is \u003c in the marker).
             "fingerprint_basis": {"file_path": "{0:02d}".format(i) + "<" * 300,
                                   "gate_or_artifact": "g"}}
            for i in range(n)]


def _run_compose_with_tail(script, tmproot, stem, env):
    """Runs a compose step with a full round (round record, and every
    finding recurring); returns (body, error)."""
    sys.path.insert(0, os.path.join(".github", "scripts"))
    from wc_convergence import MAX_RECORDED_FINDINGS, round_findings
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    try:
        shutil.copytree(os.path.join(".github", "scripts"),
                        os.path.join(runner_temp, PRISTINE_DIR, "scripts"))
        findings = _tail_round_findings(MAX_RECORDED_FINDINGS)
        with open(os.path.join(runner_temp, stem + "-findings.json"), "w", encoding="utf-8") as fh:
            json.dump(findings, fh)
        with open(os.path.join(runner_temp, "board-convergence.json"), "w", encoding="utf-8") as fh:
            json.dump({"recurrences": [e["fingerprint"] for e in round_findings(findings, "1")]}, fh)
        full_env = dict(os.environ, RUNNER_TEMP=runner_temp, PARSE_FAILED="false",
                        DROPPED_COUNT="0", HEAD_SHA="a" * 40, **env)
        proc = subprocess.run([BASH, "-c", script], env=full_env, capture_output=True,
                              text=True, cwd=runner_temp)
        if proc.returncode != 0:
            return None, "step exited {0}: {1}".format(proc.returncode, proc.stderr)
        with open(os.path.join(runner_temp, stem + "-body.md"), encoding="utf-8") as fh:
            return fh.read(), None
    finally:
        shutil.rmtree(runner_temp, ignore_errors=True)


def check_review_body_cap_with_tail(compose_scripts, tmproot):
    """compose_scripts: [(label, script, stem, env)]. Each body, with a
    full round record (and every finding recurring), stays under
    REVIEW_BODY_LIMIT and still ends in its round record."""
    sys.path.insert(0, os.path.join(".github", "scripts"))
    from board_spec_request_body import utf16_len
    failures = []
    for label, script, stem, env in compose_scripts:
        body, err = _run_compose_with_tail(script, tmproot, stem, env)
        if err:
            failures.append("{0}: {1}".format(label, err))
            continue
        if utf16_len(body) >= REVIEW_BODY_LIMIT:
            failures.append("{0}: {1} UTF-16 units with the round record, not under {2}".format(
                label, utf16_len(body), REVIEW_BODY_LIMIT))
        elif "wing-commander-convergence-round" not in body.rstrip().splitlines()[-1]:
            failures.append("{0}: the round record is not the body's last line".format(label))
        else:
            print("[ok] spec 116 {0} with a full round record: {1} UTF-16 units".format(
                label, utf16_len(body)))
    return failures


def check_review_body_cap_with_tail_mutation(compose_scripts, tmproot):
    """Budgeting the findings without the tail (the pass-4 head) must fail
    check_review_body_cap_with_tail() on every compose step."""
    failures = []
    for label, script, stem, env in compose_scripts:
        if _budget_anchor(script) is None:
            failures.append("{0}: no one of {1!r}; update this harness".format(label, BUDGET_ANCHORS))
    if failures:
        return failures
    mutated = [(label, script.replace(_budget_anchor(script), UNRESERVED_BUDGET, 1), stem, env)
               for label, script, stem, env in compose_scripts]
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        caught = check_review_body_cap_with_tail(mutated, tmproot)
    missed = [label for label, _script, _stem, _env in compose_scripts
              if not any(c.startswith(label + ":") for c in caught)]
    if not missed:
        print("note: mutation caught (spec 116 round record outside the review body cap).")
        return []
    return ["mutation 'spec 116 round record outside the review body cap' was NOT caught on {0}".format(
        ", ".join(missed))]


# --- #583: agent text cannot set step outputs or suppress a filing --------
#
# A reviewer-authored out-of-scope title is written to $GITHUB_OUTPUT. A CR
# or LF in it would start new `oos-N-*` lines, setting outputs the step
# never wrote. The schema rejects a title that is not a single line (the
# finding is dropped as malformed), the prepare step removes control
# characters from every value it writes, and the filing steps read each
# body from a fixed path in the prepare step's own directory, never from
# an output. Separately, a finding that quotes another finding's dedupe
# marker must not stop that other finding from being filed.

DURABLE_ISSUE_ACTION = os.path.join(".github", "actions",
                                    "wing-commander-durable-failure-issue", "action.yml")
DURABLE_ISSUE_STEP = "Look up, then report or close"
OOS_BODY_INPUT = "${{{{ runner.temp }}}}/board-review-oos/board-review-oos-{0}.md"
INJECTED_LINES = ("oos-2-title=injected", "oos-2-marker=injected",
                  "oos-2-body-file=/tmp/outside.md")
LINE_BREAKS = ("\n", "\r", "\r\n", " ", "\x85")
OOS_ENV = {"ISSUE_NUMBER": "1", "PR_NUMBER": "2"}


def _oos_finding(title, what="w", path="a.py", detail=None):
    evidence = {"file_paths": [path]}
    if detail is not None:
        evidence["detail"] = detail
    return {"title": title, "what": what, "in_scope": False, "evidence": evidence,
            "fingerprint_basis": {"file_path": path, "gate_or_artifact": "g"}}


def _hostile_title(sep):
    return "T" + sep + sep.join(INJECTED_LINES)


def _run_oos(script, tmproot, findings):
    """Runs the prepare step over `findings`; returns (raw $GITHUB_OUTPUT
    text, {slot: body text}, error)."""
    import json
    workdir, runner_temp = prepare_workdir(tmproot)
    try:
        with open(os.path.join(runner_temp, "board-review-findings.json"),
                  "w", encoding="utf-8") as fh:
            json.dump(findings, fh)
        rc, out, _outputs, _ = run_step(BASH, script, workdir, OOS_ENV, runner_temp)
        with open(os.path.join(workdir, "gh_output"), encoding="utf-8", newline="") as fh:
            raw = fh.read()
        bodies = {}
        for i in range(3):
            path = os.path.join(runner_temp, OOS_BODY.format(i))
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as fh:
                    bodies[i] = fh.read()
        return raw, bodies, (None if rc == 0 else "step exited {0}: {1}".format(rc, out))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


def raw_output_problems(raw, slots):
    """Problems with a prepare step's raw $GITHUB_OUTPUT: every line must be
    oos-N-title= or oos-N-marker= for N < slots, once each, and nothing but
    the LF terminators may be a control character or line separator."""
    import unicodedata
    problems = []
    stray = sorted({repr(ch) for ch in raw if ch != "\n" and (
        unicodedata.category(ch) == "Cc" or ch in "  ")})
    if stray:
        problems.append("raw output carries line-breaking characters {0}".format(", ".join(stray)))
    lines = raw.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    want = {"oos-{0}-{1}".format(i, k) for i in range(slots) for k in ("title", "marker")}
    keys = []
    for line in lines:
        m = re.match(r"(oos-\d+-(?:title|marker))=", line)
        if not m or m.group(1) not in want:
            problems.append("unexpected output line {0!r}".format(line[:80]))
        else:
            keys.append(m.group(1))
    if sorted(keys) != sorted(want):
        problems.append("output keys {0}, expected {1}".format(sorted(keys), sorted(want)))
    return problems


def check_oos_output_sanitised(oos_script, tmproot):
    """The prepare step alone, fed hostile titles directly (as if the
    validator had let them through): the raw output holds only the
    step's own two lines."""
    failures = []
    for sep in LINE_BREAKS + ("\ud800",):
        raw, _bodies, err = _run_oos(oos_script, tmproot, [_oos_finding(_hostile_title(sep))])
        label = "prepare-oos with a title split by {0!r}".format(sep)
        if err:
            failures.append("{0}: {1}".format(label, err))
            continue
        failures += ["{0}: {1}".format(label, p) for p in raw_output_problems(raw, 1)]
    return failures


def _extract_then_prepare(extract_script, oos_script, tmproot, raw_findings):
    """Runs the real extract step over a transcript carrying
    `raw_findings`, then the prepare step over what extract kept. Returns
    (extract outputs, raw prepare output, error)."""
    import json
    workdir, runner_temp = prepare_workdir(tmproot)
    try:
        with open(os.path.join(runner_temp, "claude-execution-output.json"),
                  "w", encoding="utf-8") as fh:
            fh.write(_fenced_transcript(json.dumps(raw_findings)))
        rc, out, outputs, _ = run_step(BASH, extract_script, workdir,
                                       {"REVIEW_VERDICT": "healthy"}, runner_temp)
        if rc != 0:
            return outputs, "", "extract exited {0}: {1}".format(rc, out)
        open(os.path.join(workdir, "gh_output"), "w").close()
        rc, out, _o, _ = run_step(BASH, oos_script, workdir, OOS_ENV, runner_temp)
        with open(os.path.join(workdir, "gh_output"), encoding="utf-8", newline="") as fh:
            raw = fh.read()
        return outputs, raw, (None if rc == 0 else "prepare exited {0}: {1}".format(rc, out))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


def check_oos_title_validated(extract_script, oos_script, round_script,
                              compose_script, tmproot):
    """End to end through the real extract step:
    - a title with line breaks and a tab is flattened to one line and the
      finding is kept (never dropped for it), and prepare-oos writes only
      its own two lines;
    - a finding the schema still rejects (a lone surrogate in `what`)
      beside a valid out-of-scope one is dropped and counted, the round
      stalls instead of converging, and the review body says so."""
    import json
    failures = []
    in_scope = json.loads(VALID_FINDING)[0]
    hostile = _oos_finding(_hostile_title("\n") + "\tend\n")
    outputs, raw, err = _extract_then_prepare(
        extract_script, oos_script, tmproot, [in_scope, hostile])
    label = "multi-line title beside a valid finding"
    if err:
        return ["{0}: {1}".format(label, err)]
    if outputs.get("dropped-count") != "0" or outputs.get("out-of-scope-count") != "1":
        failures.append("{0}: dropped-count={1!r}, out-of-scope-count={2!r}, expected '0' and "
                        "'1' (the title is flattened, not rejected)".format(
                            label, outputs.get("dropped-count"), outputs.get("out-of-scope-count")))
    failures += ["{0}: {1}".format(label, p) for p in raw_output_problems(raw, 1)]
    want_title = "oos-0-title=T " + " ".join(INJECTED_LINES) + " end\n"
    if want_title not in raw:
        failures.append("{0}: title not flattened to one line: {1!r}".format(label, raw[:160]))

    label = "an unencodable finding beside a valid out-of-scope one"
    dropped = dict(_oos_finding("bad", path="z.py"), what="lone \ud800 surrogate")
    outputs1, outputs2, body, err = _pipeline_with(
        extract_script, round_script, compose_script, tmproot,
        [_oos_finding("fine", path="f.py"), dropped])
    if err:
        return failures + ["{0}: {1}".format(label, err)]
    if outputs1.get("dropped-count") != "1" or outputs1.get("parse-failed") != "false":
        failures.append("{0}: dropped-count={1!r}, parse-failed={2!r}, expected '1' and "
                        "'false'".format(label, outputs1.get("dropped-count"),
                                         outputs1.get("parse-failed")))
    if outputs2.get("outcome") != "stalled" or outputs2.get("stall-reason") != "malformed-findings":
        failures.append("{0}: outcome={1!r}, stall-reason={2!r}, expected stalled / "
                        "malformed-findings".format(label, outputs2.get("outcome"),
                                                    outputs2.get("stall-reason")))
    if not body or "1 further finding(s) failed validation" not in body:
        failures.append("{0}: the review body does not name the dropped finding".format(label))
    return failures


def _pipeline_with(extract_script, round_script, compose_script, tmproot, findings):
    import json
    return run_pipeline(extract_script, round_script, compose_script, tmproot,
                        transcript=_fenced_transcript(json.dumps(findings)))


def filing_step_problems(workflow_text):
    """Each "File out-of-scope finding N" step reads its body from the fixed
    path the prepare step writes, never from a step output."""
    import yaml
    doc = yaml.safe_load(workflow_text) or {}
    steps = ((doc.get("jobs") or {}).get("review") or {}).get("steps") or []
    problems = []
    for i in range(3):
        name = "File out-of-scope finding {0}".format(i)
        found = [s for s in steps if (s or {}).get("name") == name]
        if len(found) != 1:
            problems.append("{0}: expected one such step, found {1}".format(name, len(found)))
            continue
        body_file = str((found[0].get("with") or {}).get("body-file", ""))
        if body_file != OOS_BODY_INPUT.format(i):
            problems.append("{0}: body-file is {1!r}, expected the fixed path {2!r}".format(
                name, body_file, OOS_BODY_INPUT.format(i)))
    return problems


def check_oos_body_files(oos_script, tmproot):
    """The prepare step writes each body at the fixed path the filing step
    reads."""
    findings = [_oos_finding("T{0}".format(i), path="p{0}.py".format(i)) for i in range(4)]
    raw, bodies, err = _run_oos(oos_script, tmproot, findings)
    if err:
        return ["prepare-oos with four findings: {0}".format(err)]
    failures = ["prepare-oos with four findings: {0}".format(p) for p in raw_output_problems(raw, 3)]
    if sorted(bodies) != [0, 1, 2]:
        failures.append("prepare-oos wrote bodies for slots {0}, expected [0, 1, 2] under "
                        "board-review-oos/".format(sorted(bodies)))
    return failures


STUB_GH_ISSUES = r"""#!/usr/bin/env bash
case "$1 $2" in
  "issue list") cat "$STUB_ISSUES" ;;
  "issue create")
    bf=""
    while [ $# -gt 0 ]; do [ "$1" = "--body-file" ] && bf="$2"; shift; done
    jq --rawfile b "$bf" '. + [{"number": (length + 100), "state": "OPEN", "body": $b}]' \
      "$STUB_ISSUES" > "$STUB_ISSUES.tmp" && mv "$STUB_ISSUES.tmp" "$STUB_ISSUES"
    echo created >> "$STUB_LOG"
    echo "https://github.com/example/example/issues/$(jq length "$STUB_ISSUES")" ;;
  "issue comment") echo commented >> "$STUB_LOG" ;;
esac
exit 0
"""


def _file_in_order(file_script, tmproot, filings):
    """Runs the durable-failure-issue composite's real step once per
    (title, body text, marker), in order, against a stub gh whose issue
    list grows with each create. Returns (log lines, error)."""
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    try:
        bindir = os.path.join(workdir, "stub-bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB_GH_ISSUES)
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        issues = os.path.join(workdir, "issues.json")
        log = os.path.join(workdir, "log")
        with open(issues, "w") as fh:
            fh.write("[]")
        open(log, "w").close()
        for n, (title, body, marker) in enumerate(filings):
            body_file = os.path.join(runner_temp, "body-{0}.md".format(n))
            with open(body_file, "w", encoding="utf-8") as fh:
                fh.write(body)
            env = {"PATH": bindir + os.pathsep + os.environ["PATH"], "STUB_ISSUES": issues,
                   "STUB_LOG": log, "GH_TOKEN": "x", "GITHUB_REPOSITORY": "example/example",
                   "OPERATION": "report", "LABEL": "found-by:board-review",
                   "LABEL_COLOR": "5319E7", "LABEL_DESCRIPTION": "d", "TITLE": title,
                   "BODY_FILE": body_file, "COMMENT_BODY_FILE": "", "MARKER": marker,
                   "STATE_SCOPE": "all", "CLOSE_COMMENT": "", "FAIL_ON_API_ERROR": "false",
                   # review-gate-round-1 items 3/6: the marker-match jq
                   # filter is resolved via $GITHUB_ACTION_PATH/../_shared/
                   # match-issue-by-marker.sh -- without this, the lookup
                   # silently finds nothing and every filing reads as a
                   # fresh create (no dedup).
                   "GITHUB_ACTION_PATH": os.path.abspath(os.path.dirname(DURABLE_ISSUE_ACTION))}
            rc, out, _o, _ = run_step(BASH, file_script, workdir, env, runner_temp)
            if rc != 0:
                return [], "filing {0} exited {1}: {2}".format(n, rc, out)
        with open(log) as fh:
            return fh.read().split(), None
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


def _outputs_of(raw):
    return dict(line.split("=", 1) for line in raw.split("\n") if "=" in line)


def check_fingerprint_spoof(oos_script, file_script, tmproot):
    """Finding A quotes finding B's dedupe marker in `what` and `detail`.
    Filed in order (A, then B) through the real composite step, both must
    be created; filing B twice must still dedupe (control)."""
    victim = _oos_finding("victim finding", path="v.py")
    raw, _b, err = _run_oos(oos_script, tmproot, [victim])
    if err:
        return ["fingerprint spoof: {0}".format(err)]
    victim_marker = _outputs_of(raw).get("oos-0-marker", "")
    if not victim_marker:
        return ["fingerprint spoof: no oos-0-marker for the victim finding"]
    spoofer = _oos_finding("spoofing finding", what="see " + victim_marker,
                           path="s.py", detail=victim_marker)
    raw, bodies, err = _run_oos(oos_script, tmproot, [spoofer, victim])
    if err:
        return ["fingerprint spoof: {0}".format(err)]
    outs = _outputs_of(raw)
    if outs.get("oos-1-marker") != victim_marker or sorted(bodies) != [0, 1]:
        return ["fingerprint spoof: unexpected prepare output {0!r}".format(outs)]
    filings = [(outs["oos-{0}-title".format(i)], bodies[i], outs["oos-{0}-marker".format(i)])
               for i in (0, 1)]
    log, err = _file_in_order(file_script, tmproot, filings)
    if err:
        return ["fingerprint spoof: {0}".format(err)]
    failures = []
    if log != ["created", "created"]:
        failures.append("fingerprint spoof: filing the spoofing finding then the victim gave "
                        "{0}, expected two creates -- the victim was suppressed".format(log))
    log, err = _file_in_order(file_script, tmproot, [filings[1], filings[1]])
    if err or log != ["created", "commented"]:
        failures.append("fingerprint spoof control: filing the victim twice gave {0} ({1}), "
                        "expected a create then a comment".format(log, err))
    return failures


RAW_OUTPUT_WRITER = ('clean_output_value = str\n'
                     'write_outputs = lambda p, pairs: open(p, "a", encoding="utf-8").write('
                     '"".join("{0}={1}\\n".format(k, v) for k, v in pairs))\n')
OUTPUT_IMPORT = "from wc_step_output import clean_output_value, write_outputs\n"
PREFIX_LINE = 'MARKER_PREFIX = "wing-commander-board-review-finding:"\n'


def _mut_raw_outputs(script):
    if script.count(OUTPUT_IMPORT) != 1:
        sys.exit("::error::verify-reviewer-fail-closed: expected one wc_step_output "
                 "import in the prepare-oos step; update this harness.")
    indent = re.search(r"^([ \t]*)" + re.escape(OUTPUT_IMPORT), script, re.M).group(1)
    writer = "".join(indent + line + "\n" for line in RAW_OUTPUT_WRITER.splitlines())
    return script.replace(OUTPUT_IMPORT, OUTPUT_IMPORT + writer, 1)


def _mut_prefix_kept(script):
    if script.count(PREFIX_LINE) != 1:
        sys.exit("::error::verify-reviewer-fail-closed: expected one MARKER_PREFIX "
                 "line in the prepare-oos step; update this harness.")
    return script.replace(PREFIX_LINE, 'MARKER_PREFIX = "never-present:"\n', 1)


HELPER_PATH = os.path.join(".github", "scripts", "wc_step_output.py")
FLATTEN_LINE = ('item["title"] = clean_output_value(item["title"], " ").strip()\n')
ROUND_DROPPED_TEST = 'elif [ "$IN_SCOPE_COUNT" -eq 0 ] && [ "${DROPPED_COUNT:-}" != "0" ]; then'
COMPOSE_DROPPED_LINE = 'dropped = os.environ.get("DROPPED_COUNT") or "0"\n'


def check_step_output_helper(path=HELPER_PATH):
    """wc_step_output itself (loaded from `path`): every line break and a
    lone surrogate are removed, the CLI prints one line, and a key that is
    not a plain output name is refused."""
    import importlib.util
    import subprocess
    import wc_step_output
    mod = wc_step_output
    if path != HELPER_PATH:
        spec = importlib.util.spec_from_file_location("wc_step_output_under_test", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    failures = []
    for sep in LINE_BREAKS + ("\x00", "\x1b", "\u2029", "\ud800"):
        if mod.clean_output_value("a" + sep + "b") != "ab":
            failures.append("clean_output_value leaves {0!r} in place".format(sep))
    if mod.clean_output_value("a\tb\nc", " ") != "a b c":
        failures.append("clean_output_value(..., ' ') does not turn controls into spaces")
    try:
        mod.output_line("a\nb", "v")
        failures.append("output_line accepted a key containing LF")
    except ValueError:
        pass
    cli = subprocess.run([sys.executable, path, "first-failure", "FAIL x\r\noos-0-title=y"],
                         capture_output=True)
    if cli.returncode != 0 or cli.stdout.replace(b"\r\n", b"\n") != b"first-failure=FAIL xoos-0-title=y\n":
        failures.append("the CLI printed {0!r} (rc {1})".format(cli.stdout, cli.returncode))
    return failures


FINGERPRINT_HELPER_PATH = os.path.join(".github", "scripts", "wc_review_finding_fingerprint.py")


def check_review_finding_fingerprint_helper(path=FINGERPRINT_HELPER_PATH):
    """wc_review_finding_fingerprint itself (specs/062-lifecycle-review-gate
    T028, loaded from `path`): the fingerprint is stable across case/
    punctuation/whitespace variance in its normalised inputs, and differs
    when the issue number or the title actually differs."""
    import importlib.util
    import wc_review_finding_fingerprint
    mod = wc_review_finding_fingerprint
    if path != FINGERPRINT_HELPER_PATH:
        spec = importlib.util.spec_from_file_location(
            "wc_review_finding_fingerprint_under_test", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    failures = []
    a = mod.fingerprint("1", "Some Title!!", "a/b.py")
    b = mod.fingerprint("1", "some   title", "A/B.PY")
    if a != b:
        failures.append("fingerprint is not stable across case/punctuation/"
                        "whitespace variance in title/file_path")
    if a == mod.fingerprint("2", "Some Title!!", "a/b.py"):
        failures.append("fingerprint does not vary with the issue number")
    if a == mod.fingerprint("1", "Different Title", "a/b.py"):
        failures.append("fingerprint does not vary with the title")
    if len(a) != 64:
        failures.append("fingerprint is not a 64-character hex digest")
    return failures


# --- #889: the title clip, through each consumer's real extract step -----
#
# A finding whose only schema violation is a title over the schema's
# maxLength is kept with its title clipped to the limit, and the round's
# review body says so; an over-long title beside any other violation still
# fails the spec-pr-review round, and is still dropped by the board loop
# and the lifecycle review gate. The limit is read from the schema.

SPEC_REVIEW_WORKFLOW = os.path.join(".github", "workflows", "spec-pr-review.yml")
SPEC_REVIEW_EXTRACT_STEP = "Extract and validate the findings"
FINDING_SCHEMA_PATH = os.path.join(".github", "schemas", "board-review-finding.schema.json")


def _title_limit():
    import json
    with open(FINDING_SCHEMA_PATH, encoding="utf-8") as fh:
        return json.load(fh)["items"]["properties"]["title"]["maxLength"]


def _long_title_findings():
    """-> (a finding whose only fault is its over-long title, the same
    finding with `what` missing as well)."""
    import json
    long = json.loads(VALID_FINDING)[0]
    long["title"] = "An over-long reviewer title " + "x" * (_title_limit() + 3)
    also_bad = dict(long)
    del also_bad["what"]
    return long, also_bad


def _run_extract_alone(script, tmproot, transcript, findings_file):
    """One extract step over `transcript`; -> (outputs, kept findings or
    None, error)."""
    import json
    workdir, runner_temp = prepare_workdir(tmproot)
    try:
        with open(os.path.join(runner_temp, "claude-execution-output.json"),
                  "w", encoding="utf-8") as fh:
            fh.write(transcript)
        # The lifecycle extract also reads the approval-point check's result
        # (spec 137); a clear one is an empty list. Other extracts ignore it.
        with open(os.path.join(runner_temp, "approval-point-findings.json"),
                  "w", encoding="utf-8") as fh:
            fh.write("[]")
        rc, out, outputs, _ = run_step(BASH, script, workdir,
                                       {"REVIEW_VERDICT": "healthy"}, runner_temp)
        kept = None
        path = os.path.join(runner_temp, findings_file)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                kept = json.load(fh)
        return outputs, kept, (None if rc == 0 else "step exited {0}: {1}".format(rc, out))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


def _spec_review_transcript(findings):
    import json
    text = ("```wing-commander-review-findings\n" + json.dumps(findings) + "\n```\n\n"
            "```wing-commander-spec-review-actions\n[]\n```\n")
    return json.dumps([{"type": "result", "result": text}])


def _clip_problems(label, outputs, kept, original):
    """The kept list holds the one finding, its title clipped to exactly
    the limit and ending in an ellipsis, and the step's title-clip-note
    names one clip and the original length."""
    limit = _title_limit()
    problems = []
    if not kept or len(kept) != 1:
        return ["{0}: expected the finding kept, got {1!r}".format(label, kept)]
    title = kept[0].get("title", "")
    if len(title) != limit or not title.endswith("\u2026") or not original.startswith(title[:-1]):
        problems.append("{0}: kept title is {1} characters ({2!r}), expected {3} ending in "
                        "an ellipsis".format(label, len(title), title[-6:], limit))
    note = outputs.get("title-clip-note", "")
    if not note.startswith("1 finding title(s)") or str(len(original)) not in note:
        problems.append("{0}: title-clip-note={1!r}, expected one clip from {2} "
                        "characters".format(label, note, len(original)))
    return problems


def check_title_clip(extract_script, round_script, compose_script,
                     lifecycle_extract_script, spec_extract_script, tmproot):
    import json
    failures = []
    long, also_bad = _long_title_findings()

    label = "#889 board-loop: an over-long title only"
    outputs1, _outputs2, body, err = _pipeline_with(
        extract_script, round_script, compose_script, tmproot, [long])
    if err:
        failures.append("{0}: {1}".format(label, err))
    else:
        if outputs1.get("dropped-count") != "0" or outputs1.get("parse-failed") != "false":
            failures.append("{0}: dropped-count={1!r}, parse-failed={2!r}, expected '0' and "
                            "'false'".format(label, outputs1.get("dropped-count"),
                                             outputs1.get("parse-failed")))
        _o, kept, err = _run_extract_alone(extract_script, tmproot,
                                           _fenced_transcript(json.dumps([long])),
                                           "board-review-findings.json")
        failures += _clip_problems(label, outputs1, kept, long["title"])
        note = outputs1.get("title-clip-note", "")
        if not note or not body or note not in body:
            failures.append("{0}: the review body does not carry the clip note".format(label))

    label = "#889 board-loop: an over-long title and a missing what"
    outputs, kept, err = _run_extract_alone(extract_script, tmproot,
                                            _fenced_transcript(json.dumps([also_bad])),
                                            "board-review-findings.json")
    if err or outputs.get("dropped-count") != "1" or kept or outputs.get("title-clip-note"):
        failures.append("{0}: expected the finding dropped and no clip noted, got "
                        "dropped-count={1!r}, kept={2!r}, note={3!r} {4}".format(
                            label, outputs.get("dropped-count"), kept,
                            outputs.get("title-clip-note"), err or ""))

    label = "#889 lifecycle extract: an over-long title only"
    outputs, kept, err = _run_extract_alone(lifecycle_extract_script, tmproot,
                                            _fenced_transcript(json.dumps([long])),
                                            "lifecycle-review-findings.json")
    if err:
        failures.append("{0}: {1}".format(label, err))
    else:
        if outputs.get("dropped-count") != "0" or outputs.get("parse-failed") != "false":
            failures.append("{0}: dropped-count={1!r}, parse-failed={2!r}".format(
                label, outputs.get("dropped-count"), outputs.get("parse-failed")))
        failures += _clip_problems(label, outputs, kept, long["title"])

    label = "#889 lifecycle extract: an over-long title and a missing what"
    outputs, kept, err = _run_extract_alone(lifecycle_extract_script, tmproot,
                                            _fenced_transcript(json.dumps([also_bad])),
                                            "lifecycle-review-findings.json")
    if err or outputs.get("dropped-count") != "1" or kept or outputs.get("title-clip-note"):
        failures.append("{0}: expected the finding dropped and no clip noted, got "
                        "dropped-count={1!r}, kept={2!r}, note={3!r} {4}".format(
                            label, outputs.get("dropped-count"), kept,
                            outputs.get("title-clip-note"), err or ""))

    label = "#889 spec-pr-review extract: an over-long title only"
    outputs, kept, err = _run_extract_alone(spec_extract_script, tmproot,
                                            _spec_review_transcript([long]),
                                            "spec-review-findings.json")
    if err:
        failures.append("{0}: {1}".format(label, err))
    else:
        if outputs.get("failed") != "false":
            failures.append("{0}: failed={1!r}, expected 'false' (the round is not "
                            "failed by a title's length alone)".format(label, outputs.get("failed")))
        failures += _clip_problems(label, outputs, kept, long["title"])

    label = "#889 spec-pr-review extract: an over-long title and a missing what"
    outputs, kept, err = _run_extract_alone(spec_extract_script, tmproot,
                                            _spec_review_transcript([also_bad]),
                                            "spec-review-findings.json")
    if err or outputs.get("failed") != "true" or outputs.get("title-clip-note"):
        failures.append("{0}: expected the round failed and no clip noted, got failed={1!r}, "
                        "note={2!r} {3}".format(label, outputs.get("failed"),
                                                outputs.get("title-clip-note"), err or ""))

    if not failures:
        print("[ok] #889 an over-long title alone is kept and clipped, with the clip noted, "
              "and beside another violation still fails or is dropped, in spec-pr-review, "
              "the lifecycle review gate and the board loop")
    return failures


# --- T071: lifecycle-review-gate.yml's own extract step ------------------
#
# The same fail-closed shape Gate 95 already proves for board-loop.yml's
# extract step (missing transcript / non-healthy verdict / every finding
# malformed -> parse-failed=true, never read as "zero findings"), run here
# against lifecycle-review-gate.yml's own port of that step. Its output
# shape differs (in-scope-count/out-of-scope-count/dropped-count/
# parse-failed -- no "outcome", which this workflow decides later, in
# disposition, not in this step), so this reuses `_fenced_transcript()`
# (both workflows fence on the identical "wing-commander-review-findings"
# name) but not board-loop's own run_pipeline()/SCENARIOS shape.

LIFECYCLE_EXTRACT_SCENARIOS = [
    ("missing transcript file", dict(transcript=None, review_verdict="healthy"), "true"),
    ("non-healthy agent verdict",
     dict(transcript=_fenced_transcript("[]"), review_verdict="rate_limited"), "true"),
    ("every extracted finding malformed",
     dict(transcript=_fenced_transcript('[{"not": "a valid finding"}]'), review_verdict="healthy"),
     "true"),
    # #889: a dropped finding may have been in scope; an out-of-scope
    # survivor must not let the round resolve clean.
    ("a malformed finding beside a valid out-of-scope one",
     dict(transcript=_fenced_transcript(json.dumps(
         [_oos_finding("fine", path="f.py"), {"not": "a valid finding"}])),
         review_verdict="healthy"), "true"),
    ("control: genuinely zero findings, healthy verdict",
     dict(transcript=_fenced_transcript("[]"), review_verdict="healthy"), "false"),
    # Spec 137: the approval-point check (the step before extract) left no
    # readable result -- the round is not completed, never clean.
    ("the approval-point check left no result",
     dict(transcript=_fenced_transcript("[]"), review_verdict="healthy", approval=None), "true"),
    ("the approval-point check left an unreadable result",
     dict(transcript=_fenced_transcript("[]"), review_verdict="healthy", approval="{not json"),
     "true"),
]


def run_lifecycle_extract(script, tmproot, transcript=None, review_verdict="healthy",
                          approval="[]"):
    """lifecycle-review-gate.yml's "Extract and validate the review
    findings" step alone -- its pristine-snapshot import shape
    (RUNNER_TEMP/wc-pristine/scripts) is identical to board-loop.yml's own
    step, so this reuses prepare_workdir()/stage_pristine() unchanged.
    `approval` is the approval-point check's result file (spec 137), None
    for none written."""
    workdir, runner_temp = prepare_workdir(tmproot)
    try:
        if transcript is not None:
            with open(os.path.join(runner_temp, "claude-execution-output.json"),
                      "w", encoding="utf-8") as fh:
                fh.write(transcript)
        if approval is not None:
            with open(os.path.join(runner_temp, "approval-point-findings.json"),
                      "w", encoding="utf-8") as fh:
                fh.write(approval)
        rc, out, outputs, _ = run_step(
            BASH, script, workdir, {"REVIEW_VERDICT": review_verdict}, runner_temp)
        return outputs, (None if rc == 0 else "step exited {0}: {1}".format(rc, out))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


def check_lifecycle_extract(extract_script, tmproot):
    failures = []
    for name, kwargs, want_parse_failed in LIFECYCLE_EXTRACT_SCENARIOS:
        outputs, err = run_lifecycle_extract(extract_script, tmproot, **kwargs)
        label = "lifecycle extract: {0}".format(name)
        if err:
            failures.append("{0}: {1}".format(label, err))
            continue
        if outputs.get("parse-failed") != want_parse_failed:
            failures.append("{0}: parse-failed={1!r}, expected {2!r}".format(
                label, outputs.get("parse-failed"), want_parse_failed))
        else:
            print("[ok] #T071 {0}: parse-failed={1!r}".format(label, outputs.get("parse-failed")))
    return failures


def check_lifecycle_extract_approval(extract_script, tmproot):
    """Spec 137 (FR-008/FR-009): an approval-point finding joins the round
    as in scope, so a reviewer that found nothing still cannot make the
    round clean while the spec change is open."""
    finding = {"title": "spec.md changed since approval, no justification covers abc (round 2)",
               "what": "spec.md differs from the approved version.",
               "evidence": {"file_paths": ["specs/137-x/spec.md"]},
               "in_scope": True, "failure_class": "silent",
               "silent_description": "the final PR would merge with an unapproved spec change",
               "severity": "important", "security": False,
               "fingerprint_basis": {"file_path": "specs/137-x/spec.md",
                                     "gate_or_artifact": "wc_approval_point.py verify"}}
    outputs, err = run_lifecycle_extract(extract_script, tmproot,
                                         transcript=_fenced_transcript("[]"),
                                         approval=json.dumps([finding]))
    label = "lifecycle extract: an approval-point finding beside zero reviewer findings"
    if err:
        return ["{0}: {1}".format(label, err)]
    if outputs.get("in-scope-count") != "1" or outputs.get("parse-failed") != "false":
        return ["{0}: in-scope-count={1!r}, parse-failed={2!r}, expected '1' and 'false'".format(
            label, outputs.get("in-scope-count"), outputs.get("parse-failed"))]
    print("[ok] #137 {0}: in-scope-count='1'".format(label))
    return []


LIFECYCLE_EXTRACT_MISSING_ELSE_RE = re.compile(
    r"else:\n"
    r"(?:[ \t]*#[^\n]*\n)*"
    r'[ \t]*print\("::warning::lifecycle-review-gate reviewer: '
    r'claude-execution-output\.json does not exist[^\n]*"\)\n'
    r"[ \t]*parse_failed = True\n")


def check_lifecycle_extract_mutation(extract_script, tmproot):
    """The #499-round-4-shaped regression, put back on lifecycle-review-
    gate.yml's own port of the fix: the missing-file branch stops setting
    parse_failed. Must be caught."""
    new_script, n = LIFECYCLE_EXTRACT_MISSING_ELSE_RE.subn(
        "else:\n    pass\n", extract_script, count=1)
    if n != 1:
        return ["lifecycle extract mutation: expected exactly one match for "
                "the missing-file branch in {0}, found {1} -- the step text "
                "may have changed shape; update this harness alongside it.".format(
                    LIFECYCLE_WORKFLOW, n)]
    outputs, err = run_lifecycle_extract(new_script, tmproot, transcript=None,
                                         review_verdict="healthy")
    if err:
        return ["lifecycle extract mutation: the mutated step errored instead "
                "of demonstrating the regression: {0}".format(err)]
    if outputs.get("parse-failed") == "true":
        return ["mutation 'lifecycle extract missing-file branch stops setting "
                "parse_failed' was NOT caught"]
    print("note: mutation 'lifecycle extract missing-file branch stops setting "
          "parse_failed' confirmed caught (parse-failed={0!r}).".format(
              outputs.get("parse-failed")))
    return []


# --- T071: disposition's round-budget short-circuit -----------------------
#
# SC-008/FR-037: the budget-exhaustion branch must write
# `outcome: budget-exhausted` and return BEFORE reading the findings
# artifact -- proven by never staging that artifact file at all and still
# expecting the step to succeed.

LIFECYCLE_ISSUE = "42"
LIFECYCLE_PR = "7"
LIFECYCLE_HEAD_SHA = "deadbeef0000"


def _lifecycle_partition_workdir(tmproot):
    """A workdir with .wc-pristine-repo/.github/scripts/wc_review_finding_fingerprint.py
    present -- the partition step imports it from there (T073/F1:
    `disposition`'s workspace root is the reviewed PR's own untrusted
    checkout, so it resolves every script from its own trusted copy, the
    same ".wc-pristine-repo" idiom board-loop.yml uses). T074: review_gate
    itself is no longer read from a file here -- it arrives as the
    REVIEW_GATE_JSON env var, the lifecycle issue's own marker as
    `disposition`'s earlier "Read the current review_gate marker" step
    would have fetched it."""
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    scripts_dir = os.path.join(workdir, ".wc-pristine-repo", ".github", "scripts")
    os.makedirs(scripts_dir, exist_ok=True)
    # board_item_marker.py: wc_convergence.py imports its marker wrapper.
    for helper in ("wc_review_finding_fingerprint.py", "wc_convergence.py",
                   "wc_finding_triage.py", "board_item_marker.py"):
        shutil.copyfile(os.path.join(".github", "scripts", helper),
                        os.path.join(scripts_dir, helper))
    return workdir, runner_temp


def _lifecycle_partition_env(review_gate, round_budget="5"):
    return {"ISSUE": LIFECYCLE_ISSUE, "PR_NUMBER": LIFECYCLE_PR,
           "ROUND_BUDGET": round_budget,
           "REVIEW_GATE_JSON": json.dumps(review_gate)}


EXHAUSTED_REVIEW_GATE = {"round": 5, "head_sha": "old", "outcome": "findings",
                         "findings_open": 2, "folded_fingerprints": ["a"],
                         "filed_fingerprints": ["b"], "updated_at": None}


def check_lifecycle_budget_exhaustion(partition_script, tmproot):
    workdir, runner_temp = _lifecycle_partition_workdir(tmproot)
    try:
        rc, out, outputs, _ = run_step(
            BASH, partition_script, workdir,
            _lifecycle_partition_env(EXHAUSTED_REVIEW_GATE), runner_temp)
        if rc != 0:
            return ["lifecycle budget-exhaustion: step exited {0}: {1} (must "
                    "succeed WITHOUT the findings artifact ever staged -- "
                    "proving it returns before reading it)".format(rc, out)]
        failures = []
        if outputs.get("outcome") != "budget-exhausted":
            failures.append("lifecycle budget-exhaustion: outcome={0!r}, "
                            "expected 'budget-exhausted'".format(outputs.get("outcome")))
        if outputs.get("findings-open") != "2":
            failures.append("lifecycle budget-exhaustion: findings-open was not "
                            "carried over unchanged (got {0!r}, expected '2')".format(
                                outputs.get("findings-open")))
        if outputs.get("folded-fingerprints") != "a":
            failures.append("lifecycle budget-exhaustion: folded-fingerprints was "
                            "not carried over unchanged (got {0!r}, expected "
                            "'a')".format(outputs.get("folded-fingerprints")))
        if outputs.get("filed-fingerprints") != "b":
            failures.append("lifecycle budget-exhaustion: filed-fingerprints was "
                            "not carried over unchanged (got {0!r}, expected "
                            "'b')".format(outputs.get("filed-fingerprints")))
        if not failures:
            print("[ok] #T071 lifecycle budget-exhaustion: outcome=budget-exhausted, "
                  "findings_open/fingerprints carried over, findings artifact never read")
        return failures
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


LIFECYCLE_BUDGET_TEST = "if round_ > budget:\n"


def check_lifecycle_budget_exhaustion_mutation(partition_script, tmproot):
    """The budget short-circuit removed: the step then falls through to
    reading the findings artifact, which (deliberately never staged) makes
    it error out instead of succeeding -- proving this check would catch
    the short-circuit being silently dropped."""
    if partition_script.count(LIFECYCLE_BUDGET_TEST) != 1:
        return ["lifecycle budget-exhaustion mutation: expected one {0!r} in "
                "the partition step; update this harness.".format(LIFECYCLE_BUDGET_TEST)]
    mutated = partition_script.replace(LIFECYCLE_BUDGET_TEST, "if False:\n", 1)
    workdir, runner_temp = _lifecycle_partition_workdir(tmproot)
    try:
        rc, out, outputs, _ = run_step(
            BASH, mutated, workdir,
            _lifecycle_partition_env(EXHAUSTED_REVIEW_GATE), runner_temp)
        if rc == 0 and outputs.get("outcome") == "budget-exhausted":
            return ["mutation 'lifecycle budget-exhaustion short-circuit "
                    "removed' was NOT caught"]
        print("note: mutation 'lifecycle budget-exhaustion short-circuit "
              "removed' confirmed caught (rc={0}, outcome={1!r}).".format(
                  rc, outputs.get("outcome")))
        return []
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


# --- T072: `merge` job's stderr-classification and announcement logic -----
#
# FR-030/FR-037: "Squash-merge the lifecycle PR" classifies a failed
# `gh pr merge` call's stderr into workflow-scope/generic by regex, and
# "Announce the merge decision on the lifecycle issue" composes one of five
# message bodies from that classification plus the preconditions outputs --
# `grep -rn "workflow-scope\|failure-kind" .github/scripts/*.py` finds
# nothing, so until now neither had ever actually been run. Extended here
# (Gate 95, no new gate number), matching T071's own precedent for this
# workflow.

LIFECYCLE_MERGE_STEP = "Squash-merge the lifecycle PR"
LIFECYCLE_ANNOUNCE_STEP = "Announce the merge decision on the lifecycle issue"

WORKFLOW_SCOPE_STDERR = (
    "refusing to allow a GitHub App to create or update workflow "
    "`.github/workflows/lifecycle-review-gate.yml` without `workflows` permission")
GENERIC_MERGE_STDERR = (
    "GraphQL: Head branch was modified. Review and try the merge again. "
    "(mergePullRequest)")

STUB_GH_MERGE = r"""#!/usr/bin/env bash
if [ "$1 $2" = "pr merge" ]; then
  if [ "$STUB_MERGE_OK" = "true" ]; then
    exit 0
  fi
  printf '%s\n' "$STUB_MERGE_STDERR" >&2
  exit 1
fi
exit 0
"""


def run_lifecycle_merge(script, tmproot, ok, stderr_text=""):
    """lifecycle-review-gate.yml's "Squash-merge the lifecycle PR" step
    alone, against a stub `gh pr merge` that either succeeds or exits 1
    with the given stderr."""
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    try:
        bindir = os.path.join(workdir, "stub-bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB_GH_MERGE)
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        env = {"PR_NUMBER": LIFECYCLE_PR, "HEAD_SHA": LIFECYCLE_HEAD_SHA,
              "GH_TOKEN": "x", "GITHUB_REPOSITORY": "example/example",
              "STUB_MERGE_OK": "true" if ok else "false",
              "STUB_MERGE_STDERR": stderr_text,
              "PATH": bindir + os.pathsep + os.environ["PATH"]}
        rc, out, outputs, _ = run_step(BASH, script, workdir, env, runner_temp)
        return rc, outputs, out
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


LIFECYCLE_MERGE_SCENARIOS = [
    ("success", dict(ok=True), {"merged": "true"}),
    ("workflow-scope refusal", dict(ok=False, stderr_text=WORKFLOW_SCOPE_STDERR),
     {"merged": "false", "failure-kind": "workflow-scope"}),
    ("generic failure", dict(ok=False, stderr_text=GENERIC_MERGE_STDERR),
     {"merged": "false", "failure-kind": "generic"}),
]


def check_lifecycle_merge_classification(merge_script, tmproot):
    failures = []
    for name, kwargs, want in LIFECYCLE_MERGE_SCENARIOS:
        rc, outputs, out = run_lifecycle_merge(merge_script, tmproot, **kwargs)
        label = "lifecycle merge: {0}".format(name)
        # continue-on-error is a STEP-level workflow property this harness
        # does not model; the real job's own "Fail the job on an
        # attempted-but-failed merge" step reads steps.merge.outcome for
        # that, not this call's rc -- so only the success scenario, which
        # must not exit non-zero at all, asserts rc.
        if name == "success" and rc != 0:
            failures.append("{0}: step exited {1}: {2}".format(label, rc, out))
            continue
        before = len(failures)
        for key, expect in want.items():
            if outputs.get(key) != expect:
                failures.append("{0}: {1}={2!r}, expected {3!r} (outputs={4!r})".format(
                    label, key, outputs.get(key), expect, outputs))
        if name != "success" and not outputs.get("failure-detail"):
            failures.append("{0}: failure-detail was not set (outputs={1!r})".format(
                label, outputs))
        if len(failures) == before:
            print("[ok] #T072 {0}: {1}".format(
                label, {k: outputs.get(k) for k in want}))
    return failures


LIFECYCLE_MERGE_REGEX_TEST = (
    "'workflows? (permission|scope)|without .?workflows?.? (permission|scope)"
    "|refusing to allow'")


def check_lifecycle_merge_classification_mutation(merge_script, tmproot):
    """The workflow-scope regex widened to match nothing: a real
    workflow-scope refusal must then be misclassified as generic --
    proving this check would catch the classification being silently
    broken."""
    if merge_script.count(LIFECYCLE_MERGE_REGEX_TEST) != 1:
        return ["lifecycle merge classification mutation: expected one {0!r} "
                "in the merge step; update this harness alongside it.".format(
                    LIFECYCLE_MERGE_REGEX_TEST)]
    mutated = merge_script.replace(
        LIFECYCLE_MERGE_REGEX_TEST, "'this-pattern-matches-nothing-zzz'", 1)
    rc, outputs, out = run_lifecycle_merge(
        mutated, tmproot, ok=False, stderr_text=WORKFLOW_SCOPE_STDERR)
    if outputs.get("failure-kind") == "workflow-scope":
        return ["mutation 'lifecycle merge workflow-scope regex widened to "
                "match nothing' was NOT caught"]
    print("note: mutation 'lifecycle merge workflow-scope regex widened to "
          "match nothing' confirmed caught (rc={0}, failure-kind={1!r}).".format(
              rc, outputs.get("failure-kind")))
    return []


STUB_GH_ANNOUNCE = r"""#!/usr/bin/env bash
if [ "$1 $2" = "issue comment" ]; then
  shift 2
  body=""
  while [ $# -gt 0 ]; do
    if [ "$1" = "--body" ]; then
      body="$2"
    fi
    shift
  done
  printf '%s' "$body" > "$STUB_BODY_FILE"
  exit 0
fi
exit 0
"""


def _lifecycle_announce_env(body_file, **overrides):
    env = {"ISSUE": LIFECYCLE_ISSUE, "PR_NUMBER": LIFECYCLE_PR, "ROUND": "3",
          "HEAD_SHA": LIFECYCLE_HEAD_SHA, "MAY_MERGE": "", "UNMET_REASON": "",
          "PENDING": "", "MERGED": "", "FAILURE_KIND": "", "FAILURE_DETAIL": "",
          "REVIEW_GATE_OUTCOME": "success",
          # The preconditions step's `conditions` output (MERGER_CONDITIONS
          # joined, check_lifecycle_preconditions_wiring),
          # which the real job always passes, empty when that step never ran.
          "CONDITIONS": ", ".join(LIFECYCLE_MERGE_CONDITIONS),
          "GH_TOKEN": "x", "GITHUB_REPOSITORY": "example/example",
          "STUB_BODY_FILE": body_file}
    env.update(overrides)
    return env


LIFECYCLE_PRECONDITIONS_STEP = "Evaluate the merge preconditions against the current head SHA"


def check_lifecycle_preconditions_wiring():
    """Spec 147 round-3 review: the preconditions step publishes the
    MERGER_CONDITIONS names (the announcement harness above feeds the same
    tuple), and it no longer sets REVIEW_GATE_JSON -- evaluate() reads the
    verdict, marker included, fresh, so that env would be dead."""
    step = find_step(LIFECYCLE_WORKFLOW, LIFECYCLE_PRECONDITIONS_STEP)
    failures = []
    if "import MERGER_CONDITIONS as CONDITIONS" not in str(step.get("run") or ""):
        failures.append("lifecycle preconditions: the step no longer publishes MERGER_CONDITIONS, "
                        "the tuple this harness's announcement env uses")
    if "REVIEW_GATE_JSON" in (step.get("env") or {}):
        failures.append("lifecycle preconditions: the step sets REVIEW_GATE_JSON, which "
                        "evaluate() never reads")
    if not failures:
        print("[ok] lifecycle preconditions: publishes MERGER_CONDITIONS, sets no dead review_gate env")
    return failures


def run_lifecycle_announce(script, tmproot, **overrides):
    """lifecycle-review-gate.yml's "Announce the merge decision on the
    lifecycle issue" step alone, capturing the `--body` a stub
    `gh issue comment` was called with."""
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    try:
        bindir = os.path.join(workdir, "stub-bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB_GH_ANNOUNCE)
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        body_file = os.path.join(workdir, "posted-body.md")
        open(body_file, "w").close()
        env = _lifecycle_announce_env(body_file, **overrides)
        env["PATH"] = bindir + os.pathsep + os.environ["PATH"]
        rc, out, outputs, _ = run_step(BASH, script, workdir, env, runner_temp)
        with open(body_file, encoding="utf-8") as fh:
            body = fh.read()
        return rc, body, out
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


# Each scenario's env mirrors the real job's own output combinations --
# MAY_MERGE is only ever "true" when the merge step ran at all (its `if:`
# gates on steps.preconditions.outputs.may-merge == 'true'), so a
# workflow-scope/generic refusal always carries MAY_MERGE=true alongside
# FAILURE_KIND, exercising that the FAILURE_KIND branch wins ahead of the
# plainer "preconditions held" branch below it, not merely that each
# branch works in isolation.
LIFECYCLE_ANNOUNCE_SCENARIOS = [
    ("merged", dict(MERGED="true", MAY_MERGE="true"),
     # The conditions line lists MERGER_CONDITIONS (spec 147: the kill
     # switch and the merge verdict, which carries every other condition).
     ["**merged**", "review round 3", "kill_switch_clear, merge_verdict"]),
    ("workflow-scope refusal",
     dict(MERGED="false", MAY_MERGE="true", FAILURE_KIND="workflow-scope",
          FAILURE_DETAIL=WORKFLOW_SCOPE_STDERR),
     ["credential scope reason", "gh auth refresh", WORKFLOW_SCOPE_STDERR]),
    ("merge attempted, preconditions held",
     dict(MERGED="false", MAY_MERGE="true", FAILURE_KIND="generic",
          FAILURE_DETAIL=GENERIC_MERGE_STDERR),
     ["the merge call itself failed", GENERIC_MERGE_STDERR]),
    ("unmet condition",
     dict(MERGED="", MAY_MERGE="false", UNMET_REASON="checks_green"),
     ["checks_green", "does not hold", "kill_switch_clear, merge_verdict"]),
    # Spec 138: the register refusal is named on the issue like any other.
    ("register touched",
     dict(MERGED="", MAY_MERGE="false", UNMET_REASON="decided_alert_register_untouched"),
     ["`decided_alert_register_untouched` does not hold"]),
    # Code review of #1233: the lint aggregate not having reported yet is
    # announced as pending, never as a precondition that does not hold.
    ("lint aggregate pending",
     dict(MERGED="", MAY_MERGE="false", UNMET_REASON="gate_suite_green", PENDING="true"),
     ["has not reported yet", "clears on its own"]),
    ("preconditions never evaluated",
     dict(MERGED="", MAY_MERGE="", UNMET_REASON="", REVIEW_GATE_OUTCOME="skipped"),
     ["were never evaluated", "closed mid-round"]),
    # #826: the marker read failed, so the preconditions step was skipped --
    # the body names that, never "closed mid-round".
    ("review_gate marker read failed",
     dict(MERGED="", MAY_MERGE="", UNMET_REASON="", REVIEW_GATE_OUTCOME="failure"),
     ["review_gate marker could not be read"]),
]


def check_lifecycle_announce(announce_script, tmproot):
    failures = []
    for name, overrides, want_substrings in LIFECYCLE_ANNOUNCE_SCENARIOS:
        rc, body, out = run_lifecycle_announce(announce_script, tmproot, **overrides)
        label = "lifecycle announce: {0}".format(name)
        if rc != 0:
            failures.append("{0}: step exited {1}: {2}".format(label, rc, out))
            continue
        before = len(failures)
        for want in want_substrings:
            if want not in body:
                failures.append("{0}: posted body did not contain {1!r}. body={2!r}".format(
                    label, want, body))
        if len(failures) == before:
            print("[ok] #T072 {0}".format(label))
    return failures


LIFECYCLE_ANNOUNCE_KIND_TEST = 'elif [ "$FAILURE_KIND" = "workflow-scope" ]; then'


def check_lifecycle_announce_mutation(announce_script, tmproot):
    """The workflow-scope branch's own condition typo'd into
    unreachability: a workflow-scope refusal must then fall through to the
    plainer "preconditions held" body, losing the maintainer hand-off text
    -- proving this check would catch that misdirection."""
    if announce_script.count(LIFECYCLE_ANNOUNCE_KIND_TEST) != 1:
        return ["lifecycle announce mutation: expected one {0!r} in the "
                "announce step; update this harness alongside it.".format(
                    LIFECYCLE_ANNOUNCE_KIND_TEST)]
    mutated = announce_script.replace(
        LIFECYCLE_ANNOUNCE_KIND_TEST,
        'elif [ "$FAILURE_KIND" = "zzz-never-matches" ]; then', 1)
    rc, body, out = run_lifecycle_announce(
        mutated, tmproot, MERGED="false", MAY_MERGE="true",
        FAILURE_KIND="workflow-scope", FAILURE_DETAIL=WORKFLOW_SCOPE_STDERR)
    if rc == 0 and "credential scope reason" not in body:
        print("note: mutation 'lifecycle announce workflow-scope branch "
              "unreachable' confirmed caught (body did not name the "
              "credential scope reason).")
        return []
    return ["mutation 'lifecycle announce workflow-scope branch unreachable' "
            "was NOT caught (rc={0}, body={1!r})".format(rc, body)]


LIFECYCLE_ANNOUNCE_MARKER_TEST = 'elif [ "$REVIEW_GATE_OUTCOME" = "failure" ]; then'


def check_lifecycle_announce_marker_mutation(announce_script, tmproot):
    """#826: the marker-read-failed branch made unreachable -- a failed
    marker read must then be misreported as a mid-round close."""
    if announce_script.count(LIFECYCLE_ANNOUNCE_MARKER_TEST) != 1:
        return ["lifecycle announce #826 mutation: expected one {0!r} in the "
                "announce step; update this harness.".format(
                    LIFECYCLE_ANNOUNCE_MARKER_TEST)]
    mutated = announce_script.replace(
        LIFECYCLE_ANNOUNCE_MARKER_TEST,
        'elif [ "$REVIEW_GATE_OUTCOME" = "zzz-never-matches" ]; then', 1)
    rc, body, out = run_lifecycle_announce(
        mutated, tmproot, REVIEW_GATE_OUTCOME="failure")
    if rc == 0 and "review_gate marker could not be read" not in body:
        print("note: mutation 'lifecycle announce marker-read-failed branch "
              "unreachable' confirmed caught.")
        return []
    return ["mutation 'lifecycle announce marker-read-failed branch "
            "unreachable' was NOT caught (rc={0}, body={1!r})".format(rc, body)]


def _mut_once(script, old, new, what):
    if script.count(old) != 1:
        sys.exit("::error::verify-reviewer-fail-closed: expected one {0} in its step; "
                 "update this harness.".format(what))
    return script.replace(old, new, 1)


def check_583(extract_script, round_script, compose_script, oos_script, file_script,
              tmproot):
    failures = []
    for label, found in (
            ("wc_step_output removes line breaks and lone surrogates", check_step_output_helper()),
            ("wc_review_finding_fingerprint is stable and issue/title-sensitive",
             check_review_finding_fingerprint_helper()),
            ("hostile titles never set other outputs", check_oos_output_sanitised(oos_script, tmproot)),
            ("title flattening and dropped findings",
             check_oos_title_validated(extract_script, oos_script, round_script,
                                       compose_script, tmproot)),
            ("fixed body-file paths", filing_step_problems(open(WORKFLOW, encoding="utf-8").read())
             + check_oos_body_files(oos_script, tmproot)),
            ("fingerprint spoof", check_fingerprint_spoof(oos_script, file_script, tmproot))):
        failures += found
        if not found:
            print("[ok] #583 {0}".format(label))

    # One mutation per fix, each of which must be caught.
    helper_copy = os.path.join(tmproot, "wc_step_output_keeps_surrogates.py")
    with open(HELPER_PATH, encoding="utf-8") as fh:
        helper_src = fh.read()
    with open(helper_copy, "w", encoding="utf-8") as fh:
        fh.write(_mut_once(helper_src, '("Cc", "Cs")', '("Cc",)', "category tuple"))
    text = open(WORKFLOW, encoding="utf-8").read()
    mutations = (
        ("prepare-oos writes titles raw",
         lambda: check_oos_output_sanitised(_mut_raw_outputs(oos_script), tmproot)),
        ("clean_output_value keeps lone surrogates",
         lambda: check_step_output_helper(helper_copy)),
        ("extract stops flattening titles (a tab or line break drops the finding)",
         lambda: check_oos_title_validated(
             _mut_once(extract_script, FLATTEN_LINE, "pass\n", "title flattening line"),
             oos_script, round_script, compose_script, tmproot)),
        ("the round converges although a finding was dropped",
         lambda: check_oos_title_validated(
             extract_script, oos_script,
             _mut_once(round_script, ROUND_DROPPED_TEST,
                       'elif false; then', "dropped-count test"),
             compose_script, tmproot)),
        ("the review body omits the dropped count",
         lambda: check_oos_title_validated(
             extract_script, oos_script, round_script,
             _mut_once(compose_script, COMPOSE_DROPPED_LINE, 'dropped = "0"\n',
                       "dropped-count read"), tmproot)),
        ("a filing step reads body-file from a step output",
         lambda: filing_step_problems(text.replace(
             OOS_BODY_INPUT.format(2), "${{ steps.prepare-oos.outputs.oos-2-body-file }}", 1))),
        ("agent text keeps the marker prefix",
         lambda: check_fingerprint_spoof(_mut_prefix_kept(oos_script), file_script, tmproot)),
    )
    for label, run in mutations:
        caught = run()
        if caught:
            print("note: mutation caught (#583 {0}): {1}".format(label, caught[0][:160]))
        else:
            failures.append("mutation '#583 {0}' was NOT caught".format(label))
    return failures


# --- T077: `select`'s fork/cross-repo and non-default-base exclusion ------
#
# FR-005/security (maintainer review 5355876805 F5): a fork PR's
# `headRefName` is not a trust boundary -- a fork branch sharing this
# repository's own `spec/NNN-...` name would otherwise have origin's own
# branch of that name reviewed and passed while GitHub renders the status
# against the fork's own SHA. Run the SHIPPED "Fetch open PRs..." step
# (via wc_shell_harness.run_step against a real git clone, not a copy of
# it) so a regression in the shell `[ ... ] || continue` guards is caught
# against the real script, not a re-derivation of it.

LIFECYCLE_SELECT_STEP = "Fetch open PRs and select the next lifecycle review candidate"
SELECT_SPEC_SLUG = "999-select-harness"
SELECT_ISSUE = "77"

SELECT_GH_STUB = """#!/usr/bin/env bash
# Mimics `gh ... --jq '.[] | @base64'`: the real gh CLI applies --jq itself,
# so the workflow step never sees raw JSON on stdout -- this stub must
# apply the same transform, not merely echo the canned array.
if [ "$1 $2" = "pr list" ]; then
  cat <<'JSON' | jq -c '.[] | @base64' -r
[
  {{"number": 1, "headRefName": "spec/{slug}", "headRefOid": "cross0001", "createdAt": "2026-01-01T00:00:00Z", "isCrossRepository": true, "baseRefName": "main"}},
  {{"number": 2, "headRefName": "spec/{slug}", "headRefOid": "base00002", "createdAt": "2026-01-02T00:00:00Z", "isCrossRepository": false, "baseRefName": "develop"}},
  {{"number": 4, "headRefName": "spec/{slug}", "headRefOid": "valid0004", "createdAt": "2026-01-04T00:00:00Z", "isCrossRepository": false, "baseRefName": "main"}},
  {{"number": 3, "headRefName": "spec/{slug}", "headRefOid": "valid0003", "createdAt": "2026-01-03T00:00:00Z", "isCrossRepository": false, "baseRefName": "main"}}
]
JSON
  exit 0
fi
# #889: select's per-candidate readiness snapshot. Every PR is green and
# mergeable unless named in STUB_PENDING (its lint check still running),
# STUB_AGG_PENDING (a unit finished just now and the `lint` aggregate has
# not reported: code review of #1233) or STUB_VIEW_FAIL (the read fails).
if [ "$1 $2" = "pr view" ]; then
  case " ${{STUB_VIEW_FAIL:-}} " in *" $3 "*) echo 'gh: Server Error (HTTP 502)' >&2; exit 1 ;; esac
  case " ${{STUB_AGG_PENDING:-}} " in
    *" $3 "*)
      printf '{{"headRefOid": "valid%04d", "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "statusCheckRollup": [{{"name": "lint-shard-1", "workflowName": "lint · workflows", "status": "COMPLETED", "conclusion": "SUCCESS", "completedAt": "%s"}}]}}\n' "$3" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
      exit 0 ;;
  esac
  case " ${{STUB_PENDING:-}} " in
    *" $3 "*) state='"status": "IN_PROGRESS", "conclusion": ""' ;;
    *) state='"status": "COMPLETED", "conclusion": "SUCCESS"' ;;
  esac
  printf '{{"headRefOid": "valid%04d", "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "statusCheckRollup": [{{"name": "lint", "workflowName": "lint · workflows", %s}}]}}\n' "$3" "$state"
  exit 0
fi
# Owner decision, 2026-12-04: a selecting run lists this workflow's own
# runs to skip a PR whose per-PR run is queued or running. The real gh
# applies --jq itself, so this prints the display titles that survive it:
# one per PR in STUB_ACTIVE, plus the selecting run's own plain title.
# STUB_RUNS_FAIL=1 fails the read. Runs are listed one status at a time
# (code review of #1551): STUB_ACTIVE's runs answer only under
# STUB_ACTIVE_STATUS (default in_progress), and an unfiltered list is not
# served, since the 100 newest runs can hide a long-queued round.
# STUB_ACTIVE_STEPS moves the round along instead: its Nth word is the
# status it has at the Nth runs read (the last word holds).
case "$1 $2" in
  "api repos/example/example/actions/workflows/lifecycle-review-gate.yml/runs?status="*"&per_page=100")
    [ -z "${{STUB_RUNS_FAIL:-}}" ] || {{ echo 'gh: Server Error (HTTP 502)' >&2; exit 1; }}
    st="${{2#*runs?status=}}"; st="${{st%%&*}}"
    [ "$st" = "in_progress" ] && echo "lifecycle-review-gate"
    now="${{STUB_ACTIVE_STATUS:-in_progress}}"
    if [ -n "${{STUB_ACTIVE_STEPS:-}}" ]; then
      reads=$(( $(cat "$STUB_STATE/runs-reads" 2>/dev/null || echo 0) + 1 ))
      echo "$reads" > "$STUB_STATE/runs-reads"
      set -- $STUB_ACTIVE_STEPS
      [ "$reads" -le "$#" ] || reads=$#
      now="${{!reads}}"
    fi
    if [ "$st" = "$now" ]; then
      for n in ${{STUB_ACTIVE:-}}; do echo "lifecycle-review-gate PR #$n"; done
    fi
    exit 0 ;;
esac
# #826: the review_gate marker is read through REST. STUB_COMMENTS picks
# the answer: ok (an empty comment list under `--paginate --jq '.[]'`
# prints nothing), gone (the issue was deleted: HTTP 404 on stderr) or down
# (HTTP 500: gh prints the error body on stdout and the status on stderr).
# #889 (code review of #1186): the lifecycle issue's own state, read before
# the marker. STUB_ISSUE_STATE picks it: open (the default), closed, or
# down (the read fails).
case "$1 $2" in
  "api repos/example/example/issues/{issue}")
    case "${{STUB_ISSUE_STATE:-open}}" in
      open) echo open; exit 0 ;;
      closed) echo closed; exit 0 ;;
      down) echo 'gh: Server Error (HTTP 502)' >&2; exit 1 ;;
    esac ;;
  "api repos/example/example/issues/{issue}/comments")
    case "${{STUB_COMMENTS:-ok}}" in
      ok) exit 0 ;;
      gone) echo 'gh: Not Found (HTTP 404)' >&2; exit 1 ;;
      down) echo '{{"message":"Server Error","status":"500"}}'
            echo 'gh: Server Error (HTTP 500)' >&2; exit 1 ;;
    esac ;;
esac
exit 1
""".format(slug=SELECT_SPEC_SLUG, issue=SELECT_ISSUE)


def _make_select_repo(root, issue=SELECT_ISSUE):
    """A real git repo (bare remote + clone) with a spec/999-select-harness
    branch carrying spec-meta.json at stage: review, issue: SELECT_ISSUE --
    the one candidate branch every PR fixture in SELECT_GH_STUB names."""
    work = tempfile.mkdtemp(dir=root)
    remote = os.path.join(work, "remote.git")
    repo = os.path.join(work, "repo")
    spec_dir = "specs/{0}".format(SELECT_SPEC_SLUG)
    meta = {"spec_dir": spec_dir, "stage": "review"}
    if issue is not None:
        meta["issue"] = int(issue)
    meta = json.dumps(meta)
    setup = """
git init --bare -q -b main '{remote}'
git clone -q '{remote}' '{repo}'
cd '{repo}'
git config user.email harness@example.invalid
git config user.name harness
mkdir -p '{spec_dir}'
printf '%s\\n' '{meta}' > '{spec_dir}/spec-meta.json'
git add -A
git commit -q -m seed
git branch -q spec/{slug} main
git push -q origin main spec/{slug}
""".format(remote=remote, repo=repo, spec_dir=spec_dir, meta=meta, slug=SELECT_SPEC_SLUG)
    proc = _sh_select(setup, work)
    if proc.returncode != 0:
        sys.exit("::error::verify-reviewer-fail-closed: select harness could not "
                 "seed a git workspace: {0}{1}".format(proc.stdout, proc.stderr))
    return repo


def _sh_select(script, cwd):
    path = os.path.join(cwd, "_setup.sh")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(script)
    return subprocess.run([BASH, "-e", path.replace("\\", "/")], cwd=cwd,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def _stage_select_trusted_copy(repo):
    """Copies the real _shared/read-spec-meta.sh (+ the project-name.sh
    parser it reads names with, spec 114, and the kv.sh helper it sources), wc_lifecycle_review_marker.py
    (+ its board_item_marker.py dependency) and lifecycle_readiness.py (#889, + the board_readiness.py it
    calls for the checks rules) into .wc-pristine-repo -- the
    step under test resolves both from there, never the workspace root
    (T073)."""
    actions_dir = os.path.join(repo, ".wc-pristine-repo", ".github", "actions", "_shared")
    scripts_dir = os.path.join(repo, ".wc-pristine-repo", ".github", "scripts")
    os.makedirs(actions_dir, exist_ok=True)
    os.makedirs(scripts_dir, exist_ok=True)
    for name in ("read-spec-meta.sh", "project-name.sh", "kv.sh"):
        shutil.copyfile(
            os.path.join(".github", "actions", "_shared", name),
            os.path.join(actions_dir, name))
    for name in ("wc_lifecycle_review_marker.py", "board_item_marker.py",
                 "lifecycle_readiness.py", "board_readiness.py"):
        shutil.copyfile(os.path.join(".github", "scripts", name),
                        os.path.join(scripts_dir, name))


def run_lifecycle_select(select_script, tmproot, comments="ok", issue=SELECT_ISSUE,
                         pending="", view_fail="", summary=False, agg_pending="",
                         issue_state="open", only_pr="", batch="1", active="",
                         runs_fail="", active_status="", active_steps=""):
    """Runs the shipped select step. only_pr empty is a selecting run (its
    choice is the `dispatch-prs` output, read with _picked()); set, a
    per-PR run (`pr-number` and the rest). batch is the workflow's
    LIFECYCLE_REVIEW_BATCH_SIZE: 1 keeps the single-pick cases below
    exactly the choice they pinned before the fan-out."""
    repo = _make_select_repo(tmproot, issue=issue)
    _stage_select_trusted_copy(repo)
    bindir = os.path.join(tmproot, "select-bin")
    os.makedirs(bindir, exist_ok=True)
    with open(os.path.join(bindir, "gh"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(SELECT_GH_STUB)
    os.chmod(os.path.join(bindir, "gh"), 0o755)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    env = {"GH_TOKEN": "x", "BOT_LOGIN": "wing-commander-bot[bot]",
          "GITHUB_REPOSITORY": "example/example", "STUB_COMMENTS": comments,
          "STUB_PENDING": pending, "STUB_VIEW_FAIL": view_fail,
          "STUB_AGG_PENDING": agg_pending, "STUB_ISSUE_STATE": issue_state,
          "ONLY_PR": only_pr, "LIFECYCLE_REVIEW_BATCH_SIZE": batch,
          "ACTIONS_TOKEN": "x", "STUB_ACTIVE": active, "STUB_RUNS_FAIL": runs_fail,
          "STUB_ACTIVE_STATUS": active_status, "STUB_ACTIVE_STEPS": active_steps,
          "STUB_STATE": tempfile.mkdtemp(dir=tmproot),
          "PATH": bindir + os.pathsep + os.environ.get("PATH", "")}
    rc, out, outputs, step_summary = run_step(BASH, select_script, repo, env, runner_temp)
    if summary:
        return rc, out, outputs, step_summary
    return rc, out, outputs


def _picked(outputs):
    """A selecting run's choice: the PRs it hands to fan-out, or None when
    the step wrote no outputs (it failed)."""
    return outputs.get("dispatch-prs")


# #826: select's review_gate marker read. A candidate with no lifecycle
# issue number, or whose issue is gone (404/410), is skipped; any other
# failed read stops select with ::error:: and no decision output. PRs #3
# and #4 share the one candidate branch, so both are skipped together and
# "skipped" reads as an empty pr-number on a successful step.
SELECT_READ_CASES = (
    # (title, comments mode, spec-meta issue, expect success, text in output)
    ("no lifecycle issue number is skipped", "ok", None, True, None),
    ("a vanished lifecycle issue (404) is skipped", "gone", SELECT_ISSUE, True, "::warning::"),
    ("a 5xx on the comments read fails select", "down", SELECT_ISSUE, False, "::error::"),
)


def select_read_failures(select_script, tmproot, cases=SELECT_READ_CASES):
    failures = []
    for title, comments, issue, ok, text in cases:
        rc, out, outputs = run_lifecycle_select(select_script, tmproot,
                                                comments=comments, issue=issue)
        if ok:
            good = rc == 0 and _picked(outputs) == "" and outputs.get("pr-number") == ""
        else:
            good = rc != 0 and "pr-number" not in outputs and "dispatch-prs" not in outputs
        if text is not None and text not in out:
            good = False
        if not good:
            failures.append("lifecycle select #826 `{0}`: rc={1} dispatch-prs={2!r}: "
                            "{3}".format(title, rc, _picked(outputs),
                                         out.strip()[-400:]))
    return failures


def check_lifecycle_select_marker_read(select_script, tmproot):
    failures = select_read_failures(select_script, tmproot)
    if not failures:
        print("[ok] #826 lifecycle select: no issue number and a 404 skip the "
              "candidate; a 500 fails select with ::error:: and no output")
    return failures


SELECT_READ_MUTATIONS = (
    # (title, old, new, the case that must then fail)
    ("empty-issue guard removed", "    ''|*[!0-9]*) continue ;;\n", "",
     SELECT_READ_CASES[0]),
    ("404/410 no longer recognised", "grep -qE 'HTTP (404|410)'", "grep -qE 'HTTP (403)'",
     SELECT_READ_CASES[1]),
    ("every failure treated as gone", "grep -qE 'HTTP (404|410)'", "grep -qE 'HTTP'",
     SELECT_READ_CASES[2]),
)


def check_lifecycle_select_marker_read_mutations(select_script, tmproot):
    failures = []
    for title, old, new, case in SELECT_READ_MUTATIONS:
        if select_script.count(old) != 1:
            failures.append("lifecycle select #826 mutation {0!r}: expected one "
                            "{1!r} in the select step; update this harness.".format(title, old))
            continue
        got = select_read_failures(select_script.replace(old, new, 1), tmproot,
                                   cases=(case,))
        if not got:
            failures.append("mutation 'lifecycle select #826: {0}' was NOT caught".format(title))
        else:
            print("note: mutation 'lifecycle select #826: {0}' confirmed caught.".format(title))
    return failures


# #889: select asks lifecycle_readiness.py's select_prefilter() about each
# candidate, oldest first, and takes the first ready one. Before the fix it
# took the oldest and left readiness to stand the run down on it, so a
# younger green PR (#1177, #1184 behind #1173 on 2026-11-22) was never
# reviewed.
SELECT_READY_CASES = (
    # (title, pending, view_fail, expected pr-number, summary text)
    ("an older candidate with checks running falls through to a younger ready one",
     "3", "", "4", "PR #3 skipped -- not ready yet (checks_green unmet)"),
    # Spec 062 US1 scenario 4: with none ready, the oldest still goes to
    # readiness, which posts its unmet condition on the lifecycle issue.
    ("no ready candidate selects the oldest for readiness to report", "3 4", "", "3",
     "PR #3, the oldest not pending, goes to readiness to post its unmet condition"),
    ("a failed snapshot read skips that candidate only", "", "3", "4",
     "PR #3 skipped -- its checks and mergeability could not be read"),
    ("the oldest ready candidate still wins", "", "", "3", "selected PR(s) 3"),
    # Code review of #1233: a candidate whose lint aggregate has not
    # reported yet is pending -- skipped, never sent to readiness to be
    # stood down -- so the oldest NOT pending is the fallback, and with
    # every candidate pending nothing is selected.
    ("a pending lint aggregate is never stood down", "", "", "",
     "PR #3 skipped -- the lint aggregate has not reported yet", "3 4"),
    ("an older pending candidate leaves the fallback to a younger unready one", "4", "", "4",
     "PR #4, the oldest not pending, goes to readiness", "3"),
)


def select_ready_failures(select_script, tmproot, cases=SELECT_READY_CASES):
    failures = []
    for title, pending, view_fail, want, text, *agg in cases:
        rc, out, outputs, summary = run_lifecycle_select(
            select_script, tmproot, pending=pending, view_fail=view_fail, summary=True,
            agg_pending=agg[0] if agg else "")
        if rc != 0 or _picked(outputs) != want or text not in summary:
            failures.append("lifecycle select #889 `{0}`: rc={1} dispatch-prs={2!r} "
                            "(want {3!r}); summary: {4}".format(
                                title, rc, _picked(outputs), want,
                                summary.strip()[-400:] or out.strip()[-400:]))
            continue
        if not want:
            continue
        # The per-PR run fan-out dispatches for that choice selects the
        # same PR, at its own head, for readiness.
        rc, out, outputs = run_lifecycle_select(
            select_script, tmproot, pending=pending, view_fail="",
            agg_pending=agg[0] if agg else "", only_pr=want)
        if rc != 0 or outputs.get("pr-number") != want \
                or outputs.get("head-sha") != "valid000" + want \
                or outputs.get("dispatch-prs") != "":
            failures.append("lifecycle select #889 `{0}` per-PR run: rc={1} pr-number={2!r} "
                            "head-sha={3!r} dispatch-prs={4!r}".format(
                                title, rc, outputs.get("pr-number"),
                                outputs.get("head-sha"), outputs.get("dispatch-prs")))
    return failures


def check_lifecycle_select_readiness(select_script, tmproot):
    failures = select_ready_failures(select_script, tmproot)
    if not failures:
        print("[ok] #889 lifecycle select: an unready older candidate is skipped "
              "for a younger ready one; none ready selects the oldest for readiness")
    return failures


# The choice itself (readiness skip, oldest first, fallback, pending) is
# lifecycle_readiness.select_batch(), mutation-tested by Gate 107
# (verify-lifecycle-readiness.py --self-test). These mutate the step's own
# hand-off to and from it.
SELECT_READY_MUTATIONS = (
    # (title, old, new, the case that must then fail)
    ("the snapshot is never read (every candidate unreadable)",
     'snapshot="$(gh pr view "$number"', 'snapshot="$(false "$number"', SELECT_READY_CASES[0]),
    ("the fallback is dropped", "jq -r '.selected[]'",
     "jq -r 'if .fallback then empty else .selected[] end'", SELECT_READY_CASES[1]),
    ("a skip is not reported", "jq -r '.passed_over[] | ",
     "jq -r '.passed_over[] | select(false) | ", SELECT_READY_CASES[4]),
)


def check_lifecycle_select_readiness_mutations(select_script, tmproot):
    failures = []
    for title, old, new, case in SELECT_READY_MUTATIONS:
        if select_script.count(old) != 1:
            failures.append("lifecycle select #889 mutation {0!r}: expected one "
                            "{1!r} in the select step; update this harness.".format(title, old))
            continue
        if not select_ready_failures(select_script.replace(old, new, 1), tmproot,
                                     cases=(case,)):
            failures.append("mutation 'lifecycle select #889: {0}' was NOT caught".format(title))
        else:
            print("note: mutation 'lifecycle select #889: {0}' confirmed caught.".format(title))
    return failures


# #889 (code review of #1186): select skips a candidate whose lifecycle
# issue is closed, so an older closed lifecycle's PR is not the one picked
# (and stood down by readiness) on every run while younger ready PRs wait.
# A failed state read does not skip: readiness re-reads the state live.
# Every fixture PR shares issue #77, so "skipped" reads as an empty
# pr-number on a successful step.
SELECT_CLOSED_CASES = (
    # (title, issue state mode, expected pr-number, summary text)
    ("a closed lifecycle issue skips the candidate", "closed", "",
     "PR #3 skipped -- its lifecycle issue #77 is closed"),
    ("an unreadable issue state does not skip the candidate", "down", "3",
     "could not read lifecycle issue #77's state; not skipped"),
    ("an open lifecycle issue is selected", "open", "3", "selected PR(s) 3"),
)


def select_closed_failures(select_script, tmproot, cases=SELECT_CLOSED_CASES):
    failures = []
    for title, state, want, text in cases:
        rc, out, outputs, summary = run_lifecycle_select(
            select_script, tmproot, summary=True, issue_state=state)
        if rc != 0 or _picked(outputs) != want or text not in summary:
            failures.append("lifecycle select closed-issue `{0}`: rc={1} dispatch-prs={2!r} "
                            "(want {3!r}); summary: {4}".format(
                                title, rc, _picked(outputs), want,
                                summary.strip()[-400:] or out.strip()[-400:]))
    return failures


def check_lifecycle_select_closed_issue(select_script, tmproot):
    failures = select_closed_failures(select_script, tmproot)
    if not failures:
        print("[ok] #889 lifecycle select: a closed lifecycle issue skips the "
              "candidate; an unreadable state does not")
    return failures


SELECT_CLOSED_MUTATIONS = (
    # (title, old, new, the case that must then fail)
    ("closed-issue skip removed", "    closed|CLOSED)\n",
     "    never-matches)\n", SELECT_CLOSED_CASES[0]),
    ("an unreadable state skips the candidate",
     "    issue_state=\"\"\n", "    issue_state=\"\"; continue\n",
     SELECT_CLOSED_CASES[1]),
)


def check_lifecycle_select_closed_issue_mutations(select_script, tmproot):
    failures = []
    for title, old, new, case in SELECT_CLOSED_MUTATIONS:
        if select_script.count(old) != 1:
            failures.append("lifecycle select closed-issue mutation {0!r}: expected one "
                            "{1!r} in the select step; update this harness.".format(title, old))
            continue
        if not select_closed_failures(select_script.replace(old, new, 1), tmproot,
                                      cases=(case,)):
            failures.append("mutation 'lifecycle select closed-issue: {0}' was NOT caught".format(title))
        else:
            print("note: mutation 'lifecycle select closed-issue: {0}' confirmed caught.".format(title))
    return failures


def check_lifecycle_select_excludes_forks(select_script, tmproot):
    rc, out, outputs = run_lifecycle_select(select_script, tmproot, batch="3")
    if rc != 0:
        return ["lifecycle select: step exited {0}: {1}".format(rc, out)]
    failures = []
    if _picked(outputs) != "3 4":
        failures.append("lifecycle select: dispatch-prs={0!r}, expected '3 4' (the "
                        "cross-repo PR #1 and the non-default-base PR #2 must "
                        "both be skipped)".format(_picked(outputs)))
    rc, out, outputs = run_lifecycle_select(select_script, tmproot, only_pr="3")
    if rc != 0 or outputs.get("head-sha") != "valid0003":
        failures.append("lifecycle select: per-PR run for #3: rc={0} head-sha={1!r}, "
                        "expected 'valid0003'".format(rc, outputs.get("head-sha")))
    # A per-PR run named for a fork PR is held to the same guard.
    rc, out, outputs = run_lifecycle_select(select_script, tmproot, only_pr="1")
    if rc != 0 or outputs.get("pr-number") != "":
        failures.append("lifecycle select: a per-PR run for the cross-repo PR #1 "
                        "selected {0!r} (rc={1})".format(outputs.get("pr-number"), rc))
    if not failures:
        print("[ok] #T077 lifecycle select: cross-repo PR #1 and non-default-base "
              "PR #2 both skipped; same-repo/default-base PR #3 selected")
    return failures


def check_lifecycle_select_excludes_forks_mutation(select_script, tmproot):
    """The cross-repo guard removed: PR #1 (a fork) would then be selected
    instead of PR #3, proving this check exercises the real guard."""
    marker = '[ "$is_cross_repo" = "false" ] || continue\n'
    if select_script.count(marker) != 1:
        return ["lifecycle select mutation: expected one {0!r} in the select "
                "step; update this harness.".format(marker)]
    mutated = select_script.replace(marker, "", 1)
    rc, out, outputs = run_lifecycle_select(mutated, tmproot)
    if rc == 0 and _picked(outputs) == "3":
        return ["mutation 'lifecycle select cross-repo guard removed' was NOT caught"]
    print("note: mutation 'lifecycle select cross-repo guard removed' confirmed "
          "caught (rc={0}, dispatch-prs={1!r}).".format(rc, _picked(outputs)))
    return []


# Owner decision, 2026-12-04 (review 2 or 3 PRs per run): a selecting run
# hands up to LIFECYCLE_REVIEW_BATCH_SIZE PRs to fan-out, oldest first,
# skipping red ones and ones whose per-PR run is already queued or running;
# a per-PR run looks at its own PR only. PRs #1 and #2 are always excluded
# (fork, non-default base), so #3 and #4 are the candidates.
SELECT_BATCH_CASES = (
    # (title, run kwargs, expected dispatch-prs, expected pr-number, text in summary+log)
    ("a batch of 3 hands every ready candidate to fan-out, oldest first",
     {"batch": "3"}, "3 4", "", "selected PR(s) 3 4"),
    ("a red candidate is left out of the batch",
     {"batch": "3", "pending": "3"}, "4", "", "PR #3 skipped -- not ready yet"),
    ("a candidate whose per-PR run is active is left out",
     {"batch": "3", "active": "3"}, "4", "",
     "PR #3 skipped -- its per-PR run is already queued or running"),
    # An unknown count of rounds in flight could start a reviewer past the
    # batch size, so a failed runs read dispatches nothing (code review of
    # #1551); waiting only delays a review.
    ("a failed runs read dispatches nothing",
     {"batch": "3", "active": "3", "runs_fail": "1"}, "", "",
     "nothing is dispatched this run"),
    ("a per-PR run selects only its own PR",
     {"batch": "3", "only_pr": "4"}, "", "4", "selected PR #4"),
    ("a per-PR run ignores active runs (its own is one)",
     {"batch": "3", "only_pr": "3", "active": "3"}, "", "3", "selected PR #3"),
    # The batch size bounds the rounds in flight: an active per-PR run
    # takes a place, so a full batch dispatches nothing new and stands no
    # PR down, and a ready PR left over is named in the summary.
    ("an active per-PR run takes a place in the batch",
     {"batch": "1", "active": "3"}, "", "",
     "PR #4 skipped -- ready, but LIFECYCLE_REVIEW_BATCH_SIZE rounds are already in flight"),
    # A round queued behind its concurrency group lists as `pending`, not
    # in the newest 100 runs once selecting runs pile up: each status is
    # read on its own (code review of #1551).
    ("a round waiting on its concurrency group is active",
     {"batch": "3", "active": "3", "active_status": "pending"}, "4", "",
     "PR #3 skipped -- its per-PR run is already queued or running"),
    # A round released by its concurrency group moves pending -> queued
    # while select reads: here it is pending at the first two reads and
    # queued from the third (the `pending` read) on, so it is seen only if
    # `queued` is read again after `pending` (code review of #1551).
    ("a round that moves from pending to queued mid-read is active",
     {"batch": "3", "active": "3", "active_steps": "pending pending queued"}, "4", "",
     "PR #3 skipped -- its per-PR run is already queued or running"),
    # A round in flight for a PR that is no longer a candidate (#9 here:
    # its fold commit or marker filtered it out) still takes a place
    # (code review of #1551).
    ("a round in flight for a non-candidate takes a place in the batch",
     {"batch": "2", "active": "9"}, "3", "",
     "PR #4 skipped -- ready, but LIFECYCLE_REVIEW_BATCH_SIZE rounds are already in flight"),
)


def select_batch_failures(select_script, tmproot, cases=SELECT_BATCH_CASES):
    failures = []
    for title, kwargs, want_dispatch, want_pr, text in cases:
        rc, out, outputs, summary = run_lifecycle_select(
            select_script, tmproot, summary=True, **kwargs)
        if rc != 0 or _picked(outputs) != want_dispatch \
                or outputs.get("pr-number") != want_pr or text not in summary + out:
            failures.append("lifecycle select batch `{0}`: rc={1} dispatch-prs={2!r} "
                            "pr-number={3!r} (want {4!r}/{5!r}); summary: {6}".format(
                                title, rc, _picked(outputs), outputs.get("pr-number"),
                                want_dispatch, want_pr,
                                summary.strip()[-400:] or out.strip()[-400:]))
    return failures


def check_lifecycle_select_batch(select_script, tmproot):
    failures = select_batch_failures(select_script, tmproot)
    rc, out, outputs = run_lifecycle_select(select_script, tmproot, only_pr="3; true")
    if rc == 0 or "pr-number" in outputs:
        failures.append("lifecycle select batch: a non-numeric pr-number input was "
                        "not refused (rc={0})".format(rc))
    # A refused input is echoed on one line, so a newline in it cannot
    # start a workflow command of its own (code review of #1551).
    rc, out, outputs = run_lifecycle_select(select_script, tmproot,
                                            only_pr="3\n::warning::injected")
    if rc == 0 or any(ln.startswith("::warning::injected") for ln in out.splitlines()):
        failures.append("lifecycle select batch: a pr-number input with a newline was "
                        "not refused on one line (rc={0})".format(rc))
    # A leading zero names no PR (#07 is never #7, nor its concurrency
    # group or run title), so it is refused rather than quietly matching
    # nothing.
    rc, out, outputs = run_lifecycle_select(select_script, tmproot, only_pr="03")
    if rc == 0 or "pr-number" in outputs:
        failures.append("lifecycle select batch: a pr-number input with a leading "
                        "zero was not refused (rc={0})".format(rc))
    rc, out, outputs = run_lifecycle_select(select_script, tmproot, batch="4")
    if rc == 0 or "dispatch-prs" in outputs:
        failures.append("lifecycle select batch: a batch size over "
                        "lifecycle_readiness.MAX_BATCH_SIZE was not refused (rc={0})".format(rc))
    if not failures:
        print("[ok] lifecycle select batch: up to the batch size, oldest first, red and "
              "active PRs skipped; a per-PR run sees only its own PR")
    return failures


SELECT_BATCH_MUTATIONS = (
    # (title, old, new, the case that must then fail)
    ("the batch size is pinned to 1", "'') batch_size=\"$LIFECYCLE_REVIEW_BATCH_SIZE\" ;;",
     "'') batch_size=1 ;;", SELECT_BATCH_CASES[0]),
    ("the active-run skip removed", 'case "$active_prs" in *" $number "*) active=true ;; esac',
     "true", SELECT_BATCH_CASES[2]),
    ("the per-PR filter removed",
     '[ -z "$ONLY_PR" ] || [ "$number" = "$ONLY_PR" ] || continue\n', "",
     SELECT_BATCH_CASES[4]),
    ("a per-PR run checks active runs too", '\nif [ -z "$ONLY_PR" ]; then\n',
     '\nif true; then\n', SELECT_BATCH_CASES[5]),
)


def check_lifecycle_select_batch_mutations(select_script, tmproot):
    failures = []
    for title, old, new, case in SELECT_BATCH_MUTATIONS:
        if select_script.count(old) != 1:
            failures.append("lifecycle select batch mutation {0!r}: expected one "
                            "{1!r} in the select step; update this harness.".format(title, old))
            continue
        if not select_batch_failures(select_script.replace(old, new, 1), tmproot,
                                     cases=(case,)):
            failures.append("mutation 'lifecycle select batch: {0}' was NOT caught".format(title))
        else:
            print("note: mutation 'lifecycle select batch: {0}' confirmed caught.".format(title))
    return failures


# Owner decision, 2026-12-04: `fan-out` dispatches one per-PR run per PR
# select chose. One failed dispatch must not stop the rest, a non-numeric
# entry is refused without a dispatch, and the job fails after trying all.
LIFECYCLE_FANOUT_STEP = "Dispatch one review run per selected PR"
FANOUT_GH_STUB = """#!/usr/bin/env bash
echo "$*" >> "$STUB_LOG"
case "$*" in *"pr-number=$STUB_FAIL_PR"*) echo 'gh: HTTP 502' >&2; exit 1 ;; esac
exit 0
"""


def fanout_problems(fanout_script, tmproot):
    """Runs the shipped fan-out step on "3 x 4 5" with #4's dispatch
    failing; returns what went wrong."""
    work = tempfile.mkdtemp(dir=tmproot)
    bindir, runner_temp = os.path.join(work, "bin"), os.path.join(work, "temp")
    os.makedirs(bindir)
    os.makedirs(runner_temp)
    with open(os.path.join(bindir, "gh"), "w", encoding="utf-8") as fh:
        fh.write(FANOUT_GH_STUB)
    os.chmod(os.path.join(bindir, "gh"), 0o755)
    log = os.path.join(work, "gh.log")
    open(log, "w", encoding="utf-8").close()
    env = {"GH_TOKEN": "x", "DISPATCH_PRS": "3 x 4 5", "STUB_FAIL_PR": "4", "STUB_LOG": log,
           "GITHUB_REPOSITORY": "example/example", "GITHUB_REF_NAME": "main",
           "PATH": bindir + os.pathsep + os.environ.get("PATH", "")}
    rc, out, _outputs, summary = run_step(BASH, fanout_script, work, env, runner_temp)
    with open(log, encoding="utf-8") as fh:
        tried = re.findall(r"pr-number=(\S+)", fh.read())
    problems = []
    if tried != ["3", "4", "5"]:
        problems.append("dispatches tried {0!r}, want ['3', '4', '5']".format(tried))
    if rc == 0:
        problems.append("the step exited 0 after #4's dispatch failed")
    if "'x' is not a PR number" not in out:
        problems.append("the non-numeric entry was not refused by name")
    if "dispatched a review run for PR #5" not in summary:
        problems.append("PR #5's dispatch is missing from the summary")
    return problems


FANOUT_MUTATIONS = (
    ("a failed dispatch stops the rest", "failed=1\n  fi\ndone", "exit 1\n  fi\ndone"),
    ("a non-numeric entry is dispatched", "failed=1; continue ;;", "failed=1 ;;"),
    ("the job passes after a failed dispatch", 'exit "$failed"', "exit 0"),
)


def check_lifecycle_fanout(fanout_script, tmproot):
    failures = ["lifecycle fan-out: " + p for p in fanout_problems(fanout_script, tmproot)]
    for title, old, new in FANOUT_MUTATIONS:
        if fanout_script.count(old) != 1:
            failures.append("lifecycle fan-out mutation {0!r}: expected one {1!r} in "
                            "the step; update this harness.".format(title, old))
        elif not fanout_problems(fanout_script.replace(old, new, 1), tmproot):
            failures.append("mutation 'lifecycle fan-out: {0}' was NOT caught".format(title))
        else:
            print("note: mutation 'lifecycle fan-out: {0}' confirmed caught.".format(title))
    if not failures:
        print("[ok] lifecycle fan-out: every PR is tried, a non-numeric entry is refused, "
              "and a failed dispatch fails the job")
    return failures


# --- T079: `report`'s "Compose and post the round's outcome" step ---------
#
# FR-014/F8 (maintainer review 5355876805): review can succeed and parse
# cleanly while `disposition` itself then fails (e.g. a non-fast-forward
# push) -- DISPOSITION_OUTCOME is then empty, which must not fall through
# to the "findings" branch and claim a fold/file that never happened.

LIFECYCLE_OUTCOME_STEP = "Compose and post the round's outcome"
LIFECYCLE_STATUS_STEP = "Report a non-passing status on the reviewed head SHA"
# The status step's own `if:`, byte-compared: the harness below runs its
# `run:` only when this guard would have let the step run, so a changed
# guard is surfaced here rather than silently skipped.
LIFECYCLE_STATUS_IF = ("steps.outcome.outputs.result != '' && "
                       "steps.outcome.outputs.result != 'clean'")

STUB_GH_STATUS = r"""#!/usr/bin/env bash
if [ "$1" = "api" ]; then
  for arg in "$@"; do
    case "$arg" in
      state=*) printf '%s' "${arg#state=}" > "$STUB_STATE_FILE" ;;
    esac
  done
  exit 0
fi
exit 0
"""


def _lifecycle_outcome_env(body_file, **overrides):
    env = {"ISSUE": LIFECYCLE_ISSUE, "PR_NUMBER": LIFECYCLE_PR,
          "HEAD_SHA": LIFECYCLE_HEAD_SHA, "REVIEW_RESULT": "success",
          "PARSE_FAILED": "false", "IN_SCOPE_COUNT": "0",
          "OUT_OF_SCOPE_COUNT": "0", "ROUND": "3",
          "DISPOSITION_RESULT": "success", "DISPOSITION_OUTCOME": "clean",
          "FINDINGS_OPEN": "0", "FOLDED_FINGERPRINTS": "", "FILED_FINGERPRINTS": "",
          "COST_LINE": "", "GH_TOKEN": "x", "GITHUB_REPOSITORY": "example/example",
          "STUB_BODY_FILE": body_file}
    env.update(overrides)
    return env


def run_lifecycle_outcome(script, tmproot, **overrides):
    """lifecycle-review-gate.yml's "Compose and post the round's outcome"
    step alone, capturing the `--body` a stub `gh issue comment` was
    called with (STUB_GH_ANNOUNCE's shape -- the same stub, a different
    step)."""
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    try:
        bindir = os.path.join(workdir, "stub-bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB_GH_ANNOUNCE)
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        # Staged even for scenarios that never reach the marker-write branch:
        # a mutated script (or a future scenario) may take the "findings"
        # path, which imports this from the trusted copy (T074/T073).
        scripts_dir = os.path.join(workdir, ".wc-pristine-repo", ".github", "scripts")
        os.makedirs(scripts_dir, exist_ok=True)
        for name in ("wc_lifecycle_review_marker.py", "board_item_marker.py"):
            shutil.copyfile(os.path.join(".github", "scripts", name),
                            os.path.join(scripts_dir, name))
        body_file = os.path.join(workdir, "posted-body.md")
        open(body_file, "w").close()
        env = _lifecycle_outcome_env(body_file, **overrides)
        env["PATH"] = bindir + os.pathsep + os.environ["PATH"]
        rc, out, outputs, _ = run_step(BASH, script, workdir, env, runner_temp)
        with open(body_file, encoding="utf-8") as fh:
            body = fh.read()
        return rc, body, outputs, out
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


def run_lifecycle_status(script, tmproot, result):
    """lifecycle-review-gate.yml's "Report a non-passing status on the
    reviewed head SHA" step alone, capturing the `state=` a stub `gh api`
    was called with ("" when the step never posted one)."""
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    try:
        bindir = os.path.join(workdir, "stub-bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB_GH_STATUS)
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        state_file = os.path.join(workdir, "posted-state")
        open(state_file, "w").close()
        env = {"GH_TOKEN": "x", "GITHUB_REPOSITORY": "example/example",
               "HEAD_SHA": LIFECYCLE_HEAD_SHA, "RESULT": result, "ROUND": "3",
               "FINDINGS_OPEN": "", "STUB_STATE_FILE": state_file,
               "PATH": bindir + os.pathsep + os.environ["PATH"]}
        rc, out, _, _ = run_step(BASH, script, workdir, env, runner_temp)
        with open(state_file, encoding="utf-8") as fh:
            return rc, fh.read(), out
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(runner_temp, ignore_errors=True)


def check_lifecycle_disposition_failed_reports_error(outcome_script, tmproot,
                                                     status_script):
    rc, body, outputs, out = run_lifecycle_outcome(
        outcome_script, tmproot, DISPOSITION_RESULT="failure",
        DISPOSITION_OUTCOME="")
    failures = []
    if rc != 0:
        return ["lifecycle disposition-failed: step exited {0}: {1}".format(rc, out)]
    if outputs.get("result") != "failed":
        failures.append("lifecycle disposition-failed: result={0!r}, expected "
                        "'failed'".format(outputs.get("result")))
    # The actual claim phrasing the "findings" branch's own detail text
    # uses -- not a bare "folded"/"filed" substring, which the CORRECT
    # "Nothing was folded or filed" negation also contains.
    for claim in ("were folded into tasks.md", "were filed as their own",
                  "finding(s) were posted on PR"):
        if claim in body:
            failures.append("lifecycle disposition-failed: posted body claims "
                            "{0!r} despite disposition never having reached an "
                            "outcome: {1!r}".format(claim, body))
    # F8: the round's `failed` result must reach the PR itself as a
    # state=error commit status (the gate failed to reach a verdict), never
    # silence and never state=failure (the review's own verdict on the
    # code) -- contracts/review-and-findings.md "Clean vs. not-clean".
    result = outputs.get("result") or ""
    rc, state, out = run_lifecycle_status(status_script, tmproot, result)
    if rc != 0:
        failures.append("lifecycle disposition-failed: status step exited "
                        "{0}: {1}".format(rc, out))
    elif state != "error":
        failures.append("lifecycle disposition-failed: status step posted "
                        "state={0!r}, expected 'error'".format(state))
    if not failures:
        print("[ok] #T079 lifecycle disposition-failed: result='failed', "
              "posted body makes no fold/file claim, state=error posted")
    return failures


def check_lifecycle_disposition_failed_status_mutation(status_script, tmproot):
    """The status step's catch-all `state=error` arm rewritten to
    `state=failure`: a gate that never reached a verdict would then be
    reported as the review's verdict on the code."""
    marker = "state=error\n"
    if status_script.count(marker) != 1:
        return ["lifecycle status mutation: expected one {0!r} in the status "
                "step; update this harness.".format(marker)]
    mutated = status_script.replace(marker, "state=failure\n", 1)
    rc, state, out = run_lifecycle_status(mutated, tmproot, "failed")
    if rc != 0:
        return ["lifecycle status mutation: step exited {0} instead of "
                "demonstrating the regression: {1}".format(rc, out)]
    if state == "error":
        return ["mutation 'lifecycle failed round posts state=failure' was NOT "
                "caught (state={0!r})".format(state)]
    print("note: mutation 'lifecycle failed round posts state=failure' "
          "confirmed caught (state={0!r}).".format(state))
    return []


def check_lifecycle_disposition_failed_mutation(outcome_script, tmproot):
    """The DISPOSITION_RESULT check removed: an empty DISPOSITION_OUTCOME
    would then fall through to the "findings" branch and claim a fold/file
    that never happened."""
    marker = 'elif [ "$DISPOSITION_RESULT" != "success" ]; then\n'
    if outcome_script.count(marker) != 1:
        return ["lifecycle disposition-failed mutation: expected one {0!r} in "
                "the outcome step; update this harness.".format(marker)]
    mutated = outcome_script.replace(marker, 'elif false; then\n', 1)
    rc, body, outputs, out = run_lifecycle_outcome(
        mutated, tmproot, DISPOSITION_RESULT="failure", DISPOSITION_OUTCOME="")
    if rc != 0:
        return ["lifecycle disposition-failed mutation: step exited {0} instead "
                "of demonstrating the regression: {1}".format(rc, out)]
    if outputs.get("result") != "findings":
        return ["mutation 'lifecycle disposition-failed check removed' was NOT "
                "caught (got result={0!r}, expected the regression's own "
                "'findings')".format(outputs.get("result"))]
    print("note: mutation 'lifecycle disposition-failed check removed' confirmed "
          "caught (result={0!r}, posted body wrongly claims a fold: {1}).".format(
              outputs.get("result"), "folded" in body))
    return []


def main():
    global BASH
    use_utf8_stdout()
    BASH = resolve_bash()
    if not os.path.isfile(WORKFLOW):
        sys.exit(f"::error::run this from the repository root; {WORKFLOW} not found.")

    extract_step = find_step(WORKFLOW, EXTRACT_STEP)
    round_step = find_step(WORKFLOW, ROUND_STEP)
    compose_step = find_step(WORKFLOW, COMPOSE_STEP)
    for step_name, step in ((EXTRACT_STEP, extract_step),
                            (ROUND_STEP, round_step),
                            (COMPOSE_STEP, compose_step)):
        if step is None:
            sys.exit(f"::error file={WORKFLOW}::step {step_name!r} not found.")
        if "${{" in str(step["run"]):
            sys.exit(f"::error file={WORKFLOW}::step {step_name!r}'s run: "
                     f"block contains a ${{{{ }}}} expression this harness "
                     f"does not resolve.")

    extract_script = str(extract_step["run"])
    round_script = str(round_step["run"])
    compose_script = str(compose_step["run"])

    fence_scripts = {"compose": compose_script}
    for key, step_name in (("oos", OOS_STEP), ("budget", BUDGET_STEP),
                           ("fixer_gate", FIXER_GATE_STEP),
                           ("fixup_gate", FIXUP_GATE_STEP),
                           ("no_change", NO_CHANGE_STEP)):
        step = find_step(WORKFLOW, step_name)
        if step is None:
            sys.exit(f"::error file={WORKFLOW}::step {step_name!r} not found.")
        if "${{" in str(step["run"]):
            sys.exit(f"::error file={WORKFLOW}::step {step_name!r}'s run: "
                     f"block contains a ${{{{ }}}} expression this harness "
                     f"does not resolve.")
        fence_scripts[key] = str(step["run"])
    file_script = str(find_step(DURABLE_ISSUE_ACTION, DURABLE_ISSUE_STEP)["run"])
    ensure_jq()

    if not os.path.isfile(LIFECYCLE_WORKFLOW):
        sys.exit(f"::error::run this from the repository root; {LIFECYCLE_WORKFLOW} not found.")
    lifecycle_extract_step = find_step(LIFECYCLE_WORKFLOW, LIFECYCLE_EXTRACT_STEP)
    lifecycle_compose_step = find_step(LIFECYCLE_WORKFLOW, COMPOSE_STEP)
    if lifecycle_compose_step is None:
        sys.exit(f"::error file={LIFECYCLE_WORKFLOW}::step {COMPOSE_STEP!r} not found.")
    lifecycle_partition_step = find_step(LIFECYCLE_WORKFLOW, LIFECYCLE_PARTITION_STEP)
    lifecycle_merge_step = find_step(LIFECYCLE_WORKFLOW, LIFECYCLE_MERGE_STEP)
    lifecycle_announce_step = find_step(LIFECYCLE_WORKFLOW, LIFECYCLE_ANNOUNCE_STEP)
    lifecycle_select_step = find_step(LIFECYCLE_WORKFLOW, LIFECYCLE_SELECT_STEP)
    lifecycle_outcome_step = find_step(LIFECYCLE_WORKFLOW, LIFECYCLE_OUTCOME_STEP)
    lifecycle_status_step = find_step(LIFECYCLE_WORKFLOW, LIFECYCLE_STATUS_STEP)
    for step_name, step in ((LIFECYCLE_EXTRACT_STEP, lifecycle_extract_step),
                            (LIFECYCLE_PARTITION_STEP, lifecycle_partition_step),
                            (LIFECYCLE_MERGE_STEP, lifecycle_merge_step),
                            (LIFECYCLE_ANNOUNCE_STEP, lifecycle_announce_step),
                            (LIFECYCLE_SELECT_STEP, lifecycle_select_step),
                            (LIFECYCLE_OUTCOME_STEP, lifecycle_outcome_step),
                            (LIFECYCLE_STATUS_STEP, lifecycle_status_step)):
        if step is None:
            sys.exit(f"::error file={LIFECYCLE_WORKFLOW}::step {step_name!r} not found.")
        if "${{" in str(step["run"]):
            sys.exit(f"::error file={LIFECYCLE_WORKFLOW}::step {step_name!r}'s run: "
                     f"block contains a ${{{{ }}}} expression this harness "
                     f"does not resolve.")
    lifecycle_extract_script = str(lifecycle_extract_step["run"])
    spec_extract_step = find_step(SPEC_REVIEW_WORKFLOW, SPEC_REVIEW_EXTRACT_STEP)
    if "${{" in str(spec_extract_step["run"]):
        sys.exit(f"::error file={SPEC_REVIEW_WORKFLOW}::step {SPEC_REVIEW_EXTRACT_STEP!r}'s "
                 f"run: block contains a ${{{{ }}}} expression this harness does not resolve.")
    spec_extract_script = str(spec_extract_step["run"])
    lifecycle_partition_script = str(lifecycle_partition_step["run"])
    lifecycle_merge_script = str(lifecycle_merge_step["run"])
    lifecycle_announce_script = str(lifecycle_announce_step["run"])
    lifecycle_select_script = str(lifecycle_select_step["run"])
    lifecycle_outcome_script = str(lifecycle_outcome_step["run"])
    lifecycle_status_script = str(lifecycle_status_step["run"])
    if str(lifecycle_status_step.get("if") or "") != LIFECYCLE_STATUS_IF:
        sys.exit(f"::error file={LIFECYCLE_WORKFLOW}::step {LIFECYCLE_STATUS_STEP!r}'s "
                 f"if: is no longer {LIFECYCLE_STATUS_IF!r}; update this harness.")

    tmproot = tempfile.mkdtemp()
    try:
        failures = check_scenarios(extract_script, round_script, compose_script, tmproot)
        failures += check_round_alone(round_script, tmproot)
        failures += check_mutations(extract_script, round_script, compose_script, tmproot)
        failures += check_fences(fence_scripts, tmproot)
        failures += check_review_body_cap(compose_script, tmproot)
        failures += check_review_body_cap_mutation(compose_script, tmproot)
        tail_scripts = [
            ("board-loop compose", compose_script, "board-review",
             {"ISSUE_NUMBER": "1", "ROUND": "2"}),
            ("lifecycle-review-gate compose", str(lifecycle_compose_step["run"]),
             "lifecycle-review", {"ISSUE": LIFECYCLE_ISSUE, "ROUND": "3"})]
        failures += check_review_body_cap_with_tail(tail_scripts, tmproot)
        failures += check_review_body_cap_with_tail_mutation(tail_scripts, tmproot)
        failures += check_583(extract_script, round_script, compose_script,
                              fence_scripts["oos"], file_script, tmproot)
        failures += check_lifecycle_extract(lifecycle_extract_script, tmproot)
        failures += check_lifecycle_extract_approval(lifecycle_extract_script, tmproot)
        failures += check_title_clip(extract_script, round_script, compose_script,
                                     lifecycle_extract_script, spec_extract_script, tmproot)
        failures += check_lifecycle_extract_mutation(lifecycle_extract_script, tmproot)
        failures += check_lifecycle_budget_exhaustion(lifecycle_partition_script, tmproot)
        failures += check_lifecycle_budget_exhaustion_mutation(lifecycle_partition_script, tmproot)
        failures += check_lifecycle_merge_classification(lifecycle_merge_script, tmproot)
        failures += check_lifecycle_merge_classification_mutation(lifecycle_merge_script, tmproot)
        failures += check_lifecycle_preconditions_wiring()
        failures += check_lifecycle_announce(lifecycle_announce_script, tmproot)
        failures += check_lifecycle_announce_mutation(lifecycle_announce_script, tmproot)
        failures += check_lifecycle_announce_marker_mutation(lifecycle_announce_script, tmproot)
        failures += check_lifecycle_select_excludes_forks(lifecycle_select_script, tmproot)
        failures += check_lifecycle_select_excludes_forks_mutation(lifecycle_select_script, tmproot)
        failures += check_lifecycle_select_marker_read(lifecycle_select_script, tmproot)
        failures += check_lifecycle_select_marker_read_mutations(lifecycle_select_script, tmproot)
        failures += check_lifecycle_select_readiness(lifecycle_select_script, tmproot)
        failures += check_lifecycle_select_readiness_mutations(lifecycle_select_script, tmproot)
        failures += check_lifecycle_select_closed_issue(lifecycle_select_script, tmproot)
        failures += check_lifecycle_select_closed_issue_mutations(lifecycle_select_script, tmproot)
        failures += check_lifecycle_select_batch(lifecycle_select_script, tmproot)
        failures += check_lifecycle_select_batch_mutations(lifecycle_select_script, tmproot)
        failures += check_lifecycle_fanout(
            str(find_step(LIFECYCLE_WORKFLOW, LIFECYCLE_FANOUT_STEP)["run"]), tmproot)
        failures += check_lifecycle_disposition_failed_reports_error(
            lifecycle_outcome_script, tmproot, lifecycle_status_script)
        failures += check_lifecycle_disposition_failed_status_mutation(
            lifecycle_status_script, tmproot)
        failures += check_lifecycle_disposition_failed_mutation(lifecycle_outcome_script, tmproot)
    finally:
        shutil.rmtree(tmproot, ignore_errors=True)

    for f in failures:
        print(f"::error::Gate 95: {f}")
    if failures:
        print(f"Gate 95: {len(failures)} failure(s).")
        return 1
    print(f"Gate 95: {len(SCENARIOS)} pipeline scenario(s), "
          f"{len(ROUND_ALONE_SCENARIOS)} round-alone scenario(s), and "
          f"{len(MUTATIONS)} mutation(s) confirmed the reviewer's "
          f"fail-closed wiring (extract -> round outcome -> review body) "
          f"is real and would catch each of its three failure modes "
          f"reverting; the #580 fence and review-body cap checks, the #583 "
          f"output, filing-path and marker checks, and their mutations "
          f"passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
