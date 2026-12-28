#!/usr/bin/env python3
"""The one home of the decided-alert register refusal (spec 138 FR-011,
FR-011b to FR-011d; constitution 3.1.0, Principle X).

WHY THIS EXISTS
---------------
An entry in the decided-alert register, `.github/decided-alert-classes.json`,
takes effect only on the owner's word, as an amendment to the constitution
does (owner decision, 2026-12-01). So no bot merge may land a pull request
that touches it: neither the board loop's fix-PR merge nor its Spec Kit bump
merge (board_merge.py), nor the lifecycle review gate's auto-merge
(lifecycle_merge_preconditions.py). Both read the path, the rename rule and
the whole-file-list rule from here, never from a copy: the board loop's
`snapshot_complete` decides its files list through whole_file_list() too.

- A pull request touches the register when one of its changed files has the
  register's path, or was renamed from it (REST `previous_filename`, carried
  as `previousPath`): a rename to or from the path counts.
- The lifecycle review gate fails the condition when the changed-file list
  cannot be read in full (whole_file_list()). The board loop's own
  `snapshot_complete` condition, which reads whole_file_list() for its
  files, already refuses a partial snapshot before this one is read.
- principle_x_names_register() is the parity check FR-011d asks for, the
  same shape spec 119 chose for its hold label: the lifecycle auto-merge
  refuses while Principle X on the default branch does not name the
  register refusal among the lifecycle merge's gates, so the code never
  enforces a merge condition the constitution does not name for that class.
  The literal is the lifecycle gate's own clause: Principle X also names the
  register for the board loop's merges and under "What stays human", and
  neither of those names it as a lifecycle gate. Principle X is read only through
  wc_constitution.principle_section().

The register path is a fixed path in this repository, not a setting: a
published stage may not read `vars.*` (constitution VII), and no stage input
carries it.

It is also the one home of the register's format (read_register(),
validate_register()) and of the verdicts file the dismissal workflow's
`preconditions` job hands its `dismiss` job (verdicts_document(),
read_verdicts()), so the two halves of the dismissal
(decided_alert_preconditions.py, dismiss_decided_alerts.py) read the
register the same way and agree on the file between them
(specs/138-auto-dismiss-decided-alerts/data-model.md).
"""
import hashlib
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wc_alert_location  # noqa: E402
import wc_constitution  # noqa: E402
import wc_json_lines  # noqa: E402
from wc_constitution import CONSTITUTION_PATH  # noqa: E402,F401

REGISTER_PATH = ".github/decided-alert-classes.json"
# The lifecycle gate clause Principle X carries once the amendment (#1451,
# constitution 3.1.0) is on the default branch. Only that clause has it: the
# board-loop sentence and "What stays human" say "touches the decided-alert
# register", which a check for the bare name would accept.
PRINCIPLE_X_PHRASE = "does not touch the decided-alert register"


def file_entry(rest_file):
    """A REST `pulls/{n}/files` item as `{path, previousPath?}`, the shape
    every snapshot in this repository carries."""
    entry = {"path": (rest_file or {}).get("filename")}
    if (rest_file or {}).get("previous_filename"):
        entry["previousPath"] = rest_file["previous_filename"]
    return entry


def touches(files, path):
    """True when a changed file has `path` or was renamed from it."""
    return any(path in ((f or {}).get("path"), (f or {}).get("previousPath"))
               for f in files or [])


def touches_register(files):
    return touches(files, REGISTER_PATH)


def whole_file_list(snapshot):
    """The snapshot's `files` when they were read in full at its head, else
    None. `counts` carries the pull's own `changed_files` and the head it was
    read at (`files`, `head_sha`); a list shorter or longer than that count
    (REST stops at 3000 files), a missing count, or a count read at another
    head is not a whole list."""
    files = (snapshot or {}).get("files")
    counts = (snapshot or {}).get("counts")
    head = (snapshot or {}).get("headRefOid")
    if not isinstance(files, list) or not isinstance(counts, dict) or not head:
        return None
    count = counts.get("files")
    if not isinstance(count, int) or isinstance(count, bool) or len(files) != count:
        return None
    if counts.get("head_sha") != head:
        return None
    return files


