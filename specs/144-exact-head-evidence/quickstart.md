# Quickstart: Validating Exact-Head Evidence

Prerequisites: repo checkout; Python 3.

Run the gates the change touches by name:

    python .github/scripts/run-local-gates.py verify-board-readiness
    python .github/scripts/run-local-gates.py verify-lifecycle-merge-preconditions
    python .github/scripts/run-local-gates.py verify-merge-evidence
    python .github/scripts/run-local-gates.py verify-board-loop-resume-gating

Scenarios (each has a fixture that fails before the change):

1. **#1473**: snapshot head B, reviewed head A → not-ready, reason names A
   and B, class `head-moved`; reviewed head None → not-ready; equal → ready.
2. **#1459**: rollup with only a SKIPPED `lint` aggregate → gate-suite unmet
   in readiness, audit and lifecycle merge gate; SKIPPED after SUCCESS →
   met; FAILURE in one run plus later SUCCESS in another → unmet.
3. **#1471**: round past budget with a converging review → no review runs,
   stall recorded; directed review past budget → not counted, no marker
   changing the round.
4. **#1495**: durable hold plus a converged directed review → marker carries
   `nr_*` unchanged; head differs → hold lifts and resolution is recorded.

Expected: all gates pass; the full suite
(`python .github/scripts/run-local-gates.py --jobs 4`) runs after the agent
step. After merge, prove the workflow change by re-driving one board-loop
run (`prove-after-merge` skill).
