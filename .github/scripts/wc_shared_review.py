#!/usr/bin/env python3
"""The shared PR reviewer's deterministic half (specs/127-shared-pr-reviewer).

Everything that gates a durable record is code here, not agent text
(Principle IX): the round record and its marker, finding identity, the
FR-015 transition table, the open-set fold, the blocking rule, the verdict,
request validation, run confirmation, the round budget and the hand-off.
shared-pr-reviewer.yml stays thin and calls the CLI at the bottom.

Gate registration (T002, research D3): an unpublished callable is listed,
with a reason, in unpublished-callables.json, which
wc_published_stages.unpublished_callables() reads; shared-pr-reviewer.yml
is registered there (T020).

The marker is `wing-commander-shared-review-round`, disjoint from
wc_convergence.ROUND_MARKER, so read_round_records() never counts a record
written here (FR-020) with no edit to that reader.
"""
import argparse
import io
import json
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from board_item_marker import (  # noqa: E402
    is_loop_branch, is_loop_marker_author, marker_regexes, read_marker_payload, render_marker)
from wc_review_finding_fingerprint import fingerprint as finding_fingerprint  # noqa: E402
from board_backlog_lines import closing_keyword_refs  # noqa: E402
from wc_board_status import _switch_on  # noqa: E402 -- the one switch rule's home

MARKER = "wing-commander-shared-review-round"
MARKER_RE, MARKER_OPEN_RE = marker_regexes(MARKER)
REVIEWER = "shared-pr-reviewer"
SCHEMA = 1
WORKFLOW_PATH = ".github/workflows/shared-pr-reviewer.yml"
WRAPPER_PATH = ".github/workflows/wing-commander-shared-pr-reviewer.yml"
ARTIFACT_PREFIX = "shared-review-"
# The confirmation artifact's name: the prefix and the reviewed head. The
# run's other artifacts (shared-review-input, -trees, -find, ...) never match.
HEAD_ARTIFACT_RE = re.compile("^" + re.escape(ARTIFACT_PREFIX) + "[0-9a-f]{40}$")
# The most the record file inside the artifact is read to (bytes): a record
# is capped at MAX_RECORD_CHARS, so anything far past it is not one.
MAX_ARTIFACT_RECORD_BYTES = 1 << 20
MAX_RECORD_CHARS = 20000
# What a size-capped `findings` entry keeps (build_record).
STUB_KEYS = ("id", "status")
DEFAULT_BUDGET = 5

VERDICTS = ("clean", "findings", "undetermined", "incomplete")
OPEN_STATUSES = ("upheld", "reopened")
KINDS = ("fix", "spec", "plan", "final", "board-fix")
RUNNABLE_KINDS = ("fix", "board-fix", "final")
# The `final` kind's round budget, one constant (spec 151 FR-011): it is not
# read from WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET, which stays fix-only.
FINAL_BUDGET = 5
# The deterministic approval-point finding's fixed identity (FR-014): code
# adds it, and no agent output or dismissal can change it.
APPROVAL_POINT_ID = "approval-point"
FINAL_PURPOSE_VALUES = ("upheld", "negative", "undeterminable")
# Round-record fields only a `final` record carries (data-model.md).
FINAL_RECORD_FIELDS = ("purpose_version", "gate_suite", "fresh_memory", "premove_rounds",
                       "premove_stop_fp", "diff_lines", "diff_fp")
POSITIVE, NEGATIVE, UNDETERMINABLE = "positive", "negative", "not_determinable"
ANSWER_KEYS = ("problem_real", "change_fixes", "check_fails_without_fix")
NOT_RECHECKED = "not re-checked: code-run results missing"

# FR-015: (previous status or None, new status) pairs the code accepts.
# Dismissal of an open finding is allowed only through a requester dismissal.
TRANSITIONS = {
    (None, "upheld"), (None, "dismissed"),
    ("dismissed", "reopened"), ("resolved", "reopened"),
    ("upheld", "upheld"), ("reopened", "reopened"),
    ("upheld", "resolved"), ("reopened", "resolved"),
    ("upheld", "dismissed"), ("reopened", "dismissed"),
    ("dismissed", "dismissed"), ("resolved", "resolved"),
}

# A merged spec's own documents are not defects (CLAUDE.md); contracts are.
SPEC_DOC_RE = re.compile(r"^specs/[^/]+/(spec|plan|tasks|research)\.md$")


# --------------------------------------------------------------- records ---

def short_sha(sha):
    return str(sha or "")[:7]


def header_line(record):
    """The fixed human header above the marker (research D11)."""
    return "Shared reviewer \u2014 round {0} at {1} \u2014 verdict {2}".format(
        record.get("round"), short_sha(record.get("head_sha")), record.get("verdict"))


def _marker(payload):
    return render_marker(MARKER, payload)


def build_record(record, handoff=False):
    """The comment body for one round (or hand-off): header, a findings
    table, then the marker LAST. The marker is capped at MAX_RECORD_CHARS:
    `findings` is truncated first (with `findings_truncated` counting what
    was cut); `open_set` is never truncated. A cut entry keeps its id and
    status as a stub, because fold_open_set takes each finding's latest
    status from these records: dropping a resolved or dismissed entry
    would let an earlier round's `upheld` reopen it. Whole entries are
    dropped only if the stubs alone still do not fit."""
    payload = dict(record)
    payload.setdefault("schema", SCHEMA)
    payload.setdefault("reviewer", REVIEWER)
    if handoff:
        payload["kind"] = "handoff"
        payload.pop("verdict", None)
    findings = list(payload.get("findings") or [])
    payload["findings"] = findings
    cut = 0
    i = len(findings) - 1
    while len(_marker(payload)) > MAX_RECORD_CHARS and i >= 0:
        f = findings[i]
        if isinstance(f, dict) and set(f) - set(STUB_KEYS):
            findings[i] = {k: f.get(k) for k in STUB_KEYS}
            cut += 1
            payload["findings_truncated"] = cut
        i -= 1
    while len(_marker(payload)) > MAX_RECORD_CHARS and payload["findings"]:
        payload["findings"].pop()
        cut += 1
        payload["findings_truncated"] = cut
    if handoff:
        head = "Shared reviewer \u2014 hand-off after {0} of {1} rounds \u2014 {2} open".format(
            payload.get("rounds_used"), payload.get("budget"), len(payload.get("open_set") or []))
    else:
        head = header_line(payload)
    rows = ["| id | status | file | title |", "|---|---|---|---|"]
    for f in (payload.get("open_set") or []) + payload["findings"]:
        rows.append("| {0} | {1} | {2} | {3} |".format(
            f.get("id"), f.get("status"), _cell(f.get("file")), _cell(f.get("title"))))
    return "{0}\n\n{1}\n\n{2}".format(head, "\n".join(rows), _marker(payload))


def _cell(value):
    return str(value or "").replace("|", "\\|").replace("\n", " ")[:120]


def parse_records(comments, bot_login, kind="round"):
    """Records of `kind` ("round" or "handoff") in bot-authored comments,
    oldest first: only the LAST opener in a body, only this App's comments,
    only well-formed payloads. Confirmation against the run is separate
    (confirm_record); nothing here is trusted until then."""
    out = []
    for comment in comments or []:
        if not isinstance(comment, dict) or not is_loop_marker_author(comment, bot_login):
            continue
        rec = _last_payload(comment.get("body"))
        if rec is None or rec.get("reviewer") != REVIEWER:
            continue
        is_handoff = rec.get("kind") == "handoff"
        if (kind == "handoff") != is_handoff:
            continue
        if not is_handoff and (isinstance(rec.get("round"), bool) or not isinstance(rec.get("round"), int)
                               or rec["round"] < 1 or rec.get("verdict") not in VERDICTS
                               or not isinstance(rec.get("head_sha"), str)):
            continue
        out.append((comment.get("created_at") or "", rec))
    out.sort(key=lambda pair: pair[0])
    return [rec for _stamp, rec in out]


def _last_payload(body):
    """The JSON object after the LAST marker opener in `body`, or None."""
    return read_marker_payload(body or "", MARKER_RE, MARKER_OPEN_RE)


def artifact_verdict(zip_bytes, artifact_name):
    """The verdict of the round record inside a run's confirmation artifact,
    or None when it cannot be read. The record job writes the artifact's
    `record-<head>.md` from the same file it posts as the comment, so the
    two verdicts agree unless the comment was edited afterwards."""
    return (artifact_purpose(zip_bytes, artifact_name) or {}).get("verdict")


def artifact_purpose(zip_bytes, artifact_name):
    """The parts of the artifact's round record a reader may decide on
    beyond the verdict, read from the artifact and never from the comment
    (which can be edited): {verdict, purpose: {source (bool), answers},
    open_set (finding ids)}, or None when the record cannot be read."""
    head = str(artifact_name or "")[len(ARTIFACT_PREFIX):]
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            info = zf.getinfo("record-{0}.md".format(head))
            if info.file_size > MAX_ARTIFACT_RECORD_BYTES:
                return None
            body = zf.read(info).decode("utf-8")
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, TypeError, ValueError, OSError):
        return None
    rec = _last_payload(body)
    if rec is None or rec.get("reviewer") != REVIEWER or rec.get("kind") == "handoff" or rec.get("head_sha") != head:
        return None
    if rec.get("verdict") not in VERDICTS:
        return None
    purpose = rec.get("purpose") if isinstance(rec.get("purpose"), dict) else {}
    answers = purpose.get("answers") if isinstance(purpose.get("answers"), dict) else {}
    opened = rec.get("open_set") if isinstance(rec.get("open_set"), list) else [None]
    return {"verdict": rec["verdict"], "purpose": {"source": bool(purpose.get("source")), "answers": dict(answers)},
            "open_set": [str((f or {}).get("id") if isinstance(f, dict) else f) for f in opened]}


def confirm_record(record, run, default_branch, repository=None):
    """D5: a record counts only when the run it names, read back from the
    Actions API, is this reviewer's own completed successful run on the
    default branch that uploaded `shared-review-<head_sha>`, and the record
    in that artifact carries the record's own `verdict` (#889: an App
    comment edited from `findings` to `clean` keeps its run and head). An
    artifact that could not be read (expired, deleted, not downloaded) has
    no verdict, so its record does not confirm. Fails closed."""
    if not isinstance(record, dict) or not isinstance(run, dict):
        return False
    run_id = str(record.get("run_id") or "")
    if not run_id.isdigit() or str(run.get("id")) != run_id:
        return False
    if run.get("path") != WRAPPER_PATH or run.get("head_branch") != default_branch:
        return False
    repo = repository or run.get("repository")
    if not repo or run.get("status") != "completed" or run.get("conclusion") != "success":
        return False
    if record.get("reviewer_commit") != run.get("head_sha") or not record.get("reviewer_commit"):
        return False
    called = [str(p).split("@", 1)[0] for p in run.get("referenced_workflows") or []]
    if "{0}/{1}".format(repo, WORKFLOW_PATH) not in called:
        return False
    name = ARTIFACT_PREFIX + str(record.get("head_sha"))
    if name not in (run.get("artifacts") or []):
        return False
    return (run.get("artifact_verdicts") or {}).get(name) == record.get("verdict")