def register_untouched(snapshot):
    """The lifecycle review gate's register condition: the changed-file
    list was read in full, and no file in it touches the register."""
    files = whole_file_list(snapshot)
    return files is not None and not touches_register(files)


def principle_x_names_register(constitution_text):
    """FR-011d: Principle X's own section (never the Sync Impact Reports
    above it, never a later section) names the register refusal as a
    lifecycle merge gate (PRINCIPLE_X_PHRASE). An unreadable constitution
    (None) does not."""
    if not isinstance(constitution_text, str):
        return False
    section = wc_constitution.principle_section(constitution_text, "X")
    return section is not None and PRINCIPLE_X_PHRASE in section


def _gh(args):
    return subprocess.run(["gh"] + list(args), capture_output=True, text=True, check=True).stdout


def fetch_files(repo, pr):
    """The pull's changed files over REST, every page, with its own
    `changed_files` count and head beside them: `{"files": [...],
    "counts": {"files": N, "head_sha": sha}}`. The pull is read again after
    the pages: a head that moved while they were read leaves `head_sha`
    None, since the pages may come from either head. Raises on a failed
    read; whole_file_list() decides whether what came back is whole."""
    pull_path = "repos/{0}/pulls/{1}".format(repo, pr)
    pull = json.loads(_gh(["api", pull_path]))
    out = _gh(["api", pull_path + "/files?per_page=100",
               "--paginate", "--jq", ".[] | tojson"])
    files = [file_entry(f) for f in wc_json_lines.parse(out)]
    head = (pull.get("head") or {}).get("sha")
    after = (json.loads(_gh(["api", pull_path])).get("head") or {}).get("sha")
    return {"files": files,
            "counts": {"files": pull.get("changed_files"),
                       "head_sha": head if head and head == after else None}}


def fetch_constitution(repo):
    """The constitution as it is on the default branch now, or None when it
    cannot be read."""
    try:
        return _gh(["api", "repos/{0}/contents/{1}".format(repo, CONSTITUTION_PATH),
                    "-H", "Accept: application/vnd.github.raw+json"])
    except (subprocess.CalledProcessError, OSError):
        return None


# --- the register's format (spec 138 data-model.md) ------------------------

REASONS = ("false positive", "won't fix", "used in tests")
NOTE_MAX = 280
ID_RE = re.compile(r"^[a-z0-9-]+$")
LOCATION_KEYS = ("file", "job", "step")


class RegisterError(Exception):
    """The register cannot be read or is not a JSON array."""


