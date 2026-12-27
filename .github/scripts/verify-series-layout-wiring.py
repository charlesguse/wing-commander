#!/usr/bin/env python3
"""Gate: the series spec layout is wired consistently (specs/137-spec-off-main).

Checks, each against checked-in workflow text:
  1. wing-commander-3-plan.yml's `if:` accepts a merged draft PR whose base is
     `main` OR starts with `spec/` (FR-002), and still requires the draft head
     prefix.
  2. intake.yml's `spec-layout` input defaults to `main` and the draft PR base
     follows the layout (FR-001, FR-012); intake records `layout`/`spec_branch`.
  3. Only the intake wrapper reads WING_COMMANDER_SPEC_LAYOUT (FR-011).
Each check is also run against a mutated copy (a self-test) so it can fail.
Usage: python3 .github/scripts/verify-series-layout-wiring.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WF = os.path.join(ROOT, ".github", "workflows")


def read(name):
    with open(os.path.join(WF, name), encoding="utf-8") as f:
        return f.read()


def check_plan_wrapper(text):
    m = re.search(r"\n    if: >-\n(.*?)\n    permissions:", text, re.S)
    if not m:
        return ["wing-commander-3-plan.yml: no plan job `if:` found"]
    cond = m.group(1)
    bad = []
    if "base.ref == 'main'" not in cond:
        bad.append("plan wrapper `if:` no longer accepts base main")
    if "startsWith(github.event.pull_request.base.ref, vars.WING_COMMANDER_SPEC_PREFIX || 'spec/')" not in cond:
        bad.append("plan wrapper `if:` does not accept a base under the configured spec prefix")
    if "WING_COMMANDER_SPEC_DRAFT_PREFIX" not in cond:
        bad.append("plan wrapper `if:` lost the draft head-prefix guard")
    return bad


def check_intake(text):
    bad = []
    m = re.search(r"\n      spec-layout:\n.*?default: (\S+)\n", text, re.S)
    if not m or m.group(1) != "main":
        bad.append("intake.yml spec-layout input must default to main")
    # Round-4 review of #1557: the layout is lowercased and checked once,
    # early; every later reader uses that result, never the raw input.
    if "- name: Normalise the spec layout" not in text or "tr '[:upper:]' '[:lower:]'" not in text:
        bad.append("intake.yml does not normalise the spec layout once, early")
    if re.search(r"inputs\.spec-layout\s*==", text) or \
            re.search(r"(?<![A-Z_])LAYOUT: \$\{\{ inputs\.spec-layout", text):
        bad.append("intake.yml reads the raw spec-layout input after normalising it")
    if ("gh pr create --base ${{ steps.layout.outputs.layout == 'series' && "
            "format('{0}<NNN-slug>', inputs.spec-prefix)") not in text:
        bad.append("intake.yml draft PR base does not follow spec-layout and the spec prefix")
    if '"layout": "series"' not in text or '"spec_branch": "{0}<NNN-slug>"' not in text:
        bad.append("intake.yml does not record layout/spec_branch for series")
    # Round-4 review of #1557: the feature branch follows the configured
    # spec prefix everywhere intake names it.
    if "'spec/<NNN-slug>" in text or "from spec/<NNN-slug>" in text or 'feature="spec/' in text:
        bad.append("intake.yml hardcodes the spec/ prefix for the series feature branch")
    return bad


def check_stage_pr_bases(plan_text, tasks_text, finalize_text):
    """FR-010: only the final PR has base main; plan/tasks PRs base on the feature branch."""
    bad = []
    for name, text in (("plan.yml", plan_text), ("tasks.yml", tasks_text)):
        bases = re.findall(r"gh pr create --base (.*?) \\?\n", text)
        if not bases:
            bad.append(f"{name}: no `gh pr create --base` found")
        for b in bases:
            if "inputs.spec-prefix" not in b:
                bad.append(f"{name}: stage PR base {b} is not the feature branch")
    if 'gh pr create --base "$DB" --head "${SPEC_PREFIX}$SLUG"' not in finalize_text:
        bad.append("finalize.yml: final PR is no longer feature branch -> default branch")
    return bad


def check_legacy_path(plan_text):
    """FR-011/FR-013: plan reads layout from spec-meta; a missing layout is
    main, an unrecognised one stops plan; a dispatch re-run with no
    pr-number resolves the merged draft PR from GitHub to record the
    approval point (round-4 review of #1557)."""
    bad = []
    if "id: layout" not in plan_text or "layout=series" not in plan_text:
        bad.append("plan.yml does not read the recorded layout from spec-meta.json")
    if 'echo "layout=main" >> "$GITHUB_OUTPUT"' not in plan_text:
        bad.append("plan.yml no longer defaults a lifecycle with no layout to main")
    if "steps.meta.outputs.layout == 'series'" not in plan_text:
        bad.append("plan.yml approval-point record is not gated on layout == series")
    if 'if [ "$LAYOUT" = "invalid" ]; then' not in plan_text:
        bad.append("plan.yml reads an unrecognised layout as main")
    if "mode: find-pr" not in plan_text or \
            "pr: ${{ inputs.pr-number || steps.find-draft.outputs.result }}" not in plan_text:
        bad.append("plan.yml records no approval point on a re-run without a pr-number")
    return bad


def check_var_readers(files):
    bad = []
    for name, text in files.items():
        if name != "wing-commander-1-intake.yml" and "WING_COMMANDER_SPEC_LAYOUT" in text:
            # Comments naming the variable are fine; a read is `vars.`.
            if "vars.WING_COMMANDER_SPEC_LAYOUT" in text:
                bad.append(f"{name} reads vars.WING_COMMANDER_SPEC_LAYOUT; only the intake wrapper may")
    return bad


def check_cleanup_and_listing(cleanup_text, intake_text, board_text):
    """FR-015/016/017/018: number scan, board listing, both cleanup cases."""
    bad = []
    # intake_text is project-name.sh, the one home of the number scan.
    if 'sp="${SPEC_PREFIX:-}"' not in intake_text:
        bad.append("project-name.sh number allocation no longer counts spec/NNN-* branches")
    if "unbuilt_specs" not in board_text:
        bad.append("wc_board_status.py lost the approved-unbuilt-specs listing")
    if 'BASE_REF" = "${SPEC_PREFIX}${HEAD_REF#' not in cleanup_text:
        bad.append("cleanup.yml draft rejection does not accept a spec/ base")
    if "Delete series feature branch and report" not in cleanup_text:
        bad.append("cleanup.yml no longer deletes the series feature branch on rejection")
    if '[ "$ahead" -gt 0 ]' not in cleanup_text or "compare/${DB}...${feature}" not in cleanup_text:
        bad.append("cleanup.yml deletes the series feature branch without checking it holds nothing")
    if ".abandoned = true" not in cleanup_text:
        bad.append("cleanup.yml no longer marks an unmerged series feature branch abandoned")
    return bad


def check_e2e_schedule(text):
    """FR-020: layout (index % 2) and runner mode ((index / 2) % 2), over the
    count of verifications that ran, cover all four combinations in four
    runs; a paused container leg is reported."""
    bad = []
    if "verified_index % 2" not in text or "layout=series" not in text:
        bad.append("auto-release.yml no longer derives the spec layout from the verification index")
    if "(verified_index / 2) % 2" not in text:
        bad.append("auto-release.yml lost the verification-index runner-mode alternation")
    # Round-4 review of #1557: the index is carried forward from the
    # previous verification's own recorded index, never a count of the
    # retained run history (which stops growing once retention is full).
    if 'name: "Verification index ${{ steps.mode.outputs.index }}"' not in text \
            or "verified_index=$(( prev + 1 ))" not in text:
        bad.append("auto-release.yml does not carry the verification index forward from the previous verification")
    if "verified_index=$(( verified_index + 1 ))" in text:
        bad.append("auto-release.yml counts the retained run history for the verification index")
    if "days_since_epoch" in text or "/ 86400 / 2" in text:
        bad.append("auto-release.yml derives the schedule from calendar days again")
    if "four-combination" not in text:
        bad.append("auto-release.yml does not report the dropped four-combination obligation when paused")
    # The derived layout must reach the test repository's lifecycle and
    # the verdict, not only the step summary.
    if "LAYOUT: ${{ needs.detect.outputs.layout }}" not in text:
        bad.append("auto-release.yml scaffold step does not read detect's layout output")
    if "s/vars\\.WING_COMMANDER_SPEC_LAYOUT || 'main'/'${LAYOUT}'/" not in text:
        bad.append("auto-release.yml scaffold does not set the intake wrapper's spec layout to this turn's layout")
    if "WC_E2E_LAYOUT: ${{ needs.detect.outputs.layout }}" not in text:
        bad.append("auto-release.yml verify-e2e does not pass the layout to the verdict helper")
    seen = {(i % 2, (i // 2) % 2) for i in range(4)}
    if len(seen) != 4:
        bad.append("the mode/layout formulas do not cover four combinations in four runs")
    if any(len({i % 2, (i + 1) % 2}) != 2 for i in range(4)):
        bad.append("layout does not cover both values in two consecutive runs")
    return bad


# --------------------------------------------------------------------------
# Behaviour checks added by the round-4 review of #1557.
# --------------------------------------------------------------------------
CLEANUP_STEP = "Delete series feature branch and report"
STUB_CLEANUP = r'''#!/usr/bin/env bash
echo "$(basename "$0") $*" >> "$STUB_LOG"
case "$(basename "$0") $*" in
  "gh api repos/"*"/compare/"*)
    [ -n "${STUB_AHEAD_FAIL:-}" ] && exit 1
    echo "$STUB_AHEAD"; exit 0 ;;
  "gh issue comment"*) exit 0 ;;
  "git push origin --delete"*) exit 0 ;;
esac
echo "unexpected: $*" >&2
exit 1
'''


def cleanup_deletes(script, ahead):
    """Run the cleanup step; True when it deleted the feature branch."""
    import tempfile
    from wc_shell_harness import resolve_bash, run_step
    with tempfile.TemporaryDirectory() as root:
        bindir = os.path.join(root, "bin")
        os.makedirs(bindir)
        for name in ("gh", "git"):
            with open(os.path.join(bindir, name), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(STUB_CLEANUP)
            os.chmod(os.path.join(bindir, name), 0o755)
        log = os.path.join(root, "log")
        open(log, "w").close()
        env = {"SLUG": "137-x", "SPEC_PREFIX": "spec/", "BASE_REF": "spec/137-x", "DB": "main",
               "ISSUE": "5", "GITHUB_REPOSITORY": "o/r", "STUB_LOG": log,
               "STUB_AHEAD": "" if ahead is None else str(ahead),
               "STUB_AHEAD_FAIL": "1" if ahead is None else "",
               "PATH": bindir + os.pathsep + os.environ["PATH"]}
        rt = os.path.join(root, "rt")
        os.makedirs(rt)
        rc, out, _o, _s = run_step(resolve_bash(), script, root, env, rt, path_prepend=bindir)
        if rc != 0:
            raise RuntimeError("cleanup step exited {0}: {1}".format(rc, out))
        with open(log, encoding="utf-8") as fh:
            return "git push origin --delete spec/137-x" in fh.read()


def check_cleanup_behaviour(script):
    """FR-017/FR-018: an untouched feature branch goes with its rejected
    draft; one carrying any commit (an approved spec) or one whose
    comparison cannot be read is kept."""
    bad = []
    if not cleanup_deletes(script, 0):
        bad.append("cleanup.yml keeps an empty series feature branch after its draft is rejected")
    if cleanup_deletes(script, 3):
        bad.append("cleanup.yml deletes a series feature branch that holds an approved spec")
    if cleanup_deletes(script, None):
        bad.append("cleanup.yml deletes a series feature branch whose comparison was unreadable")
    return bad


def check_board_status_rows(board_mod):
    """FR-016/FR-018: the listing's status is `active` or `abandoned`, from
    the lifecycle issue's own state; never the branch's stage or a stale
    abandoned flag."""
    import base64
    import json

    def fake(issue_state, meta):
        def gh_json(path, absent_on_404=False):
            if "/git/matching-refs/" in path:
                return [{"ref": "refs/heads/spec/137-x"}]
            if "/contents/" in path:
                return {"content": base64.b64encode(json.dumps(meta).encode()).decode()}
            if "/pulls?" in path:
                return []
            if "/issues/" in path:
                return {"state": issue_state}
            raise AssertionError(path)
        return gh_json

    bad = []
    base = {"issue": 9, "stage": "implement", "approval": {"merged_at": "2026-01-01T00:00:00Z"}}
    for state, meta, want in (("open", dict(base, abandoned=True), "active"),
                              ("open", base, "active"),
                              ("closed", base, "abandoned")):
        rows = board_mod.unbuilt_specs_snapshot("o/r", gh_json=fake(state, meta))
        got = rows[0]["status"] if rows else None
        if got != want:
            bad.append("wc_board_status: issue {0}, meta {1}: status {2!r}, expected {3!r}".format(
                state, sorted(meta), got, want))
    return bad


def check_review_gate(text, shared_text, shared_review=None):
    """FR-008/FR-009: every lifecycle review round runs the approval-point
    check, and its finding (or its failure) reaches the round. Since spec
    151 (FR-014) the round is the shared reviewer's `final` round: the gate
    dispatches it, the reviewer's prepare runs the check (final-prepare,
    wc_shared_review.approval_view), and code adds the finding, which a
    failed or unreadable check leaves open."""
    bad = []
    if "workflow-file: wing-commander-shared-pr-reviewer.yml" not in text:
        bad.append("lifecycle-review-gate.yml does not run the approval-point check each round "
                   "(it does not dispatch the shared reviewer's final round)")
    if "wc_shared_review.py final-prepare" not in shared_text:
        bad.append("shared-pr-reviewer.yml does not run the approval-point check in a final round's prepare")
    if shared_review is None:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import wc_shared_review as shared_review
    added = shared_review.apply_approval_point([], {"ok": False, "detail": "approval point unreadable"}, 1)
    if not any(f.get("id") == shared_review.APPROVAL_POINT_ID and f.get("status") == "upheld"
               and f.get("in_scope") is True for f in added):
        bad.append("wc_shared_review does not fail closed when the approval-point check did not pass")
    return bad


def behaviour_failures(files):
    import importlib
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from wc_shell_harness import find_step
    bad = []
    script = str(find_step(os.path.join(WF, "cleanup.yml"), CLEANUP_STEP)["run"])
    bad += check_cleanup_behaviour(script)
    mutant = script.replace('elif [ "$ahead" -gt 0 ]; then', 'elif false; then')
    if mutant == script or not check_cleanup_behaviour(mutant):
        bad.append("self-test: check_cleanup_behaviour did not fail on a mutated step")
    board = importlib.import_module("wc_board_status")
    bad += check_board_status_rows(board)
    gate, shared = files["lifecycle-review-gate.yml"], files["shared-pr-reviewer.yml"]
    bad += check_review_gate(gate, shared)
    if not check_review_gate(gate.replace("workflow-file: wing-commander-shared-pr-reviewer.yml",
                                          "workflow-file: x.yml"), shared):
        bad.append("self-test: check_review_gate did not fail on a mutated input")
    if not check_review_gate(gate, shared.replace("wc_shared_review.py final-prepare", "wc_shared_review.py x")):
        bad.append("self-test: check_review_gate did not fail on a mutated shared reviewer")
    return bad


def main():
    plan = read("wing-commander-3-plan.yml")
    intake = read("intake.yml")
    files = {n: read(n) for n in sorted(os.listdir(WF)) if n.endswith(".yml")}
    bad = check_plan_wrapper(plan) + check_intake(intake) + check_var_readers(files)
    bad += check_stage_pr_bases(files["plan.yml"], files["tasks.yml"], files["finalize.yml"])
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "wc_board_status.py")) as f:
        board = f.read()
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "actions",
                           "_shared", "project-name.sh")) as f:
        pname = f.read()
    bad += check_e2e_schedule(files["auto-release.yml"])
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "actions",
                           "_shared", "auto-release-verdict.sh")) as f:
        verdict_sh = f.read()
    if 'layout="${WC_E2E_LAYOUT:-}"' not in verdict_sh or "{layout:$layout}" not in verdict_sh:
        bad.append("auto-release-verdict.sh no longer records WC_E2E_LAYOUT as the verdict's layout")
    for m in (files["auto-release.yml"].replace("verified_index % 2", "x"),
              files["auto-release.yml"].replace("four-combination", "x"),
              files["auto-release.yml"].replace("s/vars\\.WING_COMMANDER_SPEC_LAYOUT", "s/x"),
              files["auto-release.yml"].replace("WC_E2E_LAYOUT: ", "X: "),
              files["auto-release.yml"].replace("verified_index=$(( prev + 1 ))",
                                                "verified_index=$(( verified_index + 1 ))")):
        if not check_e2e_schedule(m):
            bad.append("self-test: check_e2e_schedule did not fail on a mutated input")
    bad += check_cleanup_and_listing(files["cleanup.yml"], pname, board)
    for m in ((files["cleanup.yml"].replace(".abandoned = true", ""), pname, board),
              (files["cleanup.yml"], pname.replace('sp="${SPEC_PREFIX:-}"', 'sp=""'), board),
              (files["cleanup.yml"], pname, board.replace("unbuilt_specs", "x")),
              (files["cleanup.yml"].replace("Delete series feature branch", "x"), pname, board),
              (files["cleanup.yml"].replace('[ "$ahead" -gt 0 ]', "false"), pname, board)):
        if not check_cleanup_and_listing(*m):
            bad.append("self-test: check_cleanup_and_listing did not fail on a mutated input")
    if "vars.WING_COMMANDER_SPEC_LAYOUT" not in files["wing-commander-1-intake.yml"]:
        bad.append("wing-commander-1-intake.yml no longer passes the layout variable")

    # Self-test: each check must fail on a mutated copy.
    mutants = [
        (check_plan_wrapper, plan.replace("startsWith(github.event.pull_request.base.ref, vars.WING_COMMANDER_SPEC_PREFIX || 'spec/')", "startsWith(github.event.pull_request.base.ref, 'spec/')")),
        (check_plan_wrapper, plan.replace("base.ref == 'main'", "false")),
        (check_intake, re.sub(r"(      spec-layout:\n.*?default: )main", r"\1series", intake, count=1, flags=re.S)),
        (check_intake, intake.replace('"layout": "series"', '"layout": "x"')),
        (check_intake, intake.replace('feature="$SPEC_PREFIX$PROJECT/$SLUG"', 'feature="spec/$PROJECT/$SLUG"')),
        (check_intake, intake.replace("LAYOUT: ${{ steps.layout.outputs.layout }}", "LAYOUT: ${{ inputs.spec-layout }}")),
        (check_var_readers, {**files, "plan.yml": "x: ${{ vars.WING_COMMANDER_SPEC_LAYOUT }}"}),
    ]
    bad += check_legacy_path(files["plan.yml"])
    for pm in (files["plan.yml"].replace('echo "layout=main"', 'echo "x"'),
               files["plan.yml"].replace("steps.meta.outputs.layout == 'series'", "true"),
               files["plan.yml"].replace('if [ "$LAYOUT" = "invalid" ]; then', "if false; then"),
               files["plan.yml"].replace("pr: ${{ inputs.pr-number || steps.find-draft.outputs.result }}",
                                         "pr: ${{ inputs.pr-number }}")):
        if not check_legacy_path(pm):
            bad.append("self-test: check_legacy_path did not fail on a mutated input")
    for mutated in (
        (files["plan.yml"].replace("gh pr create --base ${{ inputs.spec-prefix }}", "gh pr create --base main "), files["tasks.yml"], files["finalize.yml"]),
        (files["plan.yml"], files["tasks.yml"], files["finalize.yml"].replace('--base "$DB"', '--base x')),
    ):
        if not check_stage_pr_bases(*mutated):
            bad.append("self-test: check_stage_pr_bases did not fail on a mutated input")
    for fn, mutated in mutants:
        if not fn(mutated):
            bad.append(f"self-test: {fn.__name__} did not fail on a mutated input")
    bad += behaviour_failures(files)
    if bad:
        print("FAIL verify-series-layout-wiring")
        print("\n".join(bad))
        return 1
    print("ok: series layout wiring is consistent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
