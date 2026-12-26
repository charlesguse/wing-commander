# Contract: diagnosis record, notices and staleness comments

## Diagnosis record (comment on the Board status issue)
1. Hidden marker `<!-- wc-diagnosis-record:<feature>:<start> -->` first line.
2. Heading naming the feature, its workflow or stage, and the state.
3. `Called out since:` date.
4. Evidence section for the state (spec FR-004), every item with a link; unreadable items listed as `unreadable: <item> — <reason>`.
5. `Likely cause (proposal, not acted on):` the validated agent text with links, or `cause not worked out` plus the reason: agent failed, daily limit, or entry invalid.
6. `Backlog line:` link, or the statement that it could not be written, or the statement that none is filed (board loop).
7. One mention of the repository owner, added by code after all inert text.
All text not written by the script is neutralised: `@` mentions, `<!--`, pipeline markers and closing keywords (`fixes`, `closes`, `resolves` followed by `#N`).

## Backlog line
`- [ ] diagnosis: <feature> — <comment url>` via `board_backlog_edit.py` only.

## Board status diagnosis block
One line per open episode: `<feature> — <state> — <record link | not yet diagnosed>`. Notices: skipped (why, date of last good run), paused, cause not worked out. Spec 126's section and contract are unchanged.

## Roadmap staleness comments
`<!-- wc-board-stale:<Updated date> -->` once per stoppage (Updated line older than 2 days); `<!-- wc-board-recovered:<date> -->` once on recovery. Nothing when `WING_COMMANDER_BOARD_STATUS_PAUSED` is set.

## Agent I/O
Input `evidence.json` (untrusted data). Output strict JSON `{"<feature>": {"cause": "...", "links": ["..."]}}`.