def latest_round_for_commit(confirmed, head_sha):
    """The highest-round record naming `head_sha`, or None. `confirmed` is
    oldest first (parse_records), and of two records with the same round
    the newer wins: a re-run of a reviewer run keeps its run id, so while
    it runs the first attempt's record is unconfirmed and the re-run posts
    that round number again (#1346 pass 1)."""
    return latest_round(rounds_for_commit(confirmed, head_sha))


def latest_round(records):
    """The highest-round record of `records` (oldest first), at any head, or
    None; of two with the same round the newer wins, as in
    latest_round_for_commit. Round numbers run across the whole PR
    (next_round), so this is the reviewer's newest word on it."""
    return max(reversed(records), key=lambda r: r["round"]) if records else None


def _round_number(record):
    """record's round number when it is a usable one (an int >= 1), else None."""
    number = record.get("round") if isinstance(record, dict) else None
    return number if isinstance(number, int) and not isinstance(number, bool) and number >= 1 else None


def newest_per_round(records):
    """`records` (oldest first) with one record per round number, the newest
    of each, in round order: the rule latest_round documents (a re-run posts
    its round number again and the newer record wins), applied to every
    round, so one re-run is one round and never two (PR #1671 round 4
    finding 4). A record with no usable round number is left out."""
    newest = {}
    for rec in records or []:
        number = _round_number(rec)
        if number is not None:
            newest[number] = rec
    return [newest[n] for n in sorted(newest)]


def latest_reviewed_round(records):
    """The newest round that reached a verdict, or None: latest_round over
    newest_per_round, skipping `incomplete` rounds (their agent job failed
    and their open_set says nothing). The budget hand-off's open count and
    the not-converging hand-off's open findings both read it (PR #1671
    round 4 finding 1; FR-011)."""
    return latest_round([r for r in newest_per_round(records) if r.get("verdict") != "incomplete"])


def deciding_round(records, head_sha):
    """The round that decides a merge at `head_sha`: the newest round on the
    PR (latest_round) when it names `head_sha`, else None. A round at an
    earlier head never decides once a newer round exists at another one,
    so a force-push back to an old clean head is not clean (#889, owner
    decision 2026-11-28, option (a))."""
    newest = latest_round(records)
    return newest if newest is not None and head_sha and newest.get("head_sha") == head_sha else None


def rounds_for_commit(records, head_sha):
    """The records naming `head_sha`, in their given order."""
    return [r for r in records if r.get("head_sha") == head_sha]


# ------------------------------------------------------- findings/verdict ---

def is_blocking(finding):
    """FR-013: open, in scope and reachable. Code decides, never the agent."""
    return (finding.get("status") in OPEN_STATUSES and finding.get("in_scope") is True
            and finding.get("reachable") is True)


def non_blocking_rule(finding):
    """Why an open finding is non-blocking, or None when it blocks."""
    if finding.get("status") not in OPEN_STATUSES:
        return "not open"
    if finding.get("in_scope") is not True:
        return "out of the pull request's scope"
    if finding.get("reachable") is not True:
        return "failing case not shown reachable in this repository's configuration"
    return None


def compute_verdict(agent_ok, open_set, answers, code_run_status, has_purpose=True, kind="fix",
                    unmet=()):
    """FR-014 order, the same for every kind (spec 151 FR-015): a failed
    agent job is `incomplete`; an open blocking finding or an unmet
    requirement is `findings`, decided before a missing code run can make the
    round `incomplete`; then the code run; then the purpose. An earlier
    round's still-open blocking finding is in `open_set`, so it counts. A
    negative purpose answer is a determined failure: `findings`.

    For kind `final`, `answers` is {"purpose": upheld|negative|undeterminable}
    over every functional requirement: clean needs it upheld and no open
    in-scope finding (the approval-point finding is in scope)."""
    if not agent_ok:
        return "incomplete"
    if any(is_blocking(f) for f in open_set or []) or unmet:
        return "findings"
    if code_run_status != "staged":
        return "incomplete"
    if kind == "final":
        purpose = (answers or {}).get("purpose")
        # An open in-scope finding (reachable or not) is a determined
        # failure: decided before an unknown purpose can hide it as
        # `undetermined`, which folds nothing and names no finding.
        if purpose == "negative" or any(f.get("status") in OPEN_STATUSES and f.get("in_scope") is True
                                        for f in open_set or []):
            return "findings"
        if not has_purpose or purpose != "upheld":
            return "undetermined"
        return "clean"
    values = [(answers or {}).get(k) for k in ANSWER_KEYS]
    if NEGATIVE in values:
        return "findings"
    if not has_purpose or any(v != POSITIVE for v in values):
        return "undetermined"
    return "clean"


_UNCHECKED_MAINTAINER_RE = re.compile(r"^\s*- \[ \] .*\[maintainer\].*$", re.M)


def classify_requirements(unmet_ids, tasks_text, checker_agrees):
    """FR-004 deferral rule: an unmet requirement is `deferred` only when an
    unchecked `[maintainer]` task in tasks.md names its id AND the checker
    agrees (`checker_agrees` is a set of ids). The tag alone, or a requirement
    no such task names, stays `unmet`. Returns (deferred, unmet), both sorted."""
    lines = _UNCHECKED_MAINTAINER_RE.findall(tasks_text or "")
    deferred, unmet = [], []
    for rid in sorted({str(r) for r in unmet_ids}):
        named = any(re.search(r"(?<![\w-])" + re.escape(rid) + r"(?![\w-])", ln) for ln in lines)
        (deferred if named and rid in set(checker_agrees or ()) else unmet).append(rid)
    return deferred, unmet


def _overlaps(a, b):
    if not a.get("file") or a.get("file") != b.get("file"):
        return False
    try:
        a1 = int(a.get("line")); a2 = int(a.get("line_end") or a1)
        b1 = int(b.get("line")); b2 = int(b.get("line_end") or b1)
    except (TypeError, ValueError):
        return False
    return a1 <= b2 and b1 <= a2


def _only_spec_docs(files):
    files = [f for f in files or [] if f]
    return bool(files) and all(SPEC_DOC_RE.match(f) for f in files)


def _transition(prev, new):
    return (prev, new) in TRANSITIONS


def apply_dismissals(prior, dismissals):
    """Requester dismissals, applied from the start of the round: only ids
    open in `prior` count. Returns (new prior list, applied, notes)."""
    by_id = {f["id"]: dict(f) for f in prior}
    applied, notes = [], []
    if not isinstance(dismissals, list):
        dismissals = []
    for d in dismissals:
        if not isinstance(d, dict):
            continue
        fid = d.get("id")
        f = by_id.get(fid)
        if fid == APPROVAL_POINT_ID:
            notes.append("dismissal of {0} dropped: only code changes it".format(fid))
            continue
        if f is None or f.get("status") not in OPEN_STATUSES or not (d.get("reason") or "").strip():
            notes.append("dismissal of {0} dropped: not open at round start or no reason".format(fid))
            continue
        f["status"], f["reason"] = "dismissed", str(d["reason"])
        applied.append({"id": fid, "reason": f["reason"]})
    return list(by_id.values()), applied, notes


def process_round(prior, candidates, checks, round_no, code_run_status):
    """One round's finding bookkeeping.

    prior: findings folded from confirmed rounds (dicts with id, status...).
    candidates: the find job's output; each has `key`, title, file, line,
    line_end, failing_case, optional `cites`.
    checks: the check job's output, keyed by `key` (candidates) or `id`
    (prior findings): {outcome: upheld|dismissed|resolved|confirmed,
    reason, in_scope, reachable, files, needs_code_run}.
    Returns (findings, notes): every finding with its latest status."""
    by_id = {f["id"]: dict(f) for f in prior}
    # Two namespaces: a candidate's `key` is the find agent's free text, so
    # it may equal a prior finding's id (F1-1); one dict would let a check
    # meant for one apply to the other.
    check_for_key, check_for_id = {}, {}
    for c in checks or []:
        if not isinstance(c, dict):
            continue
        if isinstance(c.get("id"), str) and c["id"]:
            check_for_id[c["id"]] = c
        if isinstance(c.get("key"), str) and c["key"]:
            check_for_key[c["key"]] = c
    notes, serial = [], 0

    def settle(f, c):
        # An omitted flag keeps the previous value (never silently clears a
        # blocking finding); validate_output requires both on upheld/confirmed.
        for k in ("in_scope", "reachable"):
            if isinstance(c.get(k), bool):
                f[k] = c[k]
            else:
                f[k] = f.get(k) is True

    for cand in candidates or []:
        c = check_for_key.get(cand.get("key")) or {}
        cited = cand.get("cites")
        base = {k: cand.get(k) for k in ("title", "claim", "file", "line", "line_end", "failing_case")}
        spec_only = c.get("cites_only_spec_docs") is True or _only_spec_docs(c.get("files"))
        upheld = (c.get("outcome") == "upheld" and bool(cand.get("failing_case")) and not spec_only)
        if cited in by_id:
            f = by_id[cited]
            if f["status"] in ("dismissed", "resolved"):
                if upheld and _transition(f["status"], "reopened"):
                    f["status"], f["reason"] = "reopened", c.get("reason") or "checker upheld a showing"
                    settle(f, c)
                else:
                    notes.append("{0} re-raised without an upheld showing; stays {1}".format(cited, f["status"]))
            continue
        if cited:
            notes.append("cite of unknown id {0} ignored".format(cited))
        serial += 1
        f = dict(base)
        f["id"] = "F{0}-{1}".format(round_no, serial)
        f["fingerprint"] = finding_fingerprint(0, f.get("title") or "", f.get("file") or "")
        f["cites"] = cited if cited in by_id else None
        overlap = [p["id"] for p in by_id.values() if _overlaps(f, p)]
        f["possible_repeat_of"] = overlap[0] if overlap else None
        if spec_only:
            f["status"], f["reason"] = "dismissed", "cites only a merged spec's own documents"
        elif upheld:
            f["status"], f["reason"] = "upheld", c.get("reason") or "checker upheld"
        else:
            f["status"] = "dismissed"
            f["reason"] = c.get("reason") or ("no failing case" if not cand.get("failing_case")
                                              else "checker did not uphold")
        f["note"] = None
        settle(f, c)
        by_id[f["id"]] = f
    for fid, f in list(by_id.items()):
        if f.get("status") not in OPEN_STATUSES or fid not in check_for_id or fid.startswith("F%d-" % round_no):
            continue
        c = check_for_id[fid]
        if c.get("needs_code_run") and code_run_status != "staged":
            f["note"] = NOT_RECHECKED
            continue
        if c.get("outcome") == "resolved" and _transition(f["status"], "resolved"):
            f["status"], f["reason"], f["note"] = "resolved", c.get("reason") or "no longer reproduces", None
        elif c.get("outcome") in ("confirmed", "upheld"):
            f["note"] = None
            settle(f, c)
    return list(by_id.values()), notes


def open_set(findings):
    return [f for f in findings if f.get("status") in OPEN_STATUSES]


def fold_open_set(confirmed_rounds):
    """The open set after the last confirmed round: each round record's
    `open_set` and `findings` carry the statuses; later rounds win. A
    size-capped stub (id and status only, build_record) updates the status
    and keeps the detail an earlier round recorded."""
    state = {}
    for rec in sorted(confirmed_rounds, key=lambda r: r["round"]):
        for f in (rec.get("findings") or []) + (rec.get("open_set") or []):
            if isinstance(f, dict) and f.get("id"):
                prev = state.get(f["id"])
                state[f["id"]] = dict(prev, **f) if prev and set(f) <= set(STUB_KEYS) else f
    return list(state.values())


