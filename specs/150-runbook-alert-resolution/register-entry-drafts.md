# Register entry drafts (T013-T016)

Drafts only. Each entry goes into `.github/decided-alert-classes.json` in its
own owner-merged PR (FR-005); both merge paths refuse a PR that touches the
register, so none is applied on this branch. Rule ids and locations are
placeholders to be taken from the alerts the runbook names; the owner approves
or edits each note. Preconditions are argv lists run from the repository root.

| id | rule_id (confirm) | location | precondition | reason |
|---|---|---|---|---|
| `no-actions-cache` | `actions/cache-poisoning/direct-cache` | none | `python3 .github/scripts/preconditions/no_actions_cache.py` | false positive |
| `ref-written-by-automation` | `actions/untrusted-checkout/critical` | `{file, job}` per workflow | `python3 .github/scripts/preconditions/ref_written_by_maintainers.py --workflow <file>` | won't fix |
| `toctou-before-agent` | `actions/untrusted-checkout-toctou/critical` | `{file, job, step}` | `python3 .github/scripts/preconditions/step_before_agent.py --workflow <file> --job <job> --step <step>` | won't fix |
| `injection-generated-value` | `actions/code-injection/medium` | `{file, job, step}` | `python3 .github/scripts/preconditions/expression_is_generated.py --workflow <file> --job <job> --step <step>` | false positive |

Notes: the four drafts in research.md R6.
