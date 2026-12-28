# Contract: diagnosis record, notices and staleness comments

## Diagnosis record (comment on the Board status issue)
1. Hidden marker `<!-- wc-diagnosis-record:<feature>:<start> -->` first line.
2. Heading naming the feature, its workflow or stage, and the state.
3. `Called out since:` date.
4. Evidence section for the state (spec FR-004), every item with a link; unreadable items listed as `unreadable: <item> — <reason>`. A failing feature's section also names its newest failing run and that run's error annotations, when that run is not the first bad one.
5. `Likely cause (proposal, not acted on):` the validated agent text with links, or `cause not worked out` plus the reason: agent failed, daily limit, or entry invalid.
6. `Backlog line:` the statement that it was filed on the Maintenance backlog issue, under which opening words, or the statement that it could not be written, or the statement that none is filed (board loop).
7. One mention of the repository owner, added by code after all inert text.
All text not written by the script is neutralised: `@` mentions, `<!--`, pipeline markers and closing keywords (`fixes`, `closes`, `resolves` followed by `#N`).

## Backlog line
One line, via `board_backlog_edit.py` only:

`- [ ] diagnosis: <feature> (<workflow>) is <state>, called out since <date>. <evidence> Record: <comment url>`

- The line states the defect in its own words. The board loop's fixer reads the line's text only and cannot open the record, so a line that only links the record gives it nothing to fix.
- `<workflow>`: the workflow found failing or not running; every workflow of the feature when no one of them is known to be the called-out one.
- `<evidence>`: the dates of the last good run (or that the window read holds none) and the first bad run; the distinct error annotations (at most 3, then how many more there are, and how many failed jobs' annotations could not be read) of the newest failing run, or of the first bad run when the newest names none, failed jobs before cancelled ones and none from a job that succeeded, leaving out the runner's own exit-code and cancellation messages; for each of those runs that names no error, that it gave none; the missed cadence, last output signal or recorded reason, for the states that have one; a run history that could not be read, named as unreadable and never told as a missed run or as holding no good run. Only runs of the events the registry names for the workflow are read, as feature health reads them, so a pull request's own failure is never the feature's; a stale builder's are read from the default branch only, as its staleness is. When a failing feature's newest run has since succeeded, the line says so.
- The likely cause is not in the line: the fixer acts on the line, and the system must not act on the cause (spec FR-005). It is in the record.
- Gathered text in the line is neutralised as in the record, kept on one line, and cannot carry a `[wc:<id> …]` annotation.

## Board status diagnosis block
One line per open episode: `<feature> — <state> — <record link | not yet diagnosed>`. Notices: skipped (why, date of last good run), paused, cause not worked out. Spec 126's section and contract are unchanged.

## Roadmap staleness comments
`<!-- wc-board-stale:<Updated date> -->` once per stoppage (Updated line older than 2 days); `<!-- wc-board-recovered:<date> -->` once on recovery. Nothing when `WING_COMMANDER_BOARD_STATUS_PAUSED` is set.

## Agent I/O
Input `evidence.json` (untrusted data). Output strict JSON `{"<feature>": {"cause": "...", "links": ["..."]}}`.