# --------------------------------------------------------------- request ---

LIFECYCLE_BRANCH_RE = re.compile(r"^(spec|plan)/")


def derive_kind(head_branch, labels=()):
    """The PR's kind from its head branch and labels, never agent output."""
    branch = head_branch or ""
    labels = set(labels or ())
    for kind in ("final", "plan", "spec"):
        if "lifecycle:" + kind in labels or "kind:" + kind in labels:
            return kind
    match = re.match(r"^fix/(\d+)-", branch)
    if match and is_loop_branch(branch, match.group(1)):
        return "board-fix"
    if LIFECYCLE_BRANCH_RE.match(branch):
        return "spec"
    if re.match(r"^(fix|claude)/", branch):
        return "fix"
    return "unknown"


def validate_request(pr, kind, dismissals):
    """(ok, reason): refusal text goes to the run summary only (FR-022)."""
    if not str(pr).isdigit():
        return False, "refused: pr is not a number"
    if kind not in RUNNABLE_KINDS:
        return False, "refused: pull request kind {0!r} is not a fix PR".format(kind)
    if dismissals is not None and not isinstance(dismissals, list):
        return False, "refused: dismissals is not a list"
    if kind == "final" and dismissals:
        # Only the checking job dismisses on a final PR (spec 151 FR-006).
        return False, "refused: a final round takes no requester dismissals"
    for d in dismissals or []:
        if not (isinstance(d, dict) and _nonempty_str(d.get("id")) and _nonempty_str(d.get("reason"))):
            return False, "refused: each dismissal is an object with an id and a reason"
    return True, None


def parse_dismissals(text):
    """The dispatch's dismissals input as given: (list, None), or (None,
    refusal) when it is not JSON. Empty means none. Read where the run is
    guarded, so a typo refuses the run instead of silently dropping the
    dismissal and leaving the finding open (round 6)."""
    if text is None or not str(text).strip():
        return [], None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None, "refused: dismissals is not valid JSON"
    # JSON null is not a list either (round-record.md); validate_request's
    # None means "not given", so it is refused here (pass 1 of #1219's review).
    if parsed is None:
        return None, "refused: dismissals is not a list"
    return parsed, None


_ISSUE_RE = re.compile(r"(?<![\w/])#(\d+)\b")
_LINE_RE = re.compile(r"\bbacklog line[:\s]+([a-z0-9][a-z0-9-]*)", re.I)
_RUN_RE = re.compile(r"https://[^\s/]+/[^\s/]+/[^\s/]+/actions/runs/(\d+)")


def resolve_purpose_source(pr_number, body, repository=None, title=None):
    """D10 order: a cited issue (not the PR itself), a backlog line, a run.
    None means 'no source of purpose'. A closing-keyword reference to an
    issue of `repository` (default: $GITHUB_REPOSITORY) comes first, read
    through board_backlog_lines.closing_keyword_refs(), the pattern's one
    home (a copy here once missed `fixed #N` and `GH-N`); then any `#N`.

    The body is read first and the title only when the body names no
    source: a session fix PR titled `Maintenance (#889): ...` may cite its
    issue in the title alone, and without it the round could only be
    `undetermined` (found while diagnosing the shared reviewer's
    undetermined rounds). A title never outranks a source in the body."""
    found = _purpose_source_in(pr_number, body, repository)
    if found is None and title:
        found = _purpose_source_in(pr_number, title, repository)
    return found


def no_purpose_warning(ptype, pref):
    """The prepare step's warning when its purpose fetch came back empty.
    The step reaches that branch both when nothing was cited and when a
    cited source could not be read, so the warning names which: blaming
    the pull request's text for a failed read points whoever diagnoses an
    undetermined round at the wrong thing."""
    if not ptype:
        return ("no source of purpose: the pull request's body and title cite no issue, backlog line "
                "or run, so this round can only read undetermined")
    return ("no source of purpose: the cited {0} {1} could not be read or came back empty, so this "
            "round can only read undetermined".format(ptype, pref))


def _purpose_source_in(pr_number, body, repository):
    body = body or ""
    if repository is None:
        repository = os.environ.get("GITHUB_REPOSITORY", "")
    refs = [str(number) for number, _hit in closing_keyword_refs(body, repository)]
    refs += [match.group(1) for match in _ISSUE_RE.finditer(body)]
    for ref in refs:
        if ref != str(pr_number):
            return {"type": "issue", "ref": ref}
    match = _LINE_RE.search(body)
    if match:
        return {"type": "backlog", "ref": match.group(1)}
    match = _RUN_RE.search(body)
    if match:
        return {"type": "run", "ref": match.group(1)}
    return None


SHARED_PAUSED_REASON = "paused by WING_COMMANDER_SHARED_REVIEWER_PAUSED"


def guard(ref, default_branch, kind, paused, dismissals=None, gate_paused=""):
    """The guard job's decision: (proceed, reason). Never a record. A
    `final` round is also refused while the lifecycle gate's own switch is
    on, naming it (spec 151 FR-016); that switch never stops a fix round.
    The reviewer's own switch reads SHARED_PAUSED_REASON for every kind,
    the same words shared-pr-reviewer.yml's guard job writes."""
    if not default_branch or ref != "refs/heads/{0}".format(default_branch):
        return False, "refused: not run from the default branch ({0})".format(ref)
    if _switch_on(paused):
        return False, SHARED_PAUSED_REASON
    if kind == "final" and _switch_on(gate_paused):
        return False, "paused by WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED"
    ok, reason = validate_request(0, kind, dismissals)
    if not ok:
        return False, reason
    return True, None


# --------------------------------------------------------------- budget ---

def next_round(confirmed_rounds):
    """The next round's number: one past the highest confirmed round, never
    the count. A record whose run's artifact has expired stops confirming,
    so the count can fall back onto a round number already used, and its
    F{round}-{n} ids would then overwrite that round's findings (round 6)."""
    return max([r["round"] for r in confirmed_rounds or []] or [0]) + 1


def final_budget_used(confirmed_rounds, premove_rounds=0):
    """Rounds a `final` PR has used: the old gate's completed rounds (read
    once, carried in the first moved round's `premove_rounds`) plus the
    confirmed shared rounds, one per round number (newest_per_round: a
    re-run that posts its round number again uses that round, not a second
    one). Refused rounds write no record, so add nothing."""
    carried = max([r.get("premove_rounds") for r in confirmed_rounds or []
                   if isinstance(r.get("premove_rounds"), int) and not isinstance(r.get("premove_rounds"), bool)]
                  or [premove_rounds or 0])
    return carried + len(newest_per_round(confirmed_rounds))


def premove_state(old_comments, bot_login, confirmed_rounds, stopped=False):
    """What a `final` PR carries over from the old gate (FR-010): only the
    COUNT of its completed rounds, never its findings as memory. Once a
    confirmed shared round carries `premove_rounds` that value stays the
    answer, so the count remains readable after the first moved round.
    Returns {"fresh_memory", "premove_rounds", "premove_stop_fp"}; the stop
    fingerprint (a stopped PR's last old `diff_fp`) is for re-arming only."""
    from wc_convergence import read_round_records  # old-gate records, read for a count only
    for rec in sorted(confirmed_rounds or [], key=lambda r: r.get("round", 0)):
        count = rec.get("premove_rounds")
        if isinstance(count, int) and not isinstance(count, bool):
            return {"fresh_memory": bool(rec.get("fresh_memory", True)), "premove_rounds": count,
                    "premove_stop_fp": rec.get("premove_stop_fp")}
    old = read_round_records(old_comments, bot_login)
    stop_fp = old[-1].get("diff_fp") if stopped and old else None
    return {"fresh_memory": True, "premove_rounds": len(old), "premove_stop_fp": stop_fp}


def final_budget_spent(confirmed_rounds, premove_rounds=0):
    """(spent, FINAL_BUDGET): the fixed budget, never the fix variable."""
    return final_budget_used(confirmed_rounds, premove_rounds) >= FINAL_BUDGET, FINAL_BUDGET


def round_state(confirmed, kind="fix", budget=DEFAULT_BUDGET, premove=None):
    """The `state` command's summary, the one budget check prepare, the
    hand-off and the gate's re-selection read (spec 151 FR-011). A `final`
    PR uses FINAL_BUDGET and counts the old gate's rounds (`premove`, from
    premove_state); a fix PR keeps the variable budget. `rounds_used` is
    what the hand-off reports; `round` counts shared rounds only."""
    if kind == "final":
        premove = premove or {"fresh_memory": not confirmed, "premove_rounds": 0, "premove_stop_fp": None}
        spent, budget = final_budget_spent(confirmed, premove.get("premove_rounds") or 0)
        used = final_budget_used(confirmed, premove.get("premove_rounds") or 0)
    else:
        spent, budget = budget_spent(confirmed, budget)
        used = len(confirmed)
    folded = fold_open_set(confirmed)
    out = {"rounds": len(confirmed), "rounds_used": used, "round": next_round(confirmed), "budget": budget,
           "spent": spent, "open_set": open_set(folded), "prior": folded, "confirmed": confirmed}
    if kind == "final":
        out["premove"] = dict(premove, fresh_memory=not confirmed)
    return out


# ------------------------------------------------------------ final kind ---

# The final PR's head branch names its spec directory (spec/NNN-slug).
FINAL_BRANCH_RE = re.compile(r"^spec/([0-9]{3}-[a-z0-9][a-z0-9-]*)$")
# A functional requirement's defining line in spec.md (`- **FR-001**: ...`).
REQUIREMENT_RE = re.compile(r"^\s*-\s*\*\*(FR-\d+)\*\*", re.M)


def spec_dir_of(head_branch):
    """specs/NNN-slug for a final PR's spec/NNN-slug head branch, else None."""
    match = FINAL_BRANCH_RE.match(head_branch or "")
    return "specs/" + match.group(1) if match else None


def requirement_ids(spec_text):
    """Every functional requirement id the spec defines, in order, once
    each: the purpose question covers all of them (FR-004)."""
    seen = []
    for rid in REQUIREMENT_RE.findall(spec_text or ""):
        if rid not in seen:
            seen.append(rid)
    return seen


def recover_final_purpose(series, approval=None, base_spec=None, merge_base=None):
    """The approved spec a final round is asked about (FR-003), or None for
    "no source of purpose", which forbids `clean`. A series lifecycle reads
    the spec.md the merged draft spec PR carried, verified by
    wc_approval_point (`approval` = (verdict, approved bytes, merge commit));
    a main-layout one reads spec.md at the merge base (`base_spec`). The
    branch's own spec.md and the PR description are never the source: a
    stage agent can edit the first, and the second is the author's claim."""
    if series:
        verdict, body, merge_commit = approval if isinstance(approval, tuple) else ({}, None, None)
        if body is None or (verdict or {}).get("state") in ("unreadable", "disagrees") or not merge_commit:
            return None
        text, version = body, "series-approved-merge:" + str(merge_commit)
    else:
        if base_spec is None or not merge_base:
            return None
        text, version = base_spec, "main-merge-base:" + str(merge_base)
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    if not text.strip():
        return None
    return {"text": text, "purpose_version": version, "requirements": requirement_ids(text)}