def read_register(path):
    """(entries as parsed, sha256 hex of the file's bytes). The digest is
    what the verdicts file is tied to. Raises RegisterError."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise RegisterError("register unreadable: {0}".format(exc)) from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise RegisterError("register unreadable: {0}".format(exc)) from exc
    if not isinstance(data, list):
        raise RegisterError("register is not a JSON array")
    return data, hashlib.sha256(raw).hexdigest()


def _entry_problems(entry):
    if not isinstance(entry, dict):
        return ["entry is not an object"]
    out = []
    for key, typ in (("id", str), ("rule_id", str), ("reason", str),
                     ("note", str), ("precondition", list)):
        if not isinstance(entry.get(key), typ):
            out.append("field `{0}` missing or not a {1}".format(key, typ.__name__))
    if out:
        return out
    if not ID_RE.fullmatch(entry["id"]):
        out.append("`id` must match [a-z0-9-]+")
    if not entry["rule_id"]:
        out.append("`rule_id` is empty")
    pre = entry["precondition"]
    if not pre or not all(isinstance(a, str) and a for a in pre):
        out.append("`precondition` must be a non-empty list of strings")
    if entry["reason"] not in REASONS:
        out.append("`reason` is outside the allowed set")
    if entry["id"] and entry["id"] not in entry["note"]:
        out.append("`note` does not contain `id`")
    if len(entry["note"]) > NOTE_MAX:
        out.append("`note` is longer than {0} characters".format(NOTE_MAX))
    if "location" in entry:
        out.extend(_location_problems(entry["location"]))
    return out


def _location_problems(loc):
    """Spec 150 FR-001: `file` required, `job` and `step` optional strings,
    `step` needs `job`, no other keys, no empty strings."""
    if not isinstance(loc, dict):
        return ["`location` is not an object"]
    out = []
    extra = sorted(set(loc) - set(LOCATION_KEYS))
    if extra:
        out.append("`location` has keys outside file, job, step")
    for key in LOCATION_KEYS:
        if key in loc and (not isinstance(loc[key], str) or not loc[key]):
            out.append("`location.{0}` must be a non-empty string".format(key))
    if "file" not in loc:
        out.append("`location.file` is required")
    if "step" in loc and "job" not in loc:
        out.append("`location.step` requires `location.job`")
    return out


def _problem(i, entry, message):
    rule = entry.get("rule_id") if isinstance(entry, dict) else None
    ident = entry.get("id") if isinstance(entry, dict) else None
    return {
        "rule_id": rule if isinstance(rule, str) and rule else None,
        "entry": ident if isinstance(ident, str) and ident else "#{0}".format(i),
        "message": message,
    }


def validate_register(data):
    """Return (valid_entries, problems). problems: list of dicts with
    `rule_id` (str or None), `entry` (id or index label) and `message`.
    Both entries of a duplicate `id` or `rule_id` are invalid."""
    problems = []
    bad = set()
    for i, entry in enumerate(data):
        msgs = _entry_problems(entry)
        for m in msgs:
            problems.append(_problem(i, entry, m))
        if msgs:
            bad.add(i)
    seen = {}
    for i, entry in enumerate(data):
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            seen.setdefault(entry["id"], []).append(i)
    for value, idxs in seen.items():
        if len(idxs) > 1:
            for i in idxs:
                bad.add(i)
                problems.append(_problem(
                    i, data[i], "duplicate `id` {0!r}".format(value)))
    # Entries of one rule must not overlap (spec 150 FR-003): both entries of
    # an overlapping pair are invalid. Two entries with no location overlap
    # (the spec 138 duplicate `rule_id` rule).
    by_rule = {}
    for i, entry in enumerate(data):
        # An entry already invalid (its own problems or a duplicate `id`)
        # is neither checked nor counted against its siblings (T-MF28).
        if i in bad or not isinstance(entry, dict):
            continue
        if isinstance(entry.get("rule_id"), str) and entry["rule_id"]:
            by_rule.setdefault(entry["rule_id"], []).append(i)
    for rule, idxs in by_rule.items():
        for pos, i in enumerate(idxs):
            for j in idxs[pos + 1:]:
                if wc_alert_location.overlaps(data[i].get("location"),
                                              data[j].get("location")):
                    plain = data[i].get("location") is None \
                        and data[j].get("location") is None
                    for k, other in ((i, j), (j, i)):
                        bad.add(k)
                        problems.append(_problem(
                            k, data[k],
                            "duplicate `rule_id` {0!r}".format(rule) if plain
                            else "location overlaps entry {0!r} of rule "
                            "{1!r}".format(data[other]["id"], rule)))
    valid = [e for i, e in enumerate(data) if i not in bad]
    return valid, problems


# --- the verdicts file (preconditions job -> dismiss job) -------------------
#
# {"register_sha256": "<64 hex>", "commit": "<40 hex>",
#  "verdicts": [{"entry_id": str,
#                "verdict": "pass"|"fail"|"unproven"|"unevaluable",
#                "detail": one of DETAIL_RE's forms}, ...]}
#
# "unproven" (exit UNPROVEN_EXIT, spec 150 T-MF69) is a precondition that
# ran and could not prove its fact either way: never a pass, never a
# settled fail; it holds the class for the owner.
#
# The dismiss job reads it strictly as data: every key and type is checked,
# nothing in it is executed, and `detail` is limited to the fixed forms
# run_precondition() writes, so it is safe to print in the summary.
# `commit` is the commit the preconditions job checked out: both jobs check
# out the default branch by name, so main can move between them, and a
# "Re-run failed jobs" hands an earlier attempt's artifact to a dismiss job
# that checks out main as it is days later. The dismiss job accepts the
# verdicts only for the commit it checked out itself (a re-run with main
# unmoved accepts them: they are that commit's).

VERDICTS_FILE = "verdicts.json"
VERDICTS = ("pass", "fail", "unproven", "unevaluable")
# A precondition script's exit status for "unproven" (0 pass, 1 fail).
UNPROVEN_EXIT = 3
BUDGET_SPENT = "not run: the run's time budget is spent"
DETAIL_RE = re.compile(
    r"^(?:exit status -?[0-9]{1,3}|timed out|could not start|"
    r"exit status lost|" + re.escape(BUDGET_SPENT) + r")$")
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


def is_paused(env):
    """The workflow hands over GitHub's `vars.X == 'true'` (docs/reference.md
    switch rule), so only the exact string "true" pauses. The one home of
    the pause test for both halves."""
    return env.get("DECIDED_ALERTS_PAUSED", "") == "true"


def emit(text, env):
    """Write a report to stdout and to $GITHUB_STEP_SUMMARY when set."""
    sys.stdout.write(text)
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)


class VerdictsError(Exception):
    """The verdicts file is missing, unreadable, malformed, or not for this
    register: every entry is then unevaluable."""


def verdicts_document(digest, commit, records):
    """The verdicts file's content. records: (entry_id, verdict, detail)."""
    return {"register_sha256": digest, "commit": commit,
            "verdicts": [{"entry_id": r, "verdict": v, "detail": d}
                         for r, v, d in records]}


