#!/usr/bin/env python3
"""Board loop route backstop (specs/057-autonomous-board-loop,
contracts/route-backstop.md, research.md D5/D6).

WHY THIS EXISTS
---------------
The route-propose agent's fix/spec proposal is NARROWED by code, never
widened (FR-017), with the one exception below (an ungrounded spec):
`route()` calls the shared
wing-commander-size-path-backstop composite (via its own runtime wrapper,
outside this module -- see board-loop.yml's `route` job) with the board's
own thresholds, ORs in `contract_widened()`'s structural verdict, and
re-applies the same decision to the pushed branch's final diff
(`route_final_diff()`, FR-021). A fix this loop cannot push (a workflow
file, while this loop is not set to push workflow files) is narrowed to "hold"
rather than to "spec": see `workflow_push_blocked_paths()`. The one
proposal code does not take at its word is a bare "spec": the agent must
name its ground (`spec_grounds()`), or the spec is refused and the item
routed as a fix (owner decision of 2026-12-03, backlog line bl-d9e2306f).

`contract_widened()` (research.md D6) is a structural check, not a size
check: it asks "did this diff touch the exact YAML keys that define a
published interface" -- a workflow's own `workflow_call:` block (inputs,
outputs, and everything else nested under it, a superset of the contract's
literal "inputs:/outputs:" wording, chosen because `secrets:` sits in the
same block and is just as much a deliberate-act boundary -- Principle VII)
or a `wing-commander-*` composite's top-level `inputs:`/`outputs:` keys.
"""
import json
import os
import re
import sys
import unicodedata

TOP_LEVEL_KEY_RE = re.compile(r"^([A-Za-z0-9_.-]+):")
HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
DIFF_FILE_HEADER_RE = re.compile(r"^\+\+\+ b/(.+)$", re.MULTILINE)


def _top_level_key_ranges(text):
    """{key_name: (start_line, end_line_exclusive)}, 1-indexed, for every
    column-0 `key:` line in `text`."""
    lines = text.splitlines()
    keys = []
    for i, line in enumerate(lines, start=1):
        m = TOP_LEVEL_KEY_RE.match(line)
        if m:
            keys.append((m.group(1), i))
    ranges = {}
    for idx, (name, start) in enumerate(keys):
        end = keys[idx + 1][1] if idx + 1 < len(keys) else len(lines) + 1
        ranges[name] = (start, end)
    return ranges


def _indent_of(line):
    return len(line) - len(line.lstrip(" "))


def _protected_range_workflow(text):
    """The whole `on: workflow_call:` block's line range (1-indexed,
    end-exclusive), or None when the file carries no such trigger."""
    lines = text.splitlines()
    top = _top_level_key_ranges(text)
    on_range = top.get("on")
    if on_range is None:
        return None
    start, end = on_range

    wc_start = None
    wc_indent = None
    for i in range(start, end):
        line = lines[i - 1] if i - 1 < len(lines) else ""
        # A trailing `# comment` on the `workflow_call:` line itself is
        # valid YAML and must not make this block register as absent --
        # that would let a diff widen inputs:/outputs: underneath it while
        # contract_widened() silently reports nothing touched.
        m = re.match(r"^(\s+)workflow_call:\s*(\{\s*\})?\s*(#.*)?$", line)
        if m:
            wc_start = i
            wc_indent = len(m.group(1))
            break
    if wc_start is None:
        return None

    wc_end = end
    for i in range(wc_start + 1, end):
        line = lines[i - 1] if i - 1 < len(lines) else ""
        if line.strip() == "":
            continue
        if _indent_of(line) <= wc_indent:
            wc_end = i
            break
    return (wc_start, wc_end)


def _protected_range_composite(text):
    """The union range covering top-level `inputs:` and `outputs:` in a
    composite action.yml, or None when neither key is present."""
    top = _top_level_key_ranges(text)
    starts = [top[k][0] for k in ("inputs", "outputs") if k in top]
    ends = [top[k][1] for k in ("inputs", "outputs") if k in top]
    if not starts:
        return None
    return (min(starts), max(ends))


def _new_line_ranges_for_file(diff_text, path):
    """[(start, end_exclusive), ...] of new-file line numbers this diff
    touches for `path`, parsed from its own unified-diff hunk headers."""
    sections = []
    matches = list(DIFF_FILE_HEADER_RE.finditer(diff_text))
    for idx, m in enumerate(matches):
        if m.group(1) != path:
            continue
        section_start = m.end()
        section_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(diff_text)
        sections.append(diff_text[section_start:section_end])

    ranges = []
    for section in sections:
        for line in section.splitlines():
            hm = HUNK_HEADER_RE.match(line)
            if not hm:
                continue
            new_start = int(hm.group(1))
            new_len = int(hm.group(2)) if hm.group(2) else 1
            ranges.append((new_start, new_start + new_len))
    return ranges


def _is_workflow_path(path):
    return path.startswith(".github/workflows/") and (path.endswith(".yml") or path.endswith(".yaml"))


def _is_wc_composite_action_path(path):
    return (path.startswith(".github/actions/wing-commander-")
            and path.split("/")[-1] in ("action.yml", "action.yaml"))