def gate_suite_result(code_run):
    """The gate suite's result on the reviewed head, for the record (FR-005):
    `passed`/`failed` with the exit code, or `missing` when no code ran."""
    cr = code_run if isinstance(code_run, dict) else {}
    gates = cr.get("gate_suite") if cr.get("status") == "staged" else None
    code = (gates or {}).get("exit") if isinstance(gates, dict) else None
    if isinstance(code, bool) or not isinstance(code, int):
        return {"result": "missing", "exit": None}
    return {"result": "passed" if code == 0 else "failed", "exit": code}


def build_final_extra(base, state, check_out, code_run, tasks_text):
    """The `final` fields finalize_round adds to the record, from staged data
    only: what prepare measured (`base`: purpose_version, approval_point,
    requirements, diff_lines, diff_fp), the pre-move carry-over from
    `state`, the gate suite's result, and the purpose question's unmet and
    deferred requirements. A requirement is deferred only when an unchecked
    `[maintainer]` task names it AND the checking job says it cannot be met
    before the merge (classify_requirements); an id the spec does not define
    is ignored."""
    base = base if isinstance(base, dict) else {}
    answers = (check_out or {}).get("answers") if isinstance(check_out, dict) else None
    answers = answers if isinstance(answers, dict) else {}
    known = set(base.get("requirements") or [])

    def ids(key):
        vals = answers.get(key) if isinstance(answers.get(key), list) else []
        return [str(v) for v in vals if isinstance(v, str) and (not known or v in known)]

    deferred, unmet = classify_requirements(ids("unmet"), tasks_text, set(ids("cannot_meet_before_merge")))
    premove = (state or {}).get("premove") or {}
    extra = {"purpose_version": base.get("purpose_version"), "approval_point": base.get("approval_point"),
             "gate_suite": gate_suite_result(code_run), "unmet": unmet, "deferred": deferred,
             "fresh_memory": bool(premove.get("fresh_memory")),
             "premove_rounds": premove.get("premove_rounds") if isinstance(premove.get("premove_rounds"), int)
             else 0}
    if premove.get("premove_stop_fp"):
        extra["premove_stop_fp"] = premove["premove_stop_fp"]
    for key in ("diff_lines", "diff_fp"):
        if base.get(key) is not None:
            extra[key] = base[key]
    return extra


def budget_spent(confirmed_rounds, budget=DEFAULT_BUDGET):
    try:
        budget = int(budget)
    except (TypeError, ValueError):
        budget = DEFAULT_BUDGET
    if budget < 1:
        budget = DEFAULT_BUDGET
    return len(confirmed_rounds) >= budget, budget


def build_handoff(pr, confirmed_rounds, budget, run_id, reviewer_commit):
    last = max(confirmed_rounds, key=lambda r: r["round"]) if confirmed_rounds else {}
    return {"schema": SCHEMA, "reviewer": REVIEWER, "kind": "handoff", "pr": pr,
            "rounds_used": len(confirmed_rounds), "budget": budget,
            "open_set": list(last.get("open_set") or []), "run_id": str(run_id),
            "reviewer_commit": reviewer_commit}


CHECK_OUTCOMES = ("upheld", "dismissed", "resolved", "confirmed")
ANSWER_VALUES = (POSITIVE, NEGATIVE, UNDETERMINABLE)


def _nonempty_str(value):
    return isinstance(value, str) and value.strip() != ""


def _opt(value, kinds):
    return value is None or (isinstance(value, kinds) and not isinstance(value, bool))


def validate_output(data, role, prior=None, candidates=None, kind="fix"):
    """Problems with one agent job's output, [] when it is well-formed.

    `role` is "find" or "check"; each has its own schema, the same one its
    --json-schema states plus the types process_round relies on. Output
    that fails is malformed, so the round is `incomplete` (FR-014), never
    a quieter verdict from a half-read output. For `check`, `prior` is the
    round's memory: every finding open in it must be evaluated by id
    (FR-010); `candidates` is the find job's output, and every candidate
    must be evaluated by key, or an unchecked one would be dismissed
    silently (FR-010)."""
    if role not in ("find", "check"):
        return ["unknown role {0!r}".format(role)]
    if not isinstance(data, dict):
        return ["output is not a JSON object"]
    problems = []
    if not isinstance(data.get("answers"), dict):
        problems.append("answers is not an object")
    if role == "find":
        items = data.get("candidates")
        if not isinstance(items, list):
            return problems + ["candidates is not a list"]
        seen_keys = set()
        for n, c in enumerate(items):
            if not isinstance(c, dict):
                problems.append("candidate {0} is not an object".format(n))
                continue
            for k in ("key", "title", "file"):
                if not _nonempty_str(c.get(k)):
                    problems.append("candidate {0} has no {1}".format(n, k))
            if _nonempty_str(c.get("key")):
                if c["key"] in seen_keys:
                    problems.append("candidate {0} repeats key {1!r}".format(n, c["key"]))
                seen_keys.add(c["key"])
            for k in ("line", "line_end"):
                if not _opt(c.get(k), int):
                    problems.append("candidate {0} {1} is not an integer".format(n, k))
            if not _opt(c.get("failing_case"), dict):
                problems.append("candidate {0} failing_case is not an object".format(n))
            if not _opt(c.get("cites"), str):
                problems.append("candidate {0} cites is not a string".format(n))
        return problems
    answers = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    for k in (("purpose",) if kind == "final" else ANSWER_KEYS):
        if kind == "final" and answers.get(k) not in FINAL_PURPOSE_VALUES:
            problems.append("purpose answer {0} is not one of {1}".format(k, "/".join(FINAL_PURPOSE_VALUES)))
        elif kind != "final" and answers.get(k) not in ANSWER_VALUES:
            problems.append("purpose answer {0} is not one of {1}".format(k, "/".join(ANSWER_VALUES)))
    if kind == "final":
        # FR-004: the requirement ids the checking job found unmet, and those
        # it says cannot be met before the merge (the deferral's second half).
        for k in ("unmet", "cannot_meet_before_merge"):
            v = answers.get(k)
            if v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                problems.append("purpose answer {0} is not a list of requirement ids".format(k))
    items = data.get("checks")
    if not isinstance(items, list):
        return problems + ["checks is not a list"]
    evaluated = set()
    open_ids = {f.get("id") for f in prior or [] if isinstance(f, dict) and f.get("status") in OPEN_STATUSES}
    for n, c in enumerate(items):
        if not isinstance(c, dict):
            problems.append("check {0} is not an object".format(n))
            continue
        # A re-check confirms or resolves an open finding (FR-010); only the
        # requester dismisses one (data-model.md transitions), round 5.
        if c.get("outcome") == "dismissed" and c.get("id") in open_ids:
            problems.append("check {0} dismisses open finding {1}: a re-check confirms or resolves "
                            "it (FR-010)".format(n, c["id"]))
        if not (_nonempty_str(c.get("id")) or _nonempty_str(c.get("key"))):
            problems.append("check {0} names neither an id nor a key".format(n))
        for k in ("id", "key", "reason"):
            if not _opt(c.get(k), str):
                problems.append("check {0} {1} is not a string".format(n, k))
        if c.get("outcome") not in CHECK_OUTCOMES:
            problems.append("check {0} outcome is not one of {1}".format(n, "/".join(CHECK_OUTCOMES)))
        for k in ("in_scope", "reachable", "cites_only_spec_docs", "needs_code_run"):
            if c.get(k) is not None and not isinstance(c.get(k), bool):
                problems.append("check {0} {1} is not a boolean".format(n, k))
        # An upheld candidate is new, so its flags must be stated. A
        # confirmed recheck may omit them: settle() keeps the previous
        # flags, and a recheck that needed missing code-run results
        # (FR-010) cannot restate them.
        if c.get("outcome") == "upheld":
            for k in ("in_scope", "reachable"):
                if not isinstance(c.get(k), bool):
                    problems.append("check {0} {1} is required (boolean) when outcome is {2}".format(
                        n, k, c.get("outcome")))
        files = c.get("files")
        if files is not None and not (isinstance(files, list) and all(isinstance(x, str) for x in files)):
            problems.append("check {0} files is not a list of strings".format(n))
        if _nonempty_str(c.get("id")):
            evaluated.add(c["id"])
    for f in prior or []:
        if (isinstance(f, dict) and f.get("status") in OPEN_STATUSES and f.get("id") not in evaluated
                and f.get("id") != APPROVAL_POINT_ID):
            problems.append("open finding {0} was not evaluated (FR-010)".format(f.get("id")))
    keys = {c.get("key") for c in items if isinstance(c, dict) and _nonempty_str(c.get("key"))}
    # A candidate is new, so its check upholds or dismisses it (data-model
    # transitions), once: a `confirmed` or `resolved` one, or a second
    # entry for the same key, would leave it dismissed without a verdict
    # on it (pass 1 of #1219's review).
    cand_keys = {c["key"] for c in candidates or [] if isinstance(c, dict) and _nonempty_str(c.get("key"))}
    seen = set()
    for n, c in enumerate(items):
        if not (isinstance(c, dict) and c.get("key") in cand_keys):
            continue
        if c.get("outcome") not in ("upheld", "dismissed"):
            problems.append("check {0} gives candidate {1!r} outcome {2!r}: a candidate is upheld or "
                            "dismissed (FR-010)".format(n, c["key"], c.get("outcome")))
        if c["key"] in seen:
            problems.append("check {0} repeats candidate {1!r} (FR-010)".format(n, c["key"]))
        seen.add(c["key"])
    for c in candidates or []:
        if isinstance(c, dict) and _nonempty_str(c.get("key")) and c["key"] not in keys:
            problems.append("candidate {0!r} was not evaluated (FR-010)".format(c["key"]))
    return problems


def read_deferred_purpose(answers, deferred):
    """(answers, note) for a `final` round (MF-005, FR-004, FR-005): a
    `negative` purpose answer whose every named requirement (the checking
    job's `unmet` and `cannot_meet_before_merge` ids) was moved to
    `deferred` (build_final_extra) is read as `upheld`, with a note saying
    so -- a deferred requirement is not a failure an implement cycle could
    fix. A `negative` answer that names no requirement, or names one that
    was not deferred, stays negative; note is "" when nothing changed."""
    answers = dict(answers or {})
    if answers.get("purpose") != "negative":
        return answers, ""
    named = set()
    for key in ("unmet", "cannot_meet_before_merge"):
        vals = answers.get(key) if isinstance(answers.get(key), list) else []
        named.update(str(v) for v in vals if isinstance(v, str) and v)
    moved = {str(r) for r in deferred or [] if isinstance(r, str)}
    if not named or not named <= moved:
        return answers, ""
    answers["purpose"] = "upheld"
    return answers, ("purpose answer negative read as upheld: every requirement it named ({0}) is "
                     "deferred to an unchecked [maintainer] task".format(", ".join(sorted(named))))


