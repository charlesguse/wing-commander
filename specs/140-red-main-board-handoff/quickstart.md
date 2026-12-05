# Quickstart: validation

Prerequisites: repo checkout, Python 3.

1. Unit/fixture: `python .github/scripts/run-local-gates.py <red-main gate names>` — every fixture in `.github/scripts/tests/red-main-handoff/` passes, and each failure-branch fixture fails without its fix.
2. Selection: run the board-eligibility fixtures; `select-first` returns the red-main issue ahead of an older eligible issue; `select-behind-in-flight` returns the in-flight one.
3. Replay a recorded red run payload through `red_main_handoff.py` (attempt 1 -> rerun; attempt 2 failure -> file; second failure -> update, not a second issue).
4. After merge (prove-after-merge skill): push a deliberately failing gate on a test branch treated as default, or dispatch the suite on main with a seeded failure; confirm one item, one board-loop dispatch, and the run summary text.
