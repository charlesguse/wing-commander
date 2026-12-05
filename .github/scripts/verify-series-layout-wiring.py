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
    if "startsWith(github.event.pull_request.base.ref, 'spec/')" not in cond:
        bad.append("plan wrapper `if:` does not accept a spec/-prefixed base")
    if "WING_COMMANDER_SPEC_DRAFT_PREFIX" not in cond:
        bad.append("plan wrapper `if:` lost the draft head-prefix guard")
    return bad


def check_intake(text):
    bad = []
    m = re.search(r"\n      spec-layout:\n.*?default: (\S+)\n", text, re.S)
    if not m or m.group(1) != "main":
        bad.append("intake.yml spec-layout input must default to main")
    if "gh pr create --base ${{ inputs.spec-layout == 'series' && 'spec/<NNN-slug>'" not in text:
        bad.append("intake.yml draft PR base does not follow spec-layout")
    if '"layout": "series"' not in text or '"spec_branch": "spec/<NNN-slug>"' not in text:
        bad.append("intake.yml does not record layout/spec_branch for series")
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
    """FR-011/FR-013: plan reads layout from spec-meta; a missing layout is main."""
    bad = []
    if "id: layout" not in plan_text or "layout=series" not in plan_text:
        bad.append("plan.yml does not read the recorded layout from spec-meta.json")
    if 'echo "layout=main" >> "$GITHUB_OUTPUT"' not in plan_text:
        bad.append("plan.yml no longer defaults a lifecycle with no layout to main")
    if "steps.meta.outputs.layout == 'series'" not in plan_text:
        bad.append("plan.yml approval-point record is not gated on layout == series")
    return bad


def check_var_readers(files):
    bad = []
    for name, text in files.items():
        if name != "wing-commander-1-intake.yml" and "WING_COMMANDER_SPEC_LAYOUT" in text:
            # Comments naming the variable are fine; a read is `vars.`.
            if "vars.WING_COMMANDER_SPEC_LAYOUT" in text:
                bad.append(f"{name} reads vars.WING_COMMANDER_SPEC_LAYOUT; only the intake wrapper may")
    return bad


def main():
    plan = read("wing-commander-3-plan.yml")
    intake = read("intake.yml")
    files = {n: read(n) for n in sorted(os.listdir(WF)) if n.endswith(".yml")}
    bad = check_plan_wrapper(plan) + check_intake(intake) + check_var_readers(files)
    bad += check_stage_pr_bases(files["plan.yml"], files["tasks.yml"], files["finalize.yml"])
    if "vars.WING_COMMANDER_SPEC_LAYOUT" not in files["wing-commander-1-intake.yml"]:
        bad.append("wing-commander-1-intake.yml no longer passes the layout variable")

    # Self-test: each check must fail on a mutated copy.
    mutants = [
        (check_plan_wrapper, plan.replace("startsWith(github.event.pull_request.base.ref, 'spec/')", "false")),
        (check_plan_wrapper, plan.replace("base.ref == 'main'", "false")),
        (check_intake, re.sub(r"(      spec-layout:\n.*?default: )main", r"\1series", intake, count=1, flags=re.S)),
        (check_intake, intake.replace('"layout": "series"', '"layout": "x"')),
        (check_var_readers, {**files, "plan.yml": "x: ${{ vars.WING_COMMANDER_SPEC_LAYOUT }}"}),
    ]
    bad += check_legacy_path(files["plan.yml"])
    for pm in (files["plan.yml"].replace('echo "layout=main"', 'echo "x"'),
               files["plan.yml"].replace("steps.meta.outputs.layout == 'series'", "true")):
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
    if bad:
        print("FAIL verify-series-layout-wiring")
        print("\n".join(bad))
        return 1
    print("ok: series layout wiring is consistent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