def finalize_round(state, find_out, check_out, code_run, purpose, head_sha, dismissals,
                   run_id, reviewer_commit, pr_state, agent_ok=True, pr_kind="fix", final_extra=None):
    """One round's whole record, from staged data only. Agent output is
    read as data; every status, blocking flag and the verdict is code's."""
    round_no = int(state.get("round") or 1)
    # The same per-role schema the agent jobs' validate-output step applies:
    # a malformed output is read as missing, so the round is `incomplete`.
    if validate_output(find_out, "find"):
        find_out = None
    if validate_output(check_out, "check", state.get("prior"), (find_out or {}).get("candidates"),
                       kind="final" if pr_kind == "final" else "fix"):
        check_out = None
    prior, applied, notes = apply_dismissals(state.get("prior") or [], dismissals)
    # New ids are F{round}-{n}: a round whose number an earlier finding
    # already carries would overwrite it, so the round is refused as
    # incomplete and the earlier findings stand unchanged (round 6).
    reused = sorted(str(f.get("id")) for f in prior
                    if isinstance(f, dict) and str(f.get("id") or "").startswith("F{0}-".format(round_no)))
    if reused:
        notes.append("round {0} would reuse the ids of earlier findings ({1}); nothing from this "
                     "round's agents was applied".format(round_no, ", ".join(reused)))
        find_out = check_out = None
    code_status = (code_run or {}).get("status") if (code_run or {}).get("status") == "staged" else "missing"
    agent_ok = bool(agent_ok and isinstance(find_out, dict) and isinstance(check_out, dict))
    findings, more = process_round(prior, (find_out or {}).get("candidates") or [],
                                   (check_out or {}).get("checks") or [], round_no, code_status)
    answers = dict((check_out or {}).get("answers") or {})
    if check_out is not None and pr_kind != "final":
        # FR-008(c) is answered from the staged results where code can
        # decide it, whatever the agent said.
        decided, why = check_fails_without_fix(code_run)
        if decided is not None:
            if answers.get("check_fails_without_fix") != decided:
                more.append("check_fails_without_fix is {0} by code: {1}".format(decided, why))
            answers["check_fails_without_fix"] = decided
        elif why:
            more.append("check_fails_without_fix left to the checking job: " + why)
    final = pr_kind == "final"
    unmet = []
    if final:
        findings = apply_approval_point(findings, (final_extra or {}).get("approval_point"), round_no)
        unmet = [str(x) for x in (final_extra or {}).get("unmet") or []]
        answers, why = read_deferred_purpose(answers, (final_extra or {}).get("deferred"))
        if why:
            more.append(why)
    opened = open_set(findings)
    for f in opened:
        f["blocking"] = is_blocking(f)
        f["non_blocking_rule"] = non_blocking_rule(f)
    verdict = compute_verdict(agent_ok, opened, answers, code_status, has_purpose=bool(purpose),
                              kind="final" if final else "fix", unmet=unmet)
    record = _finalize_record(round_no, pr_kind, head_sha, verdict, pr_state, purpose, answers, opened,
                              findings, applied, notes + more, reviewer_commit, run_id)
    if final:
        extra = final_extra or {}
        record["purpose"]["unmet"], record["purpose"]["deferred"] = unmet, list(extra.get("deferred") or [])
        for key in FINAL_RECORD_FIELDS:
            if extra.get(key) is not None:
                record[key] = extra[key]
        record["kind"] = "final"
    return record


APPROVAL_POINT_TITLE = "Approval point check fails"


def apply_approval_point(findings, check, round_no):
    """The deterministic approval-point finding (FR-014): fixed id, in
    scope and reachable, open while `check` says the approval-point check
    fails, resolved once it passes. Whatever an agent wrote under that id is
    discarded, so no agent output can dismiss or resolve it. `check` is
    None when it was not run (nothing is added), else {"ok": bool,
    "detail": str}; unrecoverable text is a failure, passed as ok False."""
    kept = [f for f in findings if f.get("id") != APPROVAL_POINT_ID]
    if not isinstance(check, dict):
        return kept
    failing = check.get("ok") is not True
    kept.append({"id": APPROVAL_POINT_ID, "title": APPROVAL_POINT_TITLE, "file": "spec-meta.json",
                 "status": "upheld" if failing else "resolved",
                 "reason": str(check.get("detail") or ("approval-point check fails" if failing else "check passes")),
                 "in_scope": True, "reachable": True, "claim": None, "line": None, "line_end": None,
                 "failing_case": None, "fingerprint": None, "cites": None, "possible_repeat_of": None,
                 "note": None})
    return kept


def _finalize_record(round_no, pr_kind, head_sha, verdict, pr_state, purpose, answers, opened, findings,
                     applied, notes, reviewer_commit, run_id):
    return {"schema": SCHEMA, "reviewer": REVIEWER, "pr_kind": pr_kind or "fix", "round": round_no,
            "head_sha": head_sha, "verdict": verdict, "pr_state": pr_state,
            "purpose": {"source": purpose, "version_used": (purpose or {}).get("version_used", "current"),
                        "answers": answers},
            "open_set": opened, "findings": [f for f in findings if f not in opened],
            "dismissals": applied, "notes": notes,
            "reviewer_commit": reviewer_commit, "run_id": str(run_id)}


# ------------------------------------------------- code-run and GitHub ---

# Each named-check run, and the gate suite, which has its own limit: the
# suite took 361 s on a 4-CPU runner (round 2), too close to 600 s to share
# it (round 6). The code-run step's timeout-minutes covers two named-check
# runs plus the suite (verify-shared-review-wiring.py checks the sum).
CODE_RUN_TIMEOUT = 600
GATE_SUITE_TIMEOUT = 1200
TAIL_CHARS = 4000


def discover_named_check(added_files):
    """The change's named check, found by code from the diff's ADDED files
    (never chosen by an agent, research D8): the first added test file, run
    through a fixed runner. Returns an argv list or None."""
    path = named_check_file(added_files)
    return named_check_argv(path) if path else None


def read_path_list(path):
    """The paths in a `git diff -z --name-only` list: NUL-separated and
    never C-quoted, so a non-ASCII or spaced name arrives as it is."""
    with open(path, "rb") as fh:
        raw = fh.read()
    return [p.decode("utf-8", "surrogateescape") for p in raw.split(b"\0") if p]


def named_check_argv(path):
    base = path.rsplit("/", 1)[-1]
    if re.fullmatch(r"verify-[\w.-]+\.py", base):
        return ["python3", "-I", path]
    if re.fullmatch(r"test_[\w.-]+\.py", base):
        # discover puts the file's directory on sys.path, which -I
        # otherwise leaves out.
        return ["python3", "-I", "-m", "unittest", "discover", "-v",
                "-s", path.rsplit("/", 1)[0] if "/" in path else ".", "-p", base]
    return ["bash", path]


def named_check_file(added_files, modified_files=None):
    """The path of the change's named check, or None: the first of
    named_check_candidates()."""
    found = named_check_candidates(added_files, modified_files)
    return found[0] if found else None


def named_check_candidates(added_files, modified_files=None):
    """Every file that could be the change's named check, in preference order.

    Preference order, deterministic: an ADDED file first, else a MODIFIED
    one (a fix usually extends an existing test or verify script, R1), each
    tier in sorted order. Only the first is run; with more than one, which
    file exercises the fix is a guess, so code decides nothing from its
    run (check_fails_without_fix, round 5). Its run without the fix
    overlays the PR's version of that one file on the merge-base tree, so a
    modified check runs its new case against the unfixed code.

    The change's own check is a test the change adds to exercise its fix,
    not a file it adds as test data: a path under a `fixtures` directory or
    a spec's directory is never chosen. A path component starting with `-`
    is refused, so no part of the path reads as an option to the runner."""
    found = []
    for path in sorted(added_files or []) + sorted(modified_files or []):
        parts = path.split("/")
        if ".." in parts or path.startswith("/") or any(p.startswith("-") for p in parts):
            continue
        if "fixtures" in parts[:-1] or parts[0] == "specs":
            continue
        base = path.rsplit("/", 1)[-1]
        if re.fullmatch(r"(verify-[\w.-]+|test_[\w.-]+)\.py", base) or base == "run-tests.sh":
            if path not in found:
                found.append(path)
    return found


# The PR's code runs as this throwaway system user, never as the runner's
# own user (FR-012, SC-008(b)). Being another uid is the boundary: that user
# cannot write the runner's files (the staged result, GITHUB_ENV,
# GITHUB_OUTPUT, GITHUB_STEP_SUMMARY), cannot read the runner's processes'
# environments, holds no sudo, and every process it owns, detached or not,
# is killed before the result is written.
SANDBOX_USER = "wc-code-run"
SANDBOX_ENV_PATH = "/usr/local/bin:/usr/bin:/bin"
KILL_ATTEMPTS = 50
# Processes the sandbox user may have at once (RLIMIT_NPROC counts by real
# uid), so a fork bomb cannot exhaust the runner's pids (P2).
SANDBOX_NPROC = 4096


class SandboxUnavailable(RuntimeError):
    """The code-run sandbox cannot be set up here: nothing of the PR runs."""


def _sh(argv, **kw):
    import subprocess
    kw.setdefault("stdin", subprocess.DEVNULL)
    kw.setdefault("capture_output", True)
    return subprocess.run(argv, **kw)


def sandbox_tmp_root():
    """Where the sandbox's work directory goes: the OS temp dir, which the
    sandbox user can traverse. run-local-gates.py points TMPDIR at its own
    private (0700) scratch directory and exports the OS temp dir as
    WC_OS_TMPDIR before it does (#1338); a work directory under that
    scratch directory is one the sandbox user cannot enter, so every copy
    into it fails. Only the sandbox's runner-private output directory stays
    under TMPDIR."""
    import tempfile
    return os.environ.get("WC_OS_TMPDIR") or tempfile.gettempdir()


def untraversable_ancestor(path):
    """The nearest directory above `path` that other users cannot enter
    (no o+x bit), or None when every ancestor is traversable."""
    import stat
    cur = os.path.dirname(os.path.abspath(path))
    while True:
        try:
            if not os.stat(cur).st_mode & stat.S_IXOTH:
                return cur
        except OSError:
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


