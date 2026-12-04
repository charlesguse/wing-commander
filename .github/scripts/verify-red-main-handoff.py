#!/usr/bin/env python3
"""Gate: red-main handoff decisions match their fixtures
(specs/140-red-main-board-handoff FR-015).

Every directory under .github/scripts/tests/red-main-handoff/ holds one
case.json {"fn": "outcome" | "body" | "weakening" | "triage", "input": ..., "expected": ...}
that is run through red_main_handoff.py or board_gate_weakening.py. REQUIRED
names every failure branch the contract lists, so deleting a fixture fails
this gate rather than silently shrinking the coverage. A self-test then
mutates decide() and weakens() and requires the fixtures to notice.

NOTE ON GATE NUMBERING: first registered as Gate 195; renumbered to 197
because spec 136's gate took 195 on main first.
"""
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CASES = os.path.join(HERE, "tests", "red-main-handoff")

REQUIRED = {
    "rerun-first-failure", "pass-on-rerun", "rerun-cannot-start", "cancelled", "non-main",
    "pull-request-named-main",
    "file-new", "update-open", "update-held-no-dispatch", "non-gate-step-named",
    "weakening-script", "weakening-fixture", "weakening-waiver", "weakening-step-delete",
    "weakening-if", "weakening-continue-on-error", "weakening-args",
    "close-on-green", "no-close-when-one-red",
    "merge-hold-on-weakening", "merge-no-hold-without-weakening",
}


def _load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _triage():
    return _load_module("board_triage", "board_triage.py")


def run_case(handoff, weakening, case):
    fn, data, expected = case["fn"], case["input"], case["expected"]
    if fn == "outcome":
        got = handoff.outcome(data.get("run") or {}, data.get("rerun_started"), data.get("open_issue"))
        return got == expected, got
    if fn == "triage":
        verdict = _triage().triage({"red_main": data}, None)
        got = {"outcome": verdict["outcome"], "ground": verdict["ground"],
               "run_url": (verdict.get("evidence") or {}).get("run_url")}
        return got == expected, got
    if fn == "merge-hold":
        merge = _load_module("board_merge", "board_merge.py")
        decision = merge._gate_weakening_hold(data["decision"], data["weakens_gate"])
        got = {"may_merge": decision["may_merge"], "unmet_reason": decision["unmet_reason"],
               "stall_hold": decision.get("stall_hold")}
        return got == expected, got
    if fn == "weakening":
        got = weakening.weakens(data)
        return got == expected, got
    if fn == "body":
        got = handoff.build_body(data)
        ok = (got["title"] == expected["title"] and got["gates"] == expected["gates"]
              and all(part in got["body"] for part in expected.get("body_contains") or []))
        return ok, got
    return False, "unknown fn {0!r}".format(fn)


def run_all(handoff, weakening):
    failures = []
    names = sorted(d for d in os.listdir(CASES) if os.path.isdir(os.path.join(CASES, d)))
    for missing in sorted(REQUIRED - set(names)):
        failures.append("{0}: required fixture is missing".format(missing))
    for name in names:
        path = os.path.join(CASES, name, "case.json")
        if not os.path.isfile(path):
            failures.append("{0}: no case.json".format(name))
            continue
        with open(path, encoding="utf-8") as fh:
            ok, got = run_case(handoff, weakening, json.load(fh))
        if not ok:
            failures.append("{0}: got {1!r}".format(name, got))
    return failures, names


def main():
    handoff = _load_module("red_main_handoff", "red_main_handoff.py")
    weakening = _load_module("board_gate_weakening", "board_gate_weakening.py")
    failures, names = run_all(handoff, weakening)
    for name in names:
        print("[case] {0}".format(name))

    # Idempotence (FR-012): merging a state into its own rendered block is a no-op.
    state = {"gates": ["gate:Gate 1"], "runs": ["u1"], "suspects": ["a"], "since_last_green": ["a"]}
    if handoff.merge(handoff.render(state), state) != state:
        failures.append("merge() of a state into its own block is not a no-op")
    if not handoff.gates_from_jobs([]):
        failures.append("gates_from_jobs([]) is empty (FR-005 never empty)")

    # Self-test: each mutation must fail at least one fixture.
    mutations = (
        ("decide reruns every attempt", handoff, "decide",
         lambda run: "rerun" if run.get("conclusion") == "failure" else "ignore"),
        ("decide ignores branch", handoff, "decide",
         lambda run: "confirmed-red" if run.get("conclusion") == "failure" else "ignore"),
        ("decide ignores the triggering event", handoff, "decide",
         lambda run: ("ignore" if run.get("head_branch") != "main"
                      else "rerun" if run.get("conclusion") == "failure" and int(run.get("run_attempt") or 1) <= 1
                      else "confirmed-red" if run.get("conclusion") == "failure"
                      else "passed-on-rerun" if run.get("conclusion") == "success" and int(run.get("run_attempt") or 1) >= 2
                      else "ignore")),
        ("weakens never true", weakening, "weakens", lambda change: {"weakens": False, "reasons": []}),
    )
    for label, module, attr, replacement in mutations:
        original = getattr(module, attr)
        setattr(module, attr, replacement)
        try:
            mutated, _ = run_all(handoff, weakening)
        finally:
            setattr(module, attr, original)
        if not mutated:
            failures.append("mutation not caught: {0}".format(label))
        else:
            print("[ok] mutation caught ({0}: {1} case(s))".format(label, len(mutated)))

    for failure in failures:
        print("::error::verify-red-main-handoff: {0}".format(failure))
    print("verify-red-main-handoff: {0} failure(s).".format(len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
