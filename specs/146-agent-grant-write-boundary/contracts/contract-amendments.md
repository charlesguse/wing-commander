# Contract amendments (same change)

| Contract | Amendment |
|---|---|
| `specs/090-stage-write-boundary/contracts/write-boundary-mechanism.md` §2 | Empty `no-write-paths` no longer renders "may write any path". The three protected paths are always rendered. |
| `specs/090-stage-write-boundary/contracts/write-boundary-gate.md` pass condition (b) | The rendered statement states the given prefixes plus the three protected paths, and no others. |
| `specs/114-subfolder-project-lifecycles/contracts/containment-and-trusted-checkout.md` | Remove "Root lifecycles keep today's semantics". Root lifecycles get the same three denies. Record the broad-grant residual gap for git and gh prefixes. |
| `specs/026-configurable-tool-lists/contracts/tool-composition-action.md` | `write-paths-statement` row: never the empty-list sentence. New input `always-deny-tools`, appended after composition and left out of `shell-commands`. |
| `specs/033-*/contracts/spinoff-routing.md` | `new-spec` issue creation and label, and the needs-permission PR's `permission-request` label, belong to the deterministic post-agent step. Artifact-url comes from that step's output. "Performed" narrows to the act step's reduced tools. |

Gate 133's empty-`no-write-paths` fixtures change from "may write any path" to the three-path statement.