class UidSandbox:
    """Runs PR code as SANDBOX_USER through passwordless sudo (GitHub-hosted
    Linux runners). Each command gets a fresh copy of the PR tree, extracted
    by the sandbox user itself so nothing is chowned by root, and writes its
    output to a runner-private file through an inherited descriptor. After
    the command, every process of the sandbox user is killed and the kill
    is confirmed before the output is read."""

    def __init__(self, user=SANDBOX_USER, origin_url=None):
        self.user = user
        self.origin_url = origin_url
        self.work = self.private = self.reviewer = None

    def _sudo(self, *argv, **kw):
        return _sh(["sudo", "-n"] + list(argv), **kw)

    def _check_host(self):
        import shutil
        if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() == 0:
            raise SandboxUnavailable("needs a non-root POSIX runner user")
        for tool in ("sudo", "tar", "env", "pkill", "ps", "install", "prlimit", "git"):
            if not shutil.which(tool):
                raise SandboxUnavailable("{0} is not installed".format(tool))
        if self._sudo("true").returncode != 0:
            raise SandboxUnavailable("passwordless sudo is not available")
        if _sh(["id", "-u", self.user]).returncode != 0:
            made = self._sudo("useradd", "--system", "--no-create-home", "--home-dir", "/nonexistent",
                              "--user-group", "--shell", "/usr/sbin/nologin", self.user)
            if made.returncode != 0:
                raise SandboxUnavailable("could not create " + self.user)
        groups = _sh(["id", "-nG", self.user]).stdout.decode().split()
        if groups != [self.user]:
            raise SandboxUnavailable("{0} is in groups {1}".format(self.user, groups))
        listed = self._sudo("-l", "-U", self.user)
        if b"not allowed" not in listed.stdout + listed.stderr:
            raise SandboxUnavailable(self.user + " may run sudo")

    def open(self, pr_tree, reviewer_tree):
        import shutil
        import tempfile
        self._check_host()
        self.pr_tree = pr_tree
        # work/: runner-owned 0755, so the sandbox user can enter but never
        # create, rename or remove an entry in it, under a parent it can
        # traverse (sandbox_tmp_root). private/: runner-only, under TMPDIR.
        self.work = tempfile.mkdtemp(prefix="wc-code-run-", dir=sandbox_tmp_root())
        os.chmod(self.work, 0o755)
        blocked = untraversable_ancestor(self.work)
        if blocked:
            raise SandboxUnavailable("{0} cannot enter {1}, which holds the sandbox work "
                                     "directory; set WC_OS_TMPDIR to a temp dir other users "
                                     "can traverse".format(self.user, blocked))
        self.private = tempfile.mkdtemp(prefix="wc-code-run-out-")
        # The default branch's gate runner: readable, never writable, by the
        # sandbox user, so the named check cannot rewrite it.
        self.reviewer = os.path.join(self.work, "reviewer")
        shutil.copytree(reviewer_tree, self.reviewer, symlinks=True)
        for root, dirs, files in os.walk(self.reviewer):
            for name in dirs:
                os.chmod(os.path.join(root, name), 0o755)
            for name in files:
                path = os.path.join(root, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o755 if os.access(path, os.X_OK) else 0o644)
        os.chmod(self.reviewer, 0o755)
        self._kill_all()
        return self

    def gate_runner(self):
        return os.path.join(self.reviewer, ".github", "scripts", "run-local-gates.py")

    def live_pids(self):
        """Processes of the sandbox user that can still run code. A zombie
        (state Z) is dead and only waits to be reaped by its new parent,
        which a container's bare PID 1 may never do, so it does not count.
        Matched by effective OR real uid (-u, -U), so a sandbox process
        running a setuid program is still listed."""
        listed = self._sudo("ps", "-o", "pid=,stat=", "-u", self.user, "-U", self.user)
        if listed.returncode not in (0, 1):
            raise SandboxUnavailable("cannot list the processes of " + self.user)
        live = []
        for line in listed.stdout.decode("utf-8", "replace").splitlines():
            parts = line.split()
            if len(parts) == 2 and not parts[1].startswith("Z"):
                live.append(int(parts[0]))
        return live

    def _kill_all(self):
        import time
        for _ in range(KILL_ATTEMPTS):
            # -u matches the effective uid only, -U the real uid only.
            self._sudo("pkill", "-KILL", "-u", self.user)
            self._sudo("pkill", "-KILL", "-U", self.user)
            if not self.live_pids():
                return
            time.sleep(0.1)
        raise SandboxUnavailable("processes of {0} survived the kill".format(self.user))

    def _fresh_tree(self, n, src=None, overlay=()):
        """A fresh copy of `src` (the PR tree by default), owned by the
        sandbox user, with each path in `overlay` copied over it from the
        PR tree, and made a git repository."""
        import subprocess
        tree = os.path.join(self.work, "tree-{0}".format(n))
        home = os.path.join(self.work, "home-{0}".format(n))
        for path in (tree, home):
            if self._sudo("install", "-d", "-o", self.user, "-g", self.user, "-m", "0700", path).returncode:
                raise SandboxUnavailable("could not create " + path)
        copies = [(src or self.pr_tree, ["."])]
        if overlay:
            copies.append((self.pr_tree, ["--"] + list(overlay)))
        for root, members in copies:
            pack = subprocess.Popen(["tar", "-C", root, "-cf", "-"] + members, stdout=subprocess.PIPE)
            unpack = self._sudo("-u", self.user, "--", "tar", "-C", tree, "-xf", "-", stdin=pack.stdout)
            pack.stdout.close()
            if pack.wait() != 0 or unpack.returncode != 0:
                raise SandboxUnavailable("could not copy a tree for " + self.user)
        self._git_init(tree, home)
        return tree, home

    def _git_init(self, tree, home):
        """The copy is an archive with no .git, and gates that find the
        repository root through git (git rev-parse --show-toplevel) read
        `/` without one (A4). The sandbox user makes it a repository with
        one commit, so the root resolves to the copy, and gives it the
        repository's own URL as `origin` for gates that read OWNER/NAME from
        the remote (provision-e2e-target.sh). Nothing is fetched or pushed,
        no credential is configured and no hook runs."""
        git = ["sudo", "-n", "-u", self.user, "--", "env", "-i", "PATH=" + SANDBOX_ENV_PATH,
               "HOME=" + home, "LANG=C.UTF-8", "GIT_CONFIG_NOSYSTEM=1",
               "git", "-C", tree, "-c", "init.defaultBranch=main", "-c", "user.name=" + self.user,
               "-c", "user.email={0}@localhost".format(self.user), "-c", "commit.gpgsign=false",
               "-c", "core.hooksPath=/dev/null"]
        steps = [["init", "-q"], ["add", "-A"], ["commit", "-q", "--no-verify", "--allow-empty",
                                                 "-m", "code-run tree"]]
        if self.origin_url:
            steps.append(["remote", "add", "origin", self.origin_url])
        for args in steps:
            if _sh(git + args).returncode != 0:
                raise SandboxUnavailable("could not make the PR tree a git repository")

    def run(self, argv, timeout, n, src=None, overlay=()):
        import subprocess
        tree, home = self._fresh_tree(n, src, overlay)
        log = os.path.join(self.private, "out-{0}.log".format(n))
        env = ["PATH=" + SANDBOX_ENV_PATH, "HOME=" + home, "TMPDIR=" + home,
               "LANG=C.UTF-8", "PYTHONDONTWRITEBYTECODE=1"]
        with open(log, "wb") as fh:
            proc = subprocess.Popen(["sudo", "-n", "-u", self.user, "--", "prlimit",
                                     "--nproc={0}:{0}".format(SANDBOX_NPROC), "--",
                                     "env", "-i", "-C", tree]
                                    + env + list(argv),
                                    stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT)
            timed_out = False
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out, code = True, 124
            # Detached and background processes die here, before anything
            # is read: none outlives the command.
            self._kill_all()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self._sudo("kill", "-KILL", str(proc.pid))
                proc.wait(timeout=30)
        with open(log, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - TAIL_CHARS * 4))
            out = fh.read().decode("utf-8", "replace")
        if timed_out:
            out += "\ntimed out after {0}s".format(timeout)
        self._sudo("rm", "-rf", "--one-file-system", tree, home)
        return {"exit": code, "output_tail": out[-TAIL_CHARS:]}

    def close(self):
        """Kill and clean up whatever went wrong before (P2): an OSError
        from a fork that failed, or any other exception, still gets the
        kill attempted and the copies removed, and close never raises."""
        import shutil
        if self.work:
            try:
                self._kill_all()
            except Exception:  # noqa: BLE001 -- close must not raise
                pass
            try:
                self._sudo("rm", "-rf", "--one-file-system", self.work)
            except Exception:  # noqa: BLE001
                pass
        if self.private:
            shutil.rmtree(self.private, ignore_errors=True)


def stage_code_run(pr_tree, reviewer_tree, added_files, timeout=CODE_RUN_TIMEOUT, sandbox=None,
                   base_tree=None, origin_url=None, modified_files=None, gate_timeout=GATE_SUITE_TIMEOUT):
    """The two kinds of PR code the code-run job may run, nothing else, all
    inside `sandbox` (UidSandbox by default): the change's named check, on
    the PR tree and again without the fix (FR-008(c): on `base_tree`, the
    merge-base tree, with only the named check's own file taken from the
    PR), and the default branch's gate runner against the PR tree. Their
    exit codes are staged as data. When the sandbox cannot be set up, or a
    process survives it, nothing is staged: `missing`, never an unisolated
    run (FR-012)."""
    pr_tree, reviewer_tree = os.path.abspath(pr_tree), os.path.abspath(reviewer_tree)
    box = sandbox if sandbox is not None else UidSandbox(origin_url=origin_url)
    candidates = named_check_candidates(added_files, modified_files)
    path = candidates[0] if candidates else None
    argv = named_check_argv(path) if path else None
    try:
        box.open(pr_tree, reviewer_tree)
        named = box.run(argv, timeout, 1) if argv else None
        without = None
        if argv and base_tree and os.path.isdir(base_tree):
            without = box.run(argv, timeout, 3, src=os.path.abspath(base_tree), overlay=[path])
        gates = box.run(["python3", "-I", box.gate_runner()], gate_timeout, 2)
    except Exception as exc:  # noqa: BLE001 -- any failure is `missing`, never a crash (P2)
        return {"status": "missing", "reason": "code-run sandbox: {0}: {1}".format(
            type(exc).__name__, exc)[:500]}
    finally:
        box.close()
    tier = None if not path else ("added" if path in (added_files or []) else "modified")
    return {"status": "staged", "named_check": named, "named_check_tier": tier,
            "named_check_file": path, "named_check_candidates": candidates,
            "named_check_without_fix": without, "gate_suite": gates}


def check_fails_without_fix(code_run):
    """FR-008(c) from the staged results, where code can decide it:
    (answer, why), or (None, None) to leave the answer to the check agent.

    Missing results, no named check, no run without the fix, or a run that
    timed out (124) or could not start (127) is not determinable; an
    ADDED named check that passes without the fix (exit 0) is negative,
    while a MODIFIED one that passes there is left to the agent, with a
    note, because the fix may change that file or a fixture it reads. Any
    other
    failure without the fix is for the agent to judge from the output: it
    is positive only if the check fails for the reason the fix addresses,
    not because a helper the PR also adds is absent. With more than one
    candidate check, the added one that ran is a guess: its passing says
    nothing about the others, which did not run, so that is not
    determinable rather than negative (round 5)."""
    if (code_run or {}).get("status") != "staged":
        return UNDETERMINABLE, "code-run results missing"
    if not code_run.get("named_check"):
        return UNDETERMINABLE, "the change adds or changes no named check"
    without = code_run.get("named_check_without_fix")
    if not isinstance(without, dict) or not isinstance(without.get("exit"), int):
        return UNDETERMINABLE, "the named check was not run without the fix"
    if without["exit"] == 0:
        if code_run.get("named_check_tier") == "modified":
            # A modified check can be a file the fix itself changes, or read
            # a fixture the overlay leaves at the fixed version, so passing
            # on the overlay tree is no evidence (N1): the agent judges.
            return None, ("the modified named check passes on the merge-base tree with its own "
                          "file overlaid; the fix may change that file or a fixture it reads, so "
                          "the checking job's answer stands")
        candidates = code_run.get("named_check_candidates") or []
        if len(candidates) > 1:
            return UNDETERMINABLE, ("the added named check passes without the fix, but {0} files could be "
                                    "the change's named check and only the first in preference order "
                                    "ran".format(len(candidates)))
        return NEGATIVE, "the named check passes without the fix"
    if without["exit"] in (124, 127):
        return UNDETERMINABLE, "the named check without the fix timed out or could not start"
    return None, None


LINK_NOTE = "symlink to: {0}\n"


