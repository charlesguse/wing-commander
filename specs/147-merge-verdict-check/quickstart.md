# Quickstart: validating spec 147

Prerequisite: checkout of the implemented branch; Python 3.

1. **Gates** — `python .github/scripts/run-local-gates.py verify-merge-verdict-single-home verify-merge-evidence-status verify-merge-evidence-ruleset verify-merge-evidence` (names as registered); all pass, and each fixture-planted violation makes its gate fail (SC-002, SC-003).
2. **Fresh verdict CLI** — `python3 -I .github/scripts/wc_merge_evidence.py verdict --pr <N> --head <sha>`: exit 0 for a passing PR, 1 for an unmet one, 2 when `--head` is not the current head ([contracts/verdict-entry-point.md](contracts/verdict-entry-point.md)).
3. **Mergers** — run `python3 -m unittest discover -s .github/scripts/tests -p "test_*merge*verdict*.py"` (the board-merge and lifecycle-merge unit tests, beside `test_merge_evidence_fresh_verdict.py` and `test_merge_evidence_post.py`; no gate runs them, so this is by hand) and `verify-board-merge`, `verify-lifecycle-merge-preconditions`; each refuses on every moved condition alone, on a stale head and on an unreadable verdict (SC-001).
4. **Posting** — dispatch `wing-commander-merge-evidence-status.yml` on the default branch: a passing PR gains `wing-commander/merge-evidence` from the posting App; a failing PR gains nothing; push a commit and see the old head's status stay and the new head none until it passes; dispatch from another ref and see the refusal (SC-003, SC-004). Needs the owner's posting App.
5. **Audit** — dispatch the merge-evidence workflow with `job=audit`: entries show `status` and `ruleset` (`no ruleset` until one exists, `not read` without the audit App) (SC-005).
6. **Not applied** — `gh api repos/{owner}/{repo}/rulesets` lists none from this feature (SC-007); `.github/rulesets/main-merge-evidence.json` has empty `bypass_actors`.