def normalize_repo_path(path):
    """A drafted path as a repository-relative path: backslashes made
    forward, any leading "./" dropped, and a unified-diff "a/" or "b/"
    prefix dropped in front of ".github/"."""
    p = str(path or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    for prefix in ("a/", "b/"):
        if p.startswith(prefix + ".github/"):
            p = p[len(prefix):]
    return p


WORKFLOW_CALL_RE = re.compile(r"\bworkflow_call\b")


def _contract_block(path, text):
    """The text of `path`'s published-contract block in `text` -- a
    workflow's whole `on: workflow_call:` block, or a composite's top-level
    `inputs:`/`outputs:` -- trailing whitespace dropped, or None when the
    file is absent or has none."""
    if not text:
        return None
    rng = (_protected_range_workflow(text) if _is_workflow_path(path)
           else _protected_range_composite(text))
    if rng is None:
        return None
    lines = text.splitlines()
    return "\n".join(line.rstrip() for line in lines[rng[0] - 1:rng[1] - 1]).strip()


def contract_changed(path, old_text, new_text):
    """True when the change from `old_text` (None: the file did not exist)
    to `new_text` (None or empty: the file is gone) widens or breaks the
    published contract at `path` (Principle VII): its contract block
    differs -- which covers adding or removing `workflow_call:` and adding
    or removing a composite's inputs/outputs -- or a `wing-commander-*`
    composite was added or deleted outright."""
    path = normalize_repo_path(path)
    if _is_wc_composite_action_path(path):
        if (old_text is None) != (not new_text):
            return True
    elif not _is_workflow_path(path):
        return False
    return _contract_block(path, old_text) != _contract_block(path, new_text)


def _split_hunks(diff_text):
    """The hunk bodies of one file's unified diff, each a list of its
    ' '/'-'/'+' lines; header lines are found with HUNK_HEADER_RE (the
    module's one hunk-header parser) and their line numbers are ignored."""
    hunks = []
    current = None
    for line in (diff_text or "").splitlines():
        if HUNK_HEADER_RE.match(line):
            current = []
            hunks.append(current)
        elif current is not None and line[:1] in (" ", "-", "+") and not line.startswith(("+++", "---")):
            current.append(line)
        elif current is not None and line == "":
            current.append(" ")
    return hunks


def _apply_drafted_diff(old_text, diff_text):
    """main's `old_text` with the drafted hunks applied, each located by
    its own context and removed lines -- never by the line numbers in its
    header, which an agent can get wrong -- or None when any hunk cannot be
    located (no hunks, a hunk with no old-side lines in an existing file,
    or old-side lines that do not occur in order)."""
    hunks = _split_hunks(diff_text)
    if not hunks:
        return None
    old_lines = (old_text or "").splitlines()
    result = []
    pos = 0
    for hunk in hunks:
        src = [line[1:] for line in hunk if line[:1] in (" ", "-")]
        dst = [line[1:] for line in hunk if line[:1] in (" ", "+")]
        if not src:
            if old_lines:
                return None
            result.extend(dst)
            continue
        at = None
        for i in range(pos, len(old_lines) - len(src) + 1):
            if [l.rstrip() for l in old_lines[i:i + len(src)]] == [l.rstrip() for l in src]:
                at = i
                break
        if at is None:
            return None
        result.extend(old_lines[pos:at])
        result.extend(dst)
        pos = at + len(src)
    result.extend(old_lines[pos:])
    return "\n".join(result) + ("\n" if result else "")


COMPOSITE_CONTRACT_KEY_RE = re.compile(r"^(inputs|outputs):")


def changed_line_count(diff_text):
    """The one home of the board's changed-line count: the `+`/`-` lines of
    a unified diff, file headers (`+++`/`---`) not counted. board-loop.yml's
    route decide step (each drafted option), fix's final-diff backstop and
    readiness's final-diff check all count with it
    (verify-board-route-backstop.py's single-home check)."""
    return sum(1 for line in (diff_text or "").splitlines()
               if line[:1] in ("+", "-") and not line.startswith(("+++", "---")))


def _unapplied_diff_signals_contract(path, diff):
    """For a drafted diff _apply_drafted_diff() could not place: True when
    one of its own added or removed lines names the contract outright -- a
    workflow's `workflow_call` trigger, or a composite's column-0
    `inputs:`/`outputs:` key. A wholly new file always applies, so the
    create case never reaches here."""
    changed = [line[1:] for line in (diff or "").splitlines()
               if line[:1] in ("+", "-") and not line.startswith(("+++", "---"))]
    if _is_workflow_path(path):
        return any(WORKFLOW_CALL_RE.search(line) for line in changed)
    if _is_wc_composite_action_path(path):
        return any(COMPOSITE_CONTRACT_KEY_RE.match(line) for line in changed)
    return False


def drafted_contract_widened(file_changes, read_text, unknown=None):
    """The pre-push half of FR-021's contract check, run on the route
    agent's drafted change (`file-changes`: [{"path", "diff"}]) against
    main's own file content -- `read_text(path)` returns it, or None for a
    file main does not have. Each drafted diff is applied to main's text by
    content (_apply_drafted_diff()), and the path is returned when
    contract_changed() says the result widens or breaks the published
    contract (Principle VII). A diff that cannot be applied is an unknown,
    not a widening: it counts only when its own changed lines carry a
    contract signal (_unapplied_diff_signals_contract()). Anything else is
    left to the precise check on the pushed diff, route_final_diff()
    (FR-021), which files the spec as a breach if the real change widens
    a contract -- the way route() leaves a rate-limited agent's missing
    proposal to a later run instead of guessing. Counting every unappliable
    diff on a file with a contract block sent plain plumbing fixes to a
    spec-proposal (#936). A change to a workflow's `run:` code or a
    composite's `runs:` steps is never a contract change, however many
    workflow files it edits.

    `unknown`, when a list, receives each path whose effect is left
    unknown. A change with a workflow file this loop cannot push is held,
    never pushed, so no final-diff check follows: route() records those
    paths, and the hold comment tells the maintainer the contract effect is
    unchecked."""
    widened = []
    for fc in file_changes or []:
        if not isinstance(fc, dict):
            continue
        path = normalize_repo_path(fc.get("path"))
        if not (_is_workflow_path(path) or _is_wc_composite_action_path(path)):
            continue
        diff = fc.get("diff") if isinstance(fc.get("diff"), str) else ""
        old_text = read_text(path)
        new_text = _apply_drafted_diff(old_text, diff)
        if new_text is None:
            if _unapplied_diff_signals_contract(path, diff):
                widened.append(path)
            else:
                if unknown is not None:
                    unknown.append(path)
                print("note: board_route_backstop: the drafted diff for {0} could not be applied "
                      "to main; whether it changes a contract is left to the final-diff "
                      "check.".format(path), file=sys.stderr)
            continue
        if contract_changed(path, old_text, new_text):
            widened.append(path)
    return widened


def workflow_push_blocked_paths(diff_paths, can_push_workflows):
    """The paths in `diff_paths` under `.github/workflows/` (any file, not
    only *.yml) this loop cannot push, or [] when it can. This loop is not set to push
    workflow files unless `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` is on (a
    push also needs the App's Workflows permission, and GitHub refuses a push
    that changes a workflow file without it), so a fix whose drafted diff
    edits one cannot land from this loop however small it is.
    `can_push_workflows` is the maintainer's statement that this loop may push
    workflow files (`WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS`).

    This replaced the pre-push `touches_protected_file()` proxy, which
    counted every touched workflow or `wing-commander-*` composite as
    contract-widening and so routed nearly every fix in this repository to
    a spec (the 2026-10-01 board reset). Contract widening is decided by
    `drafted_contract_widened()` before push and `contract_widened()` on
    the pushed diff (`route_final_diff()`, FR-021); a workflow change that
    widens a contract is spec-shaped, never held."""
    if can_push_workflows:
        return []
    # GitHub refuses a push that changes ANY file under .github/workflows/
    # without the permission, not only *.yml.
    return [p for p in (normalize_repo_path(d) for d in diff_paths)
            if p.startswith(".github/workflows/")]


def read_base_contents(base_sha, paths):
    """{path: the file's text at `base_sha`, or None when it has none} for
    every workflow or `wing-commander-*` composite path in `paths` -- the
    `base_contents` contract_widened() compares against. The one home for
    this read (board-loop.yml's fix and readiness final-diff checks).
    None, never {}, when `base_sha` is empty: no base, no comparison."""
    import subprocess
    if not base_sha:
        return None
    contents = {}
    for path in paths:
        if not (_is_workflow_path(path) or _is_wc_composite_action_path(path)):
            continue
        shown = subprocess.run(["git", "show", "{0}:{1}".format(base_sha, path)],
                               capture_output=True, text=True)
        contents[path] = shown.stdout if shown.returncode == 0 else None
    return contents


def diff_name_list(base_sha, head="HEAD"):
    """The paths changed between `base_sha` and `head`, as the repository
    stores them -- the one home for this listing (board-loop.yml's
    workflow-scope holds via board_workflow_scope_hold.py, and its fix and
    readiness final-diff checks; verify-board-route-backstop.py fails on a
    `git diff --name-only` in board-loop.yml). `-z`: a plain listing
    C-quotes a non-ASCII path under core.quotePath (`"\\303\\251.yml"`), so
    `.github/workflows/é.yml` read as no workflow file and GitHub then
    refused the push (found by the code review of #953). `--no-renames`: a
    rename lists its deleted path and its added one, so a `workflow_call`
    workflow moved out of `.github/workflows/` still has its contract
    removal compared (found by the code review of #955). Raises
    subprocess.CalledProcessError when git fails."""
    import subprocess
    out = subprocess.run(["git", "diff", "-z", "--no-renames", "--name-only", base_sha, head],
                         capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def read_worktree_contents(paths):
    """{path: its text in the checkout} for each of `paths` that is a file
    there (a deleted path has none) -- the `file_contents`
    contract_widened() reads, in one home for the same callers as
    diff_name_list()."""
    import os
    contents = {}
    for path in paths:
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="replace") as fh:
                contents[path] = fh.read()
    return contents


def contract_widened(diff_paths, diff_text, file_contents=None, base_contents=None):
    """research.md D6. `file_contents`: optional {path: new-side full text}
    -- when omitted, this function cannot determine protected line ranges
    for a path and treats it conservatively (not widened for that path
    alone; callers that need path content read it from the checkout they
    already have, e.g. board-loop.yml's route job on disk).
    `base_contents`: optional {path: base-side full text, or None when the
    base has no such file}. A path present in it is decided by
    contract_changed() instead -- the base and new contract blocks
    compared whole -- which also sees a contract REMOVED (a dropped
    `workflow_call:`, a deleted composite or inputs/outputs block) that the
    new side alone cannot show.

    Returns the subset of diff_paths that are contract-widening."""
    file_contents = file_contents or {}
    widened = []
    for path in diff_paths:
        if not (_is_workflow_path(path) or _is_wc_composite_action_path(path)):
            continue
        if base_contents is not None and path in base_contents:
            if contract_changed(path, base_contents[path], file_contents.get(path)):
                widened.append(path)
            continue
        text = file_contents.get(path)
        if text is None:
            continue
        protected = (_protected_range_workflow(text) if _is_workflow_path(path)
                     else _protected_range_composite(text))
        if protected is None:
            continue
        p_start, p_end = protected
        touched_ranges = _new_line_ranges_for_file(diff_text, path)
        for t_start, t_end in touched_ranges:
            if t_start < p_end and p_start < t_end:
                widened.append(path)
                break
    return widened


PROPOSAL_CATEGORIES = ("fix", "spec", "fix-one-decision")
ONE_DECISION = "fix-one-decision"
MIN_OPTIONS = 2


def vet_options(options, board_max_files, board_max_lines, measure_backstop, option_widened=None,
                can_push_workflows=True):
    """specs/149 FR-001a: each drafted option is vetted alone. Returns
    (survivors, dropped): survivors keep their `key`, `summary`,
    `implications` and `draft_diff`; dropped is [{"key", "reason"}] with
    reason `malformed`, `duplicate_key`, `contract_widening`,
    `over_threshold` or `workflow_scope` (with `paths`: the option's
    drafted diff edits a file workflow_push_blocked_paths() says this loop
    cannot push, so a maintainer choosing it could never be served).
    `option_widened(draft_diff)` returns the paths the option's drafted diff
    widens a contract at (drafted_contract_widened() with main's text),
    default none."""
    survivors, dropped, seen = [], [], set()
    for option in options if isinstance(options, list) else []:
        key = option.get("key") if isinstance(option, dict) else None
        if (not isinstance(key, str) or not re.fullmatch(r"[a-z0-9-]{1,40}", key)
                or key in ("custom", "option")  # reserved: the Custom sentinel and the reply prefix
                or not isinstance(option.get("summary"), str) or not option["summary"].strip()
                or not isinstance(option.get("draft_diff"), list) or not option["draft_diff"]):
            dropped.append({"key": key if isinstance(key, str) else None, "reason": "malformed"})
            continue
        if key in seen:
            dropped.append({"key": key, "reason": "duplicate_key"})
            continue
        seen.add(key)
        if option_widened is not None and option_widened(option["draft_diff"]):
            dropped.append({"key": key, "reason": "contract_widening"})
            continue
        over, _files, _lines = measure_backstop(option["draft_diff"], board_max_files, board_max_lines)
        if over:
            dropped.append({"key": key, "reason": "over_threshold"})
            continue
        blocked = workflow_push_blocked_paths(
            [c.get("path") for c in option["draft_diff"] if isinstance(c, dict) and c.get("path")],
            can_push_workflows)
        if blocked:
            dropped.append({"key": key, "reason": "workflow_scope", "paths": blocked})
            continue
        survivors.append(option)
    return survivors, dropped


def normalize_category(category, backlog_line=False):
    """The one home for reading route-propose's `category` (#548): "fix"
    or "spec" after stripping whitespace and lowercasing, so "SPEC",
    " spec " and "Fix" count as the agent's proposal; None for anything
    else (a typo, a non-string, null). board-loop.yml's extract step
    counts a proposal as extracted exactly when this is not None, and
    route() treats None as no usable proposal -- spec, the safe
    direction -- so the two can never disagree."""
    if not isinstance(category, str):
        return None
    category = category.strip().lower()
    if category == ONE_DECISION and not backlog_line:
        # specs/149: only a backlog line may be asked about; an issue given
        # the category keeps today's routing for a value it does not know.
        return None
    return category if category in PROPOSAL_CATEGORIES else None


def one_decision_usable(line_id, bound_option):
    """The one home of normalize_category()'s `backlog_line` for the route
    job: `fix-one-decision` is usable for a backlog line (`line_id`, the
    job's BOARD_LINE_ID) with no answer bound yet. A line whose answer is
    already bound (`bound_option`, an option key or `custom`) is never asked
    again -- asking would drop the answer. board-loop.yml's extract and
    decide steps both read it, so a proposal is never counted as extracted
    by one and as unusable by the other."""
    return bool(line_id) and not bound_option


# Route by shape (CLAUDE.md "Working the issue board"; owner decision of
# 2026-12-03, Maintenance backlog line bl-d9e2306f): deterministic,
# gate-shaped work with no design trade-off is a fix, even when it edits a
# workflow. A spec-proposal is filed only on one of three grounds, and the
# route agent must name it in its proposal's `spec-grounds`:
#   trade-off -- the options the owner must choose between (two or more);
#   stages    -- the pipeline stages the change spans (two or more names
#                from PIPELINE_STAGES, each a workflow under
#                .github/workflows/; jobs or steps of one workflow are not
#                stages);
#   questions -- the clarify-stage questions it would need answered (each
#                ending in "?").
# A `spec` proposal naming none of them is refused (spec_grounds() is the
# check, route() the refusal): the loop sent fix-shaped defects such as
# #1096/#1097 to spec-proposals on a bare "spec" before this existed.
PIPELINE_STAGES = ("intake", "clarify", "plan", "tasks", "implement", "finalize",
                   "cleanup", "watchdog", "pr-conversation", "board-loop")
SPEC_GROUND_KEYS = ("trade-off", "stages", "questions")
# The route-propose prompt's own schema placeholders: an agent that copies
# the template literally names no ground. A question needs this many words
# (each holding a letter or digit) before its "?", so a bare "?", "Why?"
# or "? ? ? ?" is not a clarify question.
GROUND_PLACEHOLDERS = frozenset(("option", "stage", "question?", "...", "?"))
QUESTION_MIN_WORDS = 3


def _ground_items(value):
    """`value` as a list of distinct one-line strings (whitespace
    collapsed, empties dropped, compared case-insensitively); a lone
    string counts as a one-item list, anything else as none."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    items, seen = [], set()
    for item in value:
        if not isinstance(item, str):
            continue
        text = " ".join(item.split())
        if text and text.lower() not in seen and text.lower() not in GROUND_PLACEHOLDERS:
            seen.add(text.lower())
            items.append(text)
    return items


def _word_count(text):
    """Words in `text` that hold a letter or digit, so "? ? ?" or
    "... ... ..." is no words at all."""
    return sum(1 for word in text.split() if any(c.isalnum() for c in word))


def spec_grounds(grounds):
    """The grounds in the route agent's `spec-grounds` object that this
    module accepts, as {key: [items]} -- {} when it names none, which is a
    refused spec. A trade-off needs two or more distinct options; stages
    two or more distinct names from PIPELINE_STAGES (case and surrounding
    whitespace ignored, unknown names dropped); questions one or more items
    that each end in "?" after at least QUESTION_MIN_WORDS words that hold
    a letter or digit. The
    prompt's own placeholders (GROUND_PLACEHOLDERS) are never an item.
    Anything that is not such an object names no ground."""
    if not isinstance(grounds, dict):
        return {}
    accepted = {}
    options = _ground_items(grounds.get("trade-off"))
    if len(options) >= 2:
        accepted["trade-off"] = options
    stages = [s.lower() for s in _ground_items(grounds.get("stages"))
              if s.lower() in PIPELINE_STAGES]
    if len(stages) >= 2:
        accepted["stages"] = stages
    questions = [q for q in _ground_items(grounds.get("questions"))
                 if q.endswith("?") and _word_count(q[:-1]) >= QUESTION_MIN_WORDS]
    if questions:
        accepted["questions"] = questions
    return accepted


def route(agent_proposal, file_changes, board_max_files, board_max_lines,
          measure_backstop, diff_paths=None, diff_text=None, file_contents=None,
          widened_paths_override=None, proposal_extracted=True,
          workflow_push_blocked=None, base_contents=None,
          agent_rate_limited=False, contract_unknown_paths=None, grounds=None,
          backlog_line=False, options=None, option_widened=None, can_push_workflows=True):
    """FR-016..FR-020. `measure_backstop` is a callable
    (file_changes, max_files, max_lines) -> (over_threshold, files, lines)
    -- the runtime caller (board-loop.yml) supplies one that shells out to
    wing-commander-size-path-backstop; the gate supplies a pure fixture
    stand-in. Narrows agent_proposal ("fix" -> "spec") on size or contract
    (FR-017), with one exception: the agent's own `spec`, when no backstop
    condition fired, stands only on a ground it named -- `grounds`, its
    proposal's `spec-grounds` object, read by spec_grounds(). One naming
    none is refused (bl-d9e2306f, owner decision of 2026-12-03): the
    decision carries `spec_refused`, and it is routed as a fix, reason
    `spec_ungrounded` (or held under `workflow_scope`, as any fix it
    cannot push), so nothing is filed. The fix job's own final-diff check
    (route_final_diff()) still files the spec if the real change breaches
    the size or contract backstop. An extracted spec records the grounds
    spec_grounds() accepted as `spec_grounds`, whichever reason wins. `widened_paths_override`, when not None,
    is used instead of calling contract_widened() internally -- the
    pre-push route job passes drafted_contract_widened()'s result here
    (the drafted diff's hunks located against main's file content), and
    route_final_diff() runs the precise check on the pushed diff.
    `workflow_push_blocked` (workflow_push_blocked_paths()'s result) turns
    an otherwise-fix verdict into "hold", reason "workflow_scope": the fix
    is fix-shaped but this loop cannot push it, so it waits for a
    maintainer as the one issue it already is -- never a spec, which is for
    design trade-offs, not push permissions.
    `proposal_extracted` is False when the caller had no usable proposal
    from the agent and fell back to a default `spec` -- that spec is then
    reported as `no_usable_proposal`, never as the agent's own judgment
    (#534). `agent_proposal` is read through normalize_category(); a
    value outside fix/spec is no usable proposal whatever
    `proposal_extracted` says, so it is spec, never fix (#548). The
    decision records the normalised value.
    `agent_rate_limited` is True when the route agent's own verdict was
    rate-limited (an API 429). No usable proposal from a rate-limited agent
    is "defer", reason "agent_rate_limited", never the default spec: the
    agent judged nothing, and filing a spec-proposal closed the original
    as a duplicate during a usage outage (#902 -> #907, #906 -> #908).
    Defer takes no durable action. The issue's route marker (triage writes
    it before route runs) keeps it in flight, and the next run triages it
    again -- a rate-limited triage then defers too and posts nothing
    (board_triage.defer_on_rate_limit()) -- and routes it once the usage
    window resets.
    `contract_unknown_paths` (drafted_contract_widened()'s `unknown`): on a
    hold, all of them -- a composite held alongside a workflow file too --
    are recorded as `measured.contract_unknown_paths`, because a held fix
    is never pushed and so never reaches route_final_diff()'s contract
    check.
    `backlog_line`, `options`, `option_widened` (specs/149): a backlog
    line's `fix-one-decision` proposal carries >= 2 options, each vetted
    alone by vet_options(); fewer than two survivors is verdict `spec`,
    reason `one_decision_options_failed`, and `contract_widening` or
    `over_threshold` on the proposal itself override the agent as for a
    fix. A passing proposal's verdict is `fix-one-decision`, reason
    `options_vetted`, with `options` the surviving keys.
    `can_push_workflows` (WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS) drops an
    option whose drafted diff this loop cannot push (vet_options(),
    `workflow_scope`), and a proposal whose own drafted change it cannot
    push (`workflow_push_blocked`) is held as a fix would be. When the
    push-blocked drops alone leave fewer than two options, the line is held
    (`workflow_scope`, never a spec: push permission is not a design
    trade-off), with every blocked path and `contract_unknown_paths`
    recorded."""
    category = normalize_category(agent_proposal, backlog_line)
    if category == ONE_DECISION:
        over_threshold, files, lines = measure_backstop([], board_max_files, board_max_lines)
        widened_paths = widened_paths_override if widened_paths_override is not None else []
        measured = {"files": files, "lines": lines}
        if widened_paths:
            measured["contract_touched_paths"] = widened_paths
            return {"agent_proposal": category, "backstop_verdict": "spec",
                    "reason": "contract_widening", "measured": measured}
        if over_threshold:
            return {"agent_proposal": category, "backstop_verdict": "spec",
                    "reason": "over_threshold", "measured": measured}
        survivors, dropped = vet_options(options, board_max_files, board_max_lines,
                                         measure_backstop, option_widened, can_push_workflows)
        measured["dropped_options"] = dropped
        scope_paths = list(dict.fromkeys(
            list(workflow_push_blocked or [])
            + [p for d in dropped if d["reason"] == "workflow_scope" for p in d["paths"]]))
        unpushable = sum(1 for d in dropped if d["reason"] == "workflow_scope")
        if workflow_push_blocked or (len(survivors) < MIN_OPTIONS
                                     and len(survivors) + unpushable >= MIN_OPTIONS):
            # The same hold a fix this loop cannot push gets (route()'s
            # `workflow_scope` below): never asked, never a spec.
            measured["workflow_paths"] = scope_paths
            unchecked = list(dict.fromkeys(contract_unknown_paths or []))
            if unchecked:
                measured["contract_unknown_paths"] = unchecked
            return {"agent_proposal": category, "backstop_verdict": "hold",
                    "reason": "workflow_scope", "measured": measured}
        if len(survivors) < MIN_OPTIONS:
            return {"agent_proposal": category, "backstop_verdict": "spec",
                    "reason": "one_decision_options_failed", "measured": measured}
        return {"agent_proposal": category, "backstop_verdict": ONE_DECISION,
                "reason": "options_vetted", "measured": measured,
                "options": [o["key"] for o in survivors]}
    if category is None:
        agent_proposal, proposal_extracted = "spec", False
    else:
        agent_proposal = category
    over_threshold, files, lines = measure_backstop(file_changes, board_max_files, board_max_lines)
    if widened_paths_override is not None:
        widened_paths = widened_paths_override
    else:
        widened_paths = contract_widened(diff_paths or [], diff_text or "", file_contents,
                                         base_contents)

    accepted_grounds = {}
    spec_refused = False
    if agent_proposal == "spec" and proposal_extracted:
        # Read whatever reason wins below, so a spec a backstop condition
        # also flagged still shows the grounds its agent named.
        accepted_grounds = spec_grounds(grounds)
    if agent_proposal == "spec":
        backstop_verdict = "spec"
        # #534: when no backstop condition fired, the spec verdict is the
        # agent's own judgment -- say so, rather than "under_threshold",
        # which read as a size backstop firing on an item measured at zero.
        # A default spec the caller fell back to (no usable proposal) is
        # not the agent's judgment either, and says so. A backstop
        # condition that also fired keeps its own reason.
        if widened_paths:
            reason = "contract_widening"
        elif over_threshold:
            reason = "over_threshold"
        elif proposal_extracted:
            # bl-d9e2306f: the agent's own spec stands only on a ground it
            # named (spec_grounds()); one naming none is refused and routed
            # as the fix it is by default, below.
            if accepted_grounds:
                reason = "agent_proposed_spec"
            else:
                spec_refused = True
        elif agent_rate_limited:
            backstop_verdict = "defer"
            reason = "agent_rate_limited"
        else:
            reason = "no_usable_proposal"
    if agent_proposal == "fix" or spec_refused:
        if widened_paths:
            backstop_verdict = "spec"
            reason = "contract_widening"
        elif over_threshold:
            backstop_verdict = "spec"
            reason = "over_threshold"
        elif workflow_push_blocked:
            backstop_verdict = "hold"
            reason = "workflow_scope"
        else:
            backstop_verdict = "fix"
            reason = "spec_ungrounded" if spec_refused else "under_threshold"

    measured = {"files": files, "lines": lines}
    if reason == "contract_widening":
        measured["contract_touched_paths"] = widened_paths
    if reason == "workflow_scope":
        measured["workflow_paths"] = list(workflow_push_blocked)
        # Every unknown path, not only the held workflow files: a composite
        # in the same change is never pushed by this loop either.
        unchecked = list(dict.fromkeys(contract_unknown_paths or []))
        if unchecked:
            measured["contract_unknown_paths"] = unchecked

    decision = {
        "agent_proposal": agent_proposal,
        "backstop_verdict": backstop_verdict,
        "reason": reason,
        "measured": measured,
    }
    if accepted_grounds:
        decision["spec_grounds"] = accepted_grounds
    if spec_refused:
        decision["spec_refused"] = True
    return decision


RATIONALE_MAX_CHARS = 200


def one_line_rationale(proposal, limit=RATIONALE_MAX_CHARS):
    """#534: the route-propose agent's own one-line rationale for its
    proposal (its `reasoning` field, or `rationale`), made safe to render
    inside a code span in an issue comment or spec-request footer -- or ""
    when it gave none. The text is agent-authored DATA: whitespace is
    collapsed to one line, backticks become `'` so it cannot close the
    code span it is rendered in, and HTML comment delimiters are removed
    so it can never forge or break the board item marker, whose structure
    only code renders (write_marker). `*` becomes `\u2217` so no
    `**Run:**` line can form (board_stop_check reads the last
    MARKER_RUN_RE match, and the route comment puts this line after the
    marker), and every Unicode format (Cf) character -- bidi overrides,
    zero-width joiners/spaces -- is dropped."""
    if not isinstance(proposal, dict):
        return ""
    text = proposal.get("reasoning")
    if not isinstance(text, str) or not text.strip():
        text = proposal.get("rationale")
    return _safe_one_line(text, limit)


def grounds_line(accepted, limit=RATIONALE_MAX_CHARS * 2):
    """bl-d9e2306f: the grounds spec_grounds() accepted for the agent's
    own spec, as one line for the spec-proposal's footer -- e.g.
    `trade-off: A | B; stages: clarify, plan` -- or "" for none. The items
    are agent-authored DATA and pass through the same sanitiser as
    one_line_rationale(), so they render inside a code span the same way."""
    if not isinstance(accepted, dict):
        return ""
    parts = []
    for key in SPEC_GROUND_KEYS:
        items = accepted.get(key)
        if isinstance(items, list) and items:
            sep = ", " if key == "stages" else " | "
            parts.append("{0}: {1}".format(key, sep.join(str(i) for i in items)))
    return _safe_one_line("; ".join(parts), limit)


def _safe_one_line(text, limit):
    """The one sanitiser for agent text rendered in a code span after the
    board item marker (one_line_rationale(), grounds_line())."""
    if not isinstance(text, str):
        return ""
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = " ".join(text.split())
    text = text.replace("`", "'").replace("*", "\u2217")
    while "<!--" in text or "-->" in text:
        text = text.replace("<!--", "").replace("-->", "")
    text = text.strip()
    if len(text) > limit:
        text = text[:limit - 3].rstrip() + "..."
    return text


def route_final_diff(route_decision, final_diff, board_max_files, board_max_lines,
                      measure_backstop, diff_paths=None, diff_text=None, file_contents=None,
                      base_contents=None):
    """FR-021/FR-018: re-applies route() to the pushed branch's final diff.
    A newly introduced breach is reported (never merges/deletes anything --
    the caller in board-loop.yml owns leaving the branch/PR open under a
    notice and filing the spun-off spec proposal). `base_contents` (see
    contract_widened()) lets the check see a contract removed, not only
    one added."""
    proposal = route_decision.get("agent_proposal", "fix")
    if proposal == ONE_DECISION:
        # specs/149 FR-006a: the chosen option's pushed diff is re-judged as
        # the fix it became; a spec verdict is a breach like any other.
        proposal = "fix"
    re_evaluated = route(proposal, final_diff,
                          board_max_files, board_max_lines, measure_backstop,
                          diff_paths=diff_paths, diff_text=diff_text, file_contents=file_contents,
                          base_contents=base_contents)
    if re_evaluated["backstop_verdict"] == "spec" and route_decision.get("backstop_verdict") != "spec":
        re_evaluated["reason"] = "post_push_final_diff_breach"
    return re_evaluated


# #1490: the record a refused spec leaves where the owner looks. Without
# it the only trace was a GITHUB_STEP_SUMMARY line: the fix PR and the
# issue's marker comment read like any fix, so a wrongly refused spec
# merged with no sign an override happened.
REFUSED_SPEC_LEAD = (
    "Route note: the route agent proposed a spec for this item but named no "
    "trade-off, stages or clarify questions, so the backstop refused the spec "
    "(reason `spec_ungrounded`) and routed the item as ")
REFUSED_SPEC_NOTE = (REFUSED_SPEC_LEAD + "this fix. If it needs a design decision, "
                     "close this PR and file a spec-proposal.")


def refused_spec_note(route_reason, pr_url="", line_id="", stalled=False):
    """The note when route() refused the agent's own spec
    (`spec_ungrounded`), else "". Fixed text: no agent output reaches it.
    The PR body's copy is REFUSED_SPEC_NOTE. The issue's copy names the PR
    (`pr_url`) and a backlog line's `line_id` in the sentence itself: on
    the issue, "this PR" names nothing, and the Maintenance backlog issue
    carries many lines (code review of #1641, passes 1 and 2). A stall
    comment (`stalled`, no PR yet) carries it too, so a resumed fix, whose
    run has no route reason, can read it back (refused_spec_on_record())."""
    if route_reason != "spec_ungrounded":
        return ""
    where = " (backlog line {0})".format(line_id) if line_id else ""
    if stalled:
        return ("{0}a fix{1}. If it needs a design decision, file a spec-proposal "
                "rather than letting this fix resume.".format(REFUSED_SPEC_LEAD, where))
    if not pr_url:
        return REFUSED_SPEC_NOTE
    return ("{0}fix PR {1}{2}. If it needs a design decision, close that PR and file a "
            "spec-proposal.".format(REFUSED_SPEC_LEAD, pr_url, where))


def refused_spec_on_record(issue_comments, bot_login, branch):
    """True when the newest loop-authored comment whose board-item marker
    names `branch` opens with the refused-spec note. A fix resumed in a
    later run (select's step=fix off a stalled marker) skips route, so
    route's reason is empty there; the stall comment that marker sits in
    is where the refusal was recorded (code review of #1641, pass 2).
    Only the newest such comment counts: an earlier attempt on the same
    branch name says nothing about this one."""
    from board_item_marker import is_loop_marker_author, read_marker_payload
    if not branch:
        return False
    newest = None
    for comment in issue_comments or []:
        if not is_loop_marker_author(comment, bot_login):
            continue
        body = comment.get("body") or ""
        marker = read_marker_payload(body)
        if not marker or marker.get("branch") != branch:
            continue
        created = comment.get("created_at") or ""
        if newest is None or created >= newest[0]:
            newest = (created, body)
    return newest is not None and newest[1].startswith(REFUSED_SPEC_LEAD)


USAGE = ("usage: board_route_backstop.py [--refused-spec-note REASON [PR_URL [LINE_ID]] | "
         "--refused-spec-note-stalled REASON [LINE_ID] | "
         "--refused-spec-on-record COMMENTS_JSON BOT_LOGIN BRANCH]")


def main(argv=None):
    """board-loop.yml's route job calls route()/route_final_diff() via a
    small inline Python snippet that supplies measure_backstop() (shelling
    out to the composite) and the checkout's own file contents. The
    command-line entries serve the fix job (#1490):
    `--refused-spec-note REASON [PR_URL [LINE_ID]]` and
    `--refused-spec-note-stalled REASON [LINE_ID]` print
    refused_spec_note(); `--refused-spec-on-record COMMENTS_JSON BOT_LOGIN
    BRANCH` prints `spec_ungrounded` when refused_spec_on_record() holds
    (exit 2 when the comments file cannot be read)."""
    argv = sys.argv[1:] if argv is None else argv
    note = None
    if 2 <= len(argv) <= 4 and argv[0] == "--refused-spec-note":
        note = refused_spec_note(*argv[1:])
    elif 2 <= len(argv) <= 3 and argv[0] == "--refused-spec-note-stalled":
        note = refused_spec_note(argv[1], line_id=(argv[2] if len(argv) == 3 else ""), stalled=True)
    elif len(argv) == 4 and argv[0] == "--refused-spec-on-record":
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        try:
            with open(argv[1], encoding="utf-8") as fh:
                comments = json.load(fh)
            if not isinstance(comments, list):
                raise ValueError("not a list")
        except (OSError, ValueError) as exc:
            print("board_route_backstop.py: cannot read {0} ({1})".format(argv[1], exc),
                  file=sys.stderr)
            sys.exit(2)
        note = "spec_ungrounded" if refused_spec_on_record(comments, argv[2], argv[3]) else ""
    elif argv:
        print(USAGE, file=sys.stderr)
        sys.exit(2)
    if note:
        print(note)
    sys.exit(0)


if __name__ == "__main__":
    main()
