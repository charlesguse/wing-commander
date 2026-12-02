# Contract: `lint-workflows.yml` layout

Live contract (fixed like code). Enforced by `verify-lint-shard-layout.py` and `verify-lint-aggregate.py`.

1. Workflow `name` is `lint · workflows`; file is `lint-workflows.yml`.
2. Exactly one job has check-run name `lint` (the aggregate). No shard or other job carries that name.
3. Every PR-time job (`if` admits `pull_request`) other than the aggregate is listed in the aggregate's `needs`; the aggregate lists no job that does not exist.
4. Aggregate `if` evaluates true on every event (`pull_request`, `push`, `schedule`, `workflow_dispatch` on `main`) even when a need failed, was cancelled or skipped (`always()`), and false on a `workflow_dispatch` on any other ref.
5. Aggregate concludes failure unless every needed job's result is `success`; it names each non-success job.
6. Step names across PR-time jobs are unique; a gate script invocation (script + args) appears in exactly one unit.
7. Every step except checkout carries a guard that survives an unrelated failure (`!cancelled()`); a self-test step may additionally require its paired gate step's outcome not `failure`, paired by step name.
8. `run-local-gates.py`'s derived list equals the union of gates over all units; the aggregate is exempt by name.
9. Non-PR events (`push` to `main` on the `pull_request` trigger's paths, `schedule`, `workflow_dispatch` on `main`): every unit and the aggregate run, report-only, beside `names-and-tags`. A unit's `if` admits every event but a `workflow_dispatch` on a ref other than `main`, where the units and the aggregate are skipped and the run concludes from `names-and-tags` only: that run's checks would land on the ref's head commit, which a pull request's readiness reads as its own. A unit step that reads the pull request carries `if: github.event_name == 'pull_request'`, alone or as the first operand of an `&&` with no `||` outside parentheses after it, a shape read from the expression's tokens, not from how it would evaluate, so with item 7 it is written `github.event_name == 'pull_request' && !cancelled()` (item 7's guard is evaluated as on a `pull_request` run); no unit sets a job-level key from the pull request. (Amended 2026-12-02, #889: units skipped off `pull_request` left a `main` that two separately green PRs broke unreported.)