def read_verdicts(path, digest, commit, valid_entries):
    """{entry_id: (verdict, detail)}, keyed by register entry id, from the
    verdicts file at `path`, which
    must have been computed from a register whose bytes hash to `digest`,
    at `commit` (the reader's own checkout). Raises VerdictsError for a
    missing or unreadable file, any key or type outside the schema, a
    duplicate record, a record whose rule is not a valid entry in
    `valid_entries`, a digest mismatch, a commit mismatch, or a `commit`
    that is not a commit SHA. A valid entry with no record is absent from
    the result (that entry is unevaluable)."""
    if not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
        raise VerdictsError("this job's checkout commit is unknown "
                            "(CHECKOUT_COMMIT is not a commit SHA)")
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        raise VerdictsError("verdicts file unreadable: {0}".format(exc)) from exc
    if not isinstance(doc, dict) or \
            set(doc) != {"register_sha256", "commit", "verdicts"}:
        raise VerdictsError("verdicts file is not an object with exactly "
                            "`register_sha256`, `commit` and `verdicts`")
    got = doc["register_sha256"]
    if not isinstance(got, str) or not _DIGEST_RE.fullmatch(got):
        raise VerdictsError("`register_sha256` is not a sha256 hex digest")
    if got != digest:
        raise VerdictsError("the verdicts were computed from another register "
                            "(register_sha256 does not match this run's "
                            "register)")
    got = doc["commit"]
    if not isinstance(got, str) or not COMMIT_RE.fullmatch(got):
        raise VerdictsError("`commit` is not a commit SHA")
    if got != commit:
        raise VerdictsError("the verdicts were computed at another commit "
                            "of the default branch (it moved between the "
                            "two jobs, or this is a re-run of the dismiss "
                            "job alone): dispatch the workflow again")
    records = doc["verdicts"]
    if not isinstance(records, list):
        raise VerdictsError("`verdicts` is not an array")
    known = {e["id"] for e in valid_entries}
    out = {}
    for i, rec in enumerate(records):
        if not isinstance(rec, dict) or set(rec) != {"entry_id", "verdict", "detail"}:
            raise VerdictsError("record #{0} does not have exactly `entry_id`, "
                                "`verdict` and `detail`".format(i))
        rule, verdict, detail = rec["entry_id"], rec["verdict"], rec["detail"]
        if not isinstance(rule, str) or rule not in known:
            raise VerdictsError("record #{0} names no valid register "
                                "entry".format(i))
        if not isinstance(verdict, str) or verdict not in VERDICTS:
            raise VerdictsError("record #{0} verdict is not one of "
                                "{1}".format(i, ", ".join(VERDICTS)))
        if not isinstance(detail, str) or not DETAIL_RE.fullmatch(detail):
            raise VerdictsError("record #{0} detail is not one the "
                                "preconditions job writes".format(i))
        if rule in out:
            raise VerdictsError("record #{0} repeats an entry".format(i))
        out[rule] = (verdict, detail)
    return out
