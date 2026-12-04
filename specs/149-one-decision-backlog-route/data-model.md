# Data Model

## Line state (annotation `[wc:<bl-id> <state> <detail>]` on #889)

| State | Detail | Selectable | Listed in Board status |
|---|---|---|---|
| (none) | | yes, after answered lines | no |
| `asked` | question comment id | no | yes |
| `answered` | `<option-key> <answer-comment-id>` | yes, first (FR-005c) | no |
| `held` (on an answered line) | `answered:<option-key> <answer-comment-id>` | no | existing hold report |
| `in-progress`, `proposal`, `fixed`, `evidence` | unchanged | no | unchanged |

Transitions:

- none → `asked` (route outcome `fix-one-decision`, >= 2 options pass).
- `asked` → `answered` (first qualifying answer; id kept, option bound).
- `asked` → none (token deleted: withdrawn, FR-005b).
- `answered` → `in-progress` → `fixed`, or → `proposal` (final-diff spec verdict, FR-006a).
- `answered` → `held` → `answered` (release restores; FR-005d).
- `answered` → none (token deleted while unheld: withdrawn, FR-005e).
- Custom answer: `asked` → re-routed with answer bound (FR-009).

## Records (App-authored comments on #889)

- **Question** (`wing-commander-explanation`/`options` markers): line id, quoted line, issue, why it matters, >= 2 options with implications, evidence, recommendation.
- **Line marker**: `<!-- wing-commander-line-marker id=bl-… option=… answer=<id> held=true|false text=<12 hex of the line text> -->`; one per answered line; read only if authored by the App. `text` lets the loop find the line again after its token is deleted.
- **Decision question marker**: `<!-- wing-commander-decision-question id=bl-… -->` on the question comment; an `asked` line whose token is deleted is found through it (FR-005b).
- **Withdrawn** and **not taken** notes: App comments naming the id.

## Answer (parsed, not stored beyond the marker)

Fields: line id, option key or `custom`, custom text (fenced, only the Custom line), reply comment id.
Validation: author association in OWNER/MEMBER/COLLABORATOR, not a bot or the App; posted after the question; question still `asked`; exactly one option. Later qualifying-in-form replies for the same id are `not_taken`.

## Route proposal (agent output)

`category` gains `fix-one-decision`; `options`: list of `{key, summary, implications, draft_diff}`, >= 2 required, each vetted by the backstop before it is offered.