def neutralise_links(root):
    """Replace every symbolic link under `root` with a plain file naming its
    target, and return how many were replaced (A1).

    `git archive | tar -x` writes a PR's symlinks out as symlinks, and
    actions/upload-artifact resolves a symlink to its target's content. A
    link to /proc/self/environ would upload the uploading step's runtime
    token; a link into the runner's _temp would upload that directory. So
    no tree leaves prepare with a link in it: a directory link is
    unlinked, never descended. The target is kept as data, so a reviewer
    still sees what the PR committed."""
    replaced = 0
    for top, dirs, files in os.walk(root, topdown=True, followlinks=False):
        for name in list(dirs) + list(files):
            path = os.path.join(top, name)
            if not os.path.islink(path):
                continue
            target = os.readlink(path)
            os.unlink(path)
            with open(path, "w", encoding="utf-8", errors="replace") as fh:
                fh.write(LINK_NOTE.format(target))
            replaced += 1
            if name in dirs:
                dirs.remove(name)
    return replaced


def links_under(root):
    """Every symbolic link left under `root` (lstat, never followed)."""
    found = []
    for top, dirs, files in os.walk(root, topdown=True, followlinks=False):
        for name in dirs + files:
            if os.path.islink(os.path.join(top, name)):
                found.append(os.path.join(top, name))
    return found


# Names Claude Code would load from a tree as instructions or settings
# (memory files, the .claude/ directory with its settings, rules, skills,
# agents and commands, and project MCP servers). Compared case-insensitively.
AGENT_CONFIG_NAMES = ("claude.md", "claude.local.md", ".claude", ".mcp.json")
AS_DATA = ".as-data"


def _agent_loadable(name):
    return name.lower() in AGENT_CONFIG_NAMES


def defuse_agent_config(root):
    """Rename, at every depth under `root`, everything an agent could load
    as its own configuration, so the PR's files reach the find and check
    agents only as data (P1, FR-027). The content stays readable under a
    `.as-data` name; a name already taken (a PR may ship one) gets a
    numbered suffix. Returns the renamed paths, relative to `root`."""
    renamed = []
    for top, dirs, files in os.walk(root, topdown=True, followlinks=False):
        for name in list(dirs) + list(files):
            if not _agent_loadable(name):
                continue
            src = os.path.join(top, name)
            dst, n = src + AS_DATA, 1
            while os.path.lexists(dst):
                n += 1
                dst = "{0}{1}-{2}".format(src, AS_DATA, n)
            os.rename(src, dst)
            renamed.append(os.path.relpath(src, root))
            if name in dirs:
                # Walk on into the renamed directory: a .claude/ can hold
                # its own CLAUDE.md, .mcp.json or .claude/ (round 5).
                dirs[dirs.index(name)] = os.path.basename(dst)
    return renamed


def agent_config_left(root):
    """Everything under `root` an agent could still load (never followed)."""
    found = []
    for top, dirs, files in os.walk(root, topdown=True, followlinks=False):
        found += [os.path.join(top, name) for name in dirs + files if _agent_loadable(name)]
    return found


def write_private(path, text):
    """The staged result, written by the runner once the sandbox user has
    no process left, mode 0600."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)


def confirmed_from_github(pr, bot_login, default_branch, repository, gh, gh_runs=None, gh_zip=None):
    """Round records of `pr` that confirm_record() accepts, oldest first.
    `gh(args)` returns parsed JSON for a `gh api` path (None on failure,
    which fails the record closed). `gh_runs` reads the Actions run and
    its artifacts: the job's own token, since the App is granted no
    Actions permission (docs/setup.md); it defaults to `gh`. `gh_zip`
    downloads an artifact's zip with that same token (fetch_run_facts).

    An artifact that cannot be read takes fetch_run_facts' two paths here
    too. A failed download raises GhReadError, and the round stops before
    it records anything, as a failed run read already does. An artifact
    that is gone (expired after its 90 days, deleted, 404/410) leaves its
    record unconfirmed, so the loop drops it exactly as it drops any other
    unconfirmed record: next_round stays one past the highest confirmed
    round, the round's budget is refunded, and its findings leave the fold.
    The next round's find pass reviews the code again, so a dropped round
    loses no defect the code still has."""
    gh_runs = gh_runs or gh
    comments = gh(["repos/{0}/issues/{1}/comments".format(repository, pr), "--paginate", "--slurp"])
    if comments is None:
        raise GhReadError("comments read failed")
    flat = [c for page in comments for c in (page if isinstance(page, list) else [page])]
    confirmed = []
    for record in parse_records(flat, bot_login):
        run_id = str(record.get("run_id") or "")
        if not run_id.isdigit():
            continue
        run = fetch_run_facts(repository, run_id, gh_runs, gh_zip)
        if run is not None and confirm_record(record, run, default_branch, repository):
            confirmed.append(record)
    return confirmed


def premove_from_github(pr, bot_login, repository, confirmed, stopped=False, gh=None):
    """premove_state for a `final` PR read from GitHub: the old gate's round
    records are its reviews on the PR, read for their COUNT only, never as
    memory (FR-010). The one read both the `state` command and the
    lifecycle gate (wc_lifecycle_final_round) use, so the budget they see is
    the same. Raises GhReadError when the reviews cannot be read."""
    reviews = (gh or _gh_api)(["repos/{0}/pulls/{1}/reviews".format(repository, pr), "--paginate", "--slurp"])
    if reviews is None:
        raise GhReadError("the pull request's reviews could not be read")
    flat = [r for page in reviews for r in (page if isinstance(page, list) else [page])]
    return premove_state(flat, bot_login, confirmed, stopped=stopped)


def fetch_run_facts(repository, run_id, gh_runs, gh_zip=None):
    """The Actions API's facts for run `run_id`, shaped as confirm_record()
    reads them; None when the run does not exist (a real 404, so the record
    it backs is unconfirmed). Raises GhReadError when the run or its
    artifacts cannot be read, so no caller counts a failed read as a
    missing run. The one home of this read: wc_merge_evidence.py calls it
    too.

    `artifact_verdicts` maps each `shared-review-<head>` artifact to the
    verdict of the record inside it (`artifact_purposes` to its
    artifact_purpose()), which `gh_zip(args)` (the artifact's
    zip as bytes) downloads. The verdict is None when the artifact is gone:
    listed as expired, a 404 or 410 on download, no zip reader given, or a
    zip with no well-formed record. A record whose artifact verdict is None
    never confirms. Any other failed download raises GhReadError."""
    try:
        run = gh_runs(["repos/{0}/actions/runs/{1}".format(repository, run_id)])
    except GhNotFound:
        return None
    arts = gh_runs(["repos/{0}/actions/runs/{1}/artifacts".format(repository, run_id)])
    if not isinstance(run, dict) or arts is None:
        raise GhReadError("run or artifacts read failed for run " + run_id)
    run = dict(run)
    run["repository"] = (run.get("repository") or {}).get("full_name") or repository
    listed = [a for a in (arts or {}).get("artifacts", []) if isinstance(a, dict)]
    run["artifacts"] = [a.get("name") for a in listed]
    # Oldest first, so of two same-named artifacts (a re-run's attempts)
    # the newest one's verdict is kept: the re-run's record is the one
    # latest_round prefers.
    heads = sorted((a for a in listed if HEAD_ARTIFACT_RE.match(str(a.get("name") or ""))),
                   key=lambda a: (str(a.get("created_at") or ""), int(a["id"]) if str(a.get("id")).isdigit() else 0))
    run["artifact_verdicts"], run["artifact_purposes"] = {}, {}
    for art in heads:
        read = _read_artifact_purpose(repository, art, gh_zip)
        run["artifact_verdicts"][art["name"]] = (read or {}).get("verdict")
        run["artifact_purposes"][art["name"]] = read
    run["referenced_workflows"] = [w.get("path") for w in run.get("referenced_workflows") or []]
    return run


def _read_artifact_purpose(repository, artifact, gh_zip):
    """artifact_purpose() of one listed confirmation artifact; None when it
    is gone, GhReadError when the download failed for any other reason."""
    art_id = str(artifact.get("id") or "")
    if artifact.get("expired") or gh_zip is None or not art_id.isdigit():
        return None
    path = "repos/{0}/actions/artifacts/{1}/zip".format(repository, art_id)
    try:
        data = gh_zip([path])
    except GhNotFound:
        return None
    if not isinstance(data, (bytes, bytearray)):
        raise GhReadError("artifact download failed for " + str(artifact.get("name")))
    return artifact_purpose(bytes(data), artifact.get("name"))


class GhReadError(RuntimeError):
    """A GitHub read failed: the round stops rather than counting zero."""


class GhNotFound(GhReadError):
    pass


# A 404, or the 410 GitHub answers for an expired artifact's download.
_NOT_FOUND_RE = re.compile(r"\(HTTP 404\)|\(HTTP 410\)|^gh: Not Found", re.M)


def _gh_api(args, token=None):
    """`token`, when given, replaces GH_TOKEN for this one call."""
    import subprocess
    env = dict(os.environ, GH_TOKEN=token) if token else None
    proc = subprocess.run(["gh", "api"] + args, capture_output=True, text=True, encoding="utf-8", env=env)
    if proc.returncode != 0:
        if _NOT_FOUND_RE.search(proc.stderr or ""):
            raise GhNotFound(args[0])
        return None
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return None


def _gh_zip(args, token=None):
    """_gh_api for a binary response (an artifact's zip): the bytes, None on
    failure, GhNotFound on a 404 or 410."""
    import subprocess
    env = dict(os.environ, GH_TOKEN=token) if token else None
    proc = subprocess.run(["gh", "api"] + args, capture_output=True, env=env)
    if proc.returncode != 0:
        if _NOT_FOUND_RE.search((proc.stderr or b"").decode("utf-8", "replace")):
            raise GhNotFound(args[0])
        return None
    return proc.stdout


# ------------------------------------------------------------------ CLI ---

def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def approval_view(spec_dir, pr_tree, approval_point=None):
    """(series, (verdict, approved bytes, merge commit) or None, check) for a
    final PR, read with wc_approval_point from inside the PR tree, the one
    home of the approval-point rules. `check` is the approval-point
    finding's input (apply_approval_point): None for a main-layout
    lifecycle, else {"ok", "detail"}; a read that fails is a failing check,
    never a passing one (FR-014)."""
    ap = approval_point
    if ap is None:
        import wc_approval_point as ap  # noqa: E402 -- only a final round needs it
    a = argparse.Namespace(spec_dir=spec_dir, fixture=None, spec_prefix=ap.SPEC_PREFIX,
                           draft_prefix=ap.DRAFT_PREFIX, round="?")
    cwd = os.getcwd()
    os.chdir(pr_tree)
    try:
        try:
            meta = ap.read_meta(spec_dir)
        except (OSError, ValueError):
            meta = {}
        meta = meta if isinstance(meta, dict) else {}
        try:
            series = meta.get("layout") == "series" or ap.find_merged_draft(ap.slug_of(spec_dir), a) is not None
        except Exception as exc:  # noqa: BLE001 -- unknown layout: no source, failing check
            return True, None, {"ok": False, "detail": "approval point unreadable: {0}".format(exc)[:300]}
        if not series:
            return False, None, None
        try:
            verdict, body, _cur = ap.compute(a)
            finding = ap.review_finding(verdict, spec_dir, "?")
        except Exception as exc:  # noqa: BLE001 -- a failed read is a failing check, never a failed step
            return True, None, {"ok": False, "detail": "approval point unreadable: {0}".format(exc)[:300]}
        approval = meta.get("approval") if isinstance(meta.get("approval"), dict) else {}
        check = {"ok": finding is None,
                 "detail": finding["title"] if finding else "approval point unchanged or justified"}
        return True, (verdict, body, approval.get("merge_commit")), check
    finally:
        os.chdir(cwd)


def final_prepare(args, view=approval_view):
    """prepare's `final` inputs (FR-003, FR-004, FR-008, FR-014): the
    approved spec as the purpose, its requirement ids, the approval-point
    check, the PR's tasks.md and the reviewed head's diff size and
    fingerprint (wc_convergence's own functions; omitted when git cannot
    measure them). Writes them under --out-dir; always exits 0, since a
    missing purpose is a verdict (`undetermined`), not a failed step."""
    from wc_convergence import diff_fingerprint, recorded_diff_lines
    spec_dir = spec_dir_of(args.head_branch)
    out = args.out_dir
    base = {"spec_dir": spec_dir, "purpose_version": None, "approval_point": None, "requirements": []}
    purpose, tasks_text = None, ""
    if spec_dir:
        series, approval, check = view(spec_dir, args.pr_tree)
        base["approval_point"] = check
        base_spec = None
        if not series:
            import subprocess
            got = subprocess.run(["git", "show", "{0}:{1}/spec.md".format(args.merge_base, spec_dir)],
                                 cwd=args.git_dir, capture_output=True)
            base_spec = got.stdout if got.returncode == 0 else None
        purpose = recover_final_purpose(series, approval, base_spec, args.merge_base)
        try:
            with open(os.path.join(args.pr_tree, spec_dir, "tasks.md"), encoding="utf-8") as fh:
                tasks_text = fh.read()
        except OSError:
            tasks_text = ""
    if purpose:
        base["purpose_version"] = purpose["purpose_version"]
        base["requirements"] = purpose["requirements"]
    lines = recorded_diff_lines(args.base_ref, args.head_sha, args.git_dir)
    fp = diff_fingerprint(args.base_ref, args.head_sha, args.git_dir)
    if lines is not None:
        base["diff_lines"] = lines
    if fp is not None:
        base["diff_fp"] = fp
    with open(os.path.join(out, "final-base.json"), "w", encoding="utf-8") as fh:
        json.dump(base, fh)
    with open(os.path.join(out, "requirements.json"), "w", encoding="utf-8") as fh:
        json.dump(base["requirements"], fh)
    with open(os.path.join(out, "final-tasks.md"), "w", encoding="utf-8") as fh:
        fh.write(tasks_text)
    with open(os.path.join(out, "purpose.json"), "w", encoding="utf-8") as fh:
        json.dump({"type": "spec", "ref": spec_dir, "version_used": purpose["purpose_version"]}
                  if purpose else None, fh)
    with open(os.path.join(out, "purpose.md"), "w", encoding="utf-8") as fh:
        fh.write(purpose["text"] if purpose else "no source of purpose\n")
    print(json.dumps({"spec_dir": spec_dir, "purpose_version": base["purpose_version"],
                      "requirements": len(base["requirements"])}))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("guard")
    g.add_argument("--ref"); g.add_argument("--default-branch"); g.add_argument("--kind")
    g.add_argument("--paused", default="")
    g.add_argument("--gate-paused", default="")
    g.add_argument("--dismissals", default=None)
    # The workflow's form: the name of an environment variable holding the
    # dismissals, so no value is ever parsed as an option (pass 2 of #1219).
    g.add_argument("--dismissals-env", default=None, metavar="NAME")
    p = sub.add_parser("prepare")
    p.add_argument("--pr", required=True); p.add_argument("--body-file", required=True)
    p.add_argument("--title-file", default=None)
    p.add_argument("--head-branch", default=""); p.add_argument("--labels", default="")
    p.add_argument("--repository", default=None)
    npn = sub.add_parser("no-purpose-note")
    npn.add_argument("--type", default=""); npn.add_argument("--ref", default="")
    s = sub.add_parser("state")
    s.add_argument("--pr", required=True); s.add_argument("--bot-login", required=True)
    s.add_argument("--default-branch", required=True); s.add_argument("--repository", required=True)
    s.add_argument("--budget", default=str(DEFAULT_BUDGET))
    s.add_argument("--kind", default="fix")
    # The old gate stopped this PR as not converging (its review_gate
    # marker); only then is the stop's diff fingerprint carried (FR-010).
    s.add_argument("--premove-stopped", default="")
    fp = sub.add_parser("final-prepare")
    fp.add_argument("--head-branch", required=True); fp.add_argument("--pr-tree", required=True)
    fp.add_argument("--git-dir", required=True); fp.add_argument("--merge-base", required=True)
    fp.add_argument("--base-ref", required=True); fp.add_argument("--head-sha", required=True)
    fp.add_argument("--out-dir", required=True)
    fx = sub.add_parser("final-extra")
    for name in ("base", "state", "check", "code-run", "tasks"):
        fx.add_argument("--" + name, default=None)
    c = sub.add_parser("code-run")
    c.add_argument("--pr-tree", required=True); c.add_argument("--reviewer-tree", required=True)
    c.add_argument("--added-files", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--base-tree", default=None)
    c.add_argument("--origin-url", default=None)
    c.add_argument("--modified-files", default=None)
    r = sub.add_parser("record")
    r.add_argument("--input", required=True)
    r.add_argument("--handoff", action="store_true")
    f = sub.add_parser("finalize")
    for name in ("state", "find", "check", "code-run", "purpose", "dismissals"):
        f.add_argument("--" + name, default=None)
    f.add_argument("--head-sha", required=True); f.add_argument("--run-id", required=True)
    f.add_argument("--reviewer-commit", required=True); f.add_argument("--pr-state", default="open")
    f.add_argument("--pr-kind", default="fix")
    f.add_argument("--final-extra", default=None)
    da = sub.add_parser("defuse-agent-config")
    da.add_argument("--root", required=True)
    nl = sub.add_parser("neutralise-links")
    nl.add_argument("--root", required=True)
    v = sub.add_parser("validate-output")
    v.add_argument("--input", required=True)
    v.add_argument("--role", required=True, choices=("find", "check"))
    v.add_argument("--memory", default=None)
    v.add_argument("--find", default=None)
    v.add_argument("--kind", default="fix")
    args = parser.parse_args(argv)
    if args.cmd == "guard":
        dismissals, refusal = parse_dismissals(
            os.environ.get(args.dismissals_env) if args.dismissals_env else args.dismissals)
        ok, reason = (False, refusal) if refusal else guard(args.ref, args.default_branch, args.kind,
                                                            args.paused, dismissals, args.gate_paused)
        print(json.dumps({"proceed": ok, "reason": reason}))
        # A refusal is a decision, not a failure: the workflow reads `proceed`.
        return 0
    if args.cmd == "prepare":
        with open(args.body_file, encoding="utf-8") as fh:
            body = fh.read()
        title = None
        if args.title_file:
            with open(args.title_file, encoding="utf-8") as fh:
                title = fh.read()
        labels = [x for x in args.labels.split(",") if x]
        print(json.dumps({"kind": derive_kind(args.head_branch, labels),
                          "purpose_source": resolve_purpose_source(args.pr, body, args.repository, title)}))
        return 0
    if args.cmd == "no-purpose-note":
        print(no_purpose_warning(args.type, args.ref))
        return 0
    if args.cmd == "finalize":
        def opt(path):
            try:
                return _load(path) if path else None
            except (OSError, ValueError):
                return None
        record = finalize_round(opt(args.state) or {}, opt(args.find), opt(args.check), opt(args.code_run),
                                opt(args.purpose), args.head_sha,
                                (lambda d: d if isinstance(d, list) else [])(opt(args.dismissals)),
                                args.run_id, args.reviewer_commit, args.pr_state,
                                pr_kind=args.pr_kind, final_extra=opt(args.final_extra))
        print(build_record(record))
        return 0
    if args.cmd == "state":
        # Comments are read with GH_TOKEN (the read-only App token); runs and
        # artifacts with RUN_TOKEN (the job's github.token, actions: read).
        # A missing RUN_TOKEN fails the round closed rather than falling
        # back to an App token that cannot read Actions.
        run_token = os.environ.get("RUN_TOKEN") or ""
        if not run_token:
            print("state: RUN_TOKEN is not set; cannot read earlier rounds' runs", file=sys.stderr)
            return 1
        confirmed = confirmed_from_github(args.pr, args.bot_login, args.default_branch,
                                          args.repository, _gh_api,
                                          lambda a: _gh_api(a, token=run_token),
                                          lambda a: _gh_zip(a, token=run_token))
        premove = None
        if args.kind == "final":
            try:
                premove = premove_from_github(args.pr, args.bot_login, args.repository, confirmed,
                                              stopped=_switch_on(args.premove_stopped))
            except GhReadError:
                print("state: the pull request's reviews could not be read", file=sys.stderr)
                return 1
        print(json.dumps(round_state(confirmed, args.kind, args.budget, premove)))
        return 0
    if args.cmd == "final-prepare":
        return final_prepare(args)
    if args.cmd == "final-extra":
        def opt_json(path):
            try:
                return _load(path) if path else None
            except (OSError, ValueError):
                return None
        try:
            with open(args.tasks, encoding="utf-8") as fh:
                tasks_text = fh.read()
        except (OSError, TypeError):
            tasks_text = ""
        print(json.dumps(build_final_extra(opt_json(args.base), opt_json(args.state), opt_json(args.check),
                                           opt_json(args.code_run), tasks_text)))
        return 0
    if args.cmd == "code-run":
        added = read_path_list(args.added_files)
        modified = read_path_list(args.modified_files) if args.modified_files else []
        write_private(args.out, json.dumps(stage_code_run(args.pr_tree, args.reviewer_tree, added,
                                                         base_tree=args.base_tree,
                                                         origin_url=args.origin_url,
                                                         modified_files=modified)))
        return 0
    if args.cmd == "defuse-agent-config":
        renamed = defuse_agent_config(args.root)
        left = agent_config_left(args.root)
        print(json.dumps({"renamed": len(renamed), "left": [os.path.relpath(x, args.root) for x in left]}))
        return 1 if left else 0
    if args.cmd == "neutralise-links":
        replaced = neutralise_links(args.root)
        left = links_under(args.root)
        print(json.dumps({"replaced": replaced, "left": len(left)}))
        return 1 if left else 0
    if args.cmd == "validate-output":
        try:
            data = _load(args.input)
        except (OSError, ValueError):
            data = None
        prior, problems = None, []
        if args.memory:
            try:
                prior = _load(args.memory).get("prior")
            except (OSError, ValueError, AttributeError):
                problems.append("the round's memory could not be read")
        candidates = None
        if args.find:
            try:
                candidates = _load(args.find).get("candidates")
            except (OSError, ValueError, AttributeError):
                problems.append("the find output could not be read")
        problems += validate_output(data, args.role, prior, candidates,
                                    kind="final" if args.kind == "final" else "fix")
        print(json.dumps({"ok": not problems, "problems": problems}))
        return 1 if problems else 0
    print(build_record(_load(args.input), handoff=args.handoff))
    return 0


if __name__ == "__main__":
    sys.exit(main())
