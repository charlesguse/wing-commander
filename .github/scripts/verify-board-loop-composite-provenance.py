#!/usr/bin/env python3
"""Gate 104 -- every uses: ./.github/actions/ reference in board-loop.yml
resolves from the trusted copy, never the workspace (#468/#504/#615).

WHY THIS EXISTS
---------------
Gate 98 closed the run:-block half of board-loop's item-branch exposure --
fix, review and readiness import .github/scripts helpers only from a
pristine $GITHUB_SHA snapshot, never the working tree. It says nothing
about a uses: reference: a relative `uses: ./.github/actions/<name>`
resolves from the workspace regardless of which job it is in, and the
workspace is the item's own branch in fix (resume path onward), review
and readiness. specs/086-trusted-composite-resolution closes this second
half by giving every job in this file a second, trusted checkout --
`actions/checkout@v5` at `github.sha` into the gitignored
`.wc-pristine-repo` -- and rewriting every `uses: ./.github/actions/<name>`
to `uses: ./.wc-pristine-repo/.github/actions/<name>`. See board-loop.yml's
own header for the full trusted-copy statement both gates enforce a piece
of.

WHAT IT CHECKS
--------------
Unconditionally, file-wide, no per-job allowlist (FR-011; Gate 98's own
JOBS = ("fix", "review", "readiness") tuple is exactly the shape this gate
must not inherit -- a per-job list is the same shape as the gap this
feature closes):
  (a) no line anywhere in the file matches the raw, workspace-relative
      form `uses: ./.github/actions/`, and no step's parsed `uses:` value
      (quoted or folded alike) names that directory once its path is
      normalised the way GitHub resolves it (`posixpath.normpath`, so
      `./.wc-pristine-repo/../.github/actions/x` counts as raw);
  (b) every job that contains a `uses: ./.wc-pristine-repo/.github/actions/...`
      reference contains the canonical `Checkout board-loop's own trusted
      copy (composites)` step, at a step index lower than every such
      reference, every `wing-commander-context` call, and every
      `anthropics/claude-code-action@` step in that same job (the
      action's name matched case-folded, as GitHub resolves it);
  (c) that step's `with.ref` is exactly `${{ github.sha }}` in every job
      that cannot run on a pull_request event (rule (h) sets the ref in
      every job that can);
  (d) that step carries no `continue-on-error` other than a literal
      `false` (an expression counts as unsafe), and its own `if:`
      (if it has one at all) is not a condition that could skip it while a
      dependent reference still runs;
  (e) `.gitignore` contains an entry matching the sidecar path,
      `.wc-pristine-repo`;
  (f) every job that carries the trusted-copy checkout also carries a
      canonical `Write-protect board-loop's own trusted copy (composites)`
      step, after the checkout and before every dependent reference in
      that job -- #640 maintainer review: the fixer and review-fixup
      agents hold unrestricted Write/Edit on the workspace and could
      otherwise rewrite the sidecar before it is executed with
      `secrets.WING_COMMANDER_APP_PRIVATE_KEY`.

A job with no composite reference at all (today: only `resolve-model`)
trivially satisfies (a)-(d) and (f); rule (e) is a file-level fact
independent of any one job.

Rule (h) covers this file's `pull_request: closed` trigger. On a
pull_request event github.sha is the PR's merge commit, and a checkout with
no ref gets that same commit. For a PR closed without merging, that is the
PR's own unreviewed tree, and the job would run its composites with the
App's private key and import its .github/scripts with the bot token.
  (h) in every job that can run on a pull_request event, every checkout --
      the trusted copy and the workspace root alike -- names this
      repository (no `repository:`, or `${{ github.repository }}`) and
      `ref: ${{ github.event.repository.default_branch }}`. No other
      `repository:` is allowed there: a literal owner/name can spell this
      repository (actions/checkout then takes github.sha), and a branch
      name resolves in whatever repository an expression names. Any
      trigger other than schedule, workflow_dispatch and pull_request
      holds every job: github.sha is the PR's merge commit on the
      pull_request_review triggers, and the caller's on workflow_call, and
      the evaluator below reads only pull_request.
Which jobs can run on that event is worked out from the file, never
listed. Each job's `if:` is evaluated as it would read on a pull_request
event: no inputs, `github.event_name` known, every job that cannot run
there skipped with empty outputs, and everything else unknown, with the
implicit `success()` a job gets when its `if:` names no status function.
A job is held to rule (h) unless its condition is certainly false, and an
`if:` the evaluator cannot parse counts as one that can run (fail closed),
as does one GitHub reads as a template rather than one expression: a `${{`
anywhere but as a single wrap of the whole `if:`, whitespace other than
space, tab, CR or LF at either end, or a wrap holding only a string
literal, whose text GitHub then reads as the condition.
Today that is prove-gate and prove.

The cross-workflow rule this gate once carried as rule (g) -- no
`./` reference in any other workflow resolves inside a consumer's or an
untrusted root checkout -- has one home now, Gate 178
(verify-untrusted-checkout-local-uses.py, specs/132 FR-016a), which judges
every workflow by the repository and ref each tree was checked out from.
Its three mutations (pr-conversation.yml's act job, shared-pr-reviewer.yml's
find job, the watchdog's metrics-branch checkout) moved with it. Rules
(a)-(f) stay here: they pin board-loop.yml's own canonical trusted-copy
steps (name, ref, order before the context and agent steps, write-protect,
.gitignore), which Gate 178 does not model.

Gate 98's own `run:`-block checks (helper-script/schema provenance, the
`python3 -I` allowlist) are untouched and out of this gate's scope; this
gate never inspects a `run:` block, and has no gate-suite exemption to
state (it never runs the item's own tree).

--self-test checks rule (h)'s evaluator on fixed conditions and checks it,
and wc_gha_expr.py's evaluate_if, against if-expression-corpus.json, the
verdicts of GitHub's published expression evaluator (see
regenerate-if-expression-corpus.py for what that source is and is not).
evaluate_if must agree with every entry; rule (h)'s evaluator, wherever it
reaches a certain verdict, must agree too, and must never read a hand case
as certainly skipped where GitHub's evaluator runs it; KNOWN_DIFFERENCES
lists the entries where an evaluator follows the Actions runner instead. It
checks that evaluate_if leaves the caller's context unchanged. Then it applies
one mutation per rule above, plus a mutation
reintroducing a raw reference in `select` -- a job outside Gate 98's own
JOBS tuple -- proving rule (a) admits no per-job carve-out, and asserts
each is caught and attributable to its own rule, plus a baseline assertion
that the shipped file is clean first.

Usage: python3 .github/scripts/verify-board-loop-composite-provenance.py [--self-test]
"""
import os
import posixpath
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_shell_harness import use_utf8_stdout  # noqa: E402

import yaml  # noqa: E402

WORKFLOW = os.path.join(".github", "workflows", "board-loop.yml")
GITIGNORE = ".gitignore"
CHECKOUT_NAME = "Checkout board-loop's own trusted copy (composites)"
WRITE_PROTECT_NAME = "Write-protect board-loop's own trusted copy (composites)"
RAW_PREFIX = "./.github/actions/"
SIDECAR_PREFIX = "./.wc-pristine-repo/.github/actions/"
AGENT_USES = "anthropics/claude-code-action@"
CONTEXT_ACTION = "wing-commander-context"
SIDECAR_PATH = ".wc-pristine-repo"
EXPECTED_REF = "${{ github.sha }}"
RAW_LINE_RE = re.compile(r"uses:\s*" + re.escape(RAW_PREFIX))
# The same two prefixes as GitHub resolves a local path: normalised, so a
# `..` or a doubled `/` cannot move a reference between them.
RAW_DIR = posixpath.normpath(RAW_PREFIX)
SIDECAR_DIR = posixpath.normpath(SIDECAR_PREFIX)
TRUSTED_ROOT_REPOS = (None, "${{ github.repository }}")
# Rule (h): the ref every checkout of this repository names in a job that
# can run on a pull_request event.
PR_SAFE_REF = "${{ github.event.repository.default_branch }}"
PR_EVENT = "pull_request"
# The triggers rule (h) reads job by job. Any other trigger holds every job.
PR_READ_EVENTS = {"schedule", "workflow_dispatch", PR_EVENT}


# --- rule (h): which jobs can run on a pull_request event -------------------
#
# A three-valued reading of a job's `if:` as it would evaluate on a
# pull_request event. A value is ("known", v) for one the expression
# certainly has there (a string, a bool, or None for null), TRUTHY or FALSY
# for one whose truth is certain but whose value is not, or UNKNOWN. Only a
# condition that is certainly false keeps a job out of rule (h). Every rule
# below follows GitHub's documented expression semantics: `!` binds tighter
# than `==`, `||` and `&&` return an operand rather than a bool, function
# names ignore case, `needs` holds only a job's direct needs, and a
# comparison of unlike types coerces both sides to numbers (null and '' to
# 0). Where a reading is not certain it is UNKNOWN, never a guess: a string
# with a non-ASCII character compares as UNKNOWN, since GitHub ignores case
# by ordinal upper-casing, which Python's lower() does not match there; and
# a path through an object filter (`.*`) is UNKNOWN, since it yields an
# array, which is truthy even when empty.

UNKNOWN = ("unknown", None)
TRUTHY = ("truthy", None)
FALSY = ("falsy", None)
STATUS_FN_RE = re.compile(r"\b(?:success|always|cancelled|failure)\s*\(", re.I)
_TOKEN_RE = re.compile(
    r"\s*(?:(\|\||&&|==|!=|<=|>=|<|>|!|\(|\)|,)"
    r"|'((?:[^']|'')*)'"
    r"|(-?\d+(?:\.\d+)?)"
    r"|([A-Za-z_][A-Za-z0-9_-]*(?:\.(?:[A-Za-z_][A-Za-z0-9_-]*|\*))*))")


class _Unparsable(Exception):
    pass


def _tokens(text):
    out, pos, text = [], 0, text.strip()
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m or m.end() == pos:
            raise _Unparsable(text[pos:])
        op, string, number, ident = m.groups()
        if op is not None:
            out.append(("op", op))
        elif string is not None:
            out.append(("str", string.replace("''", "'")))
        elif number is not None:
            out.append(("num", number))
        else:
            out.append(("id", ident))
        pos = m.end()
    return out


def _known(x):
    return ("known", x)


def _truth(v):
    """True, False, or None (unknown) for an abstract value."""
    if v[0] != "known":
        return {"truthy": True, "falsy": False}.get(v[0])
    x = v[1]
    return x != "" if isinstance(x, str) else bool(x)


def _loose_eq(a, b):
    """GitHub's `==` on two known values: True, False, or None (unknown)."""
    if any(isinstance(x, str) and not x.isascii() for x in (a, b)):
        return None
    if isinstance(a, str) and isinstance(b, str):
        return a.lower() == b.lower()
    if isinstance(a, bool) and isinstance(b, bool):
        return a == b
    if a is None and b is None:
        return True
    if b is None:
        a, b = b, a
    if a is None and isinstance(b, bool):
        return b is False
    if a is None and isinstance(b, str):
        # null coerces to 0; a string to the number it spells, else NaN.
        if b == "":
            return True
        if b.strip() and not re.search(r"\d", b):
            return False
    return None


class _PrEval(object):
    """One `if:` read on a pull_request event. `skipped` holds the jobs that
    certainly do not run there; `needs` is this job's own needs."""

    def __init__(self, text, skipped, needs):
        self.toks = _tokens(text)
        self.i = 0
        self.skipped = skipped
        self.needs = needs

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self, want=None):
        tok = self.peek()
        if tok[0] is None or (want is not None and tok != want):
            raise _Unparsable(str(tok))
        self.i += 1
        return tok

    def run(self):
        v = self.or_()
        if self.i != len(self.toks):
            raise _Unparsable("trailing " + str(self.peek()))
        return v

    def or_(self):
        # `a || b` is a when a is truthy, else b.
        v = self.and_()
        while self.peek() == ("op", "||"):
            self.take()
            b = self.and_()
            a = _truth(v)
            if a is False:
                v = b
            elif a is None:
                v = TRUTHY if _truth(b) is True else UNKNOWN
        return v

    def and_(self):
        # `a && b` is a when a is falsy, else b.
        v = self.cmp()
        while self.peek() == ("op", "&&"):
            self.take()
            b = self.cmp()
            a = _truth(v)
            if a is True:
                v = b
            elif a is None:
                v = FALSY if _truth(b) is False else UNKNOWN
        return v

    def cmp(self):
        left = self.unary()
        tok = self.peek()
        if tok[0] != "op" or tok[1] not in ("==", "!=", "<", ">", "<=", ">="):
            return left
        self.take()
        right = self.unary()
        if tok[1] not in ("==", "!=") or left[0] != "known" or right[0] != "known":
            return UNKNOWN
        same = _loose_eq(left[1], right[1])
        if same is None:
            return UNKNOWN
        return _known(same if tok[1] == "==" else not same)

    def unary(self):
        # `!` binds tighter than `==`: `!a == b` is `(!a) == b`.
        if self.peek() == ("op", "!"):
            self.take()
            t = _truth(self.unary())
            return UNKNOWN if t is None else _known(not t)
        return self.primary()

    def primary(self):
        kind, val = self.take()
        if (kind, val) == ("op", "("):
            v = self.or_()
            self.take(("op", ")"))
            return v
        if kind == "str":
            return _known(val)
        if kind == "num":
            return UNKNOWN
        if kind != "id":
            raise _Unparsable(str((kind, val)))
        if self.peek() != ("op", "("):
            return self.ident(val)
        self.take()
        if self.peek() != ("op", ")"):
            self.or_()
            while self.peek() == ("op", ","):
                self.take()
                self.or_()
        self.take(("op", ")"))
        name = val.lower()
        if name == "always":
            return _known(True)
        if name == "success" and any(n in self.skipped for n in self.needs):
            return _known(False)
        return UNKNOWN

    def ident(self, name):
        low = name.lower()
        if low in ("true", "false"):
            return _known(low == "true")
        if low == "null":
            return _known(None)
        parts = name.split(".")
        if "*" in parts:
            # An object filter yields an array even over null or an empty
            # object (inputs.*, a skipped need's outputs.*), and an array
            # is truthy and equal to no string: never a known null.
            return UNKNOWN
        if low == "github.event_name":
            return _known(PR_EVENT)
        if low.startswith("inputs."):
            # A pull_request event has no inputs; a missing one is null.
            return _known(None)
        # Only a direct need that is certainly skipped has a known result
        # and empty outputs; `needs` holds nothing else.
        if parts[0] == "needs" and len(parts) >= 3 and parts[1] in self.needs \
                and parts[1] in self.skipped:
            if parts[2] == "result" and len(parts) == 3:
                return _known("skipped")
            if parts[2] == "outputs" and len(parts) == 4:
                return _known(None)
        return UNKNOWN


def pr_condition(job_if, skipped, needs):
    """True when the job certainly does not run on a pull_request event;
    False when it can, or its condition could not be read."""
    text = "" if job_if is None else str(job_if).strip(" \t\r\n")
    if text != text.strip():
        # Other whitespace at an edge: GitHub trims some (U+00A0) but not
        # all that Python does (U+001F), and an untrimmed character beside
        # a `${{ }}` makes the `if:` a template, a non-empty string.
        return False
    wrapped = text.startswith("${{") and text.endswith("}}")
    if wrapped:
        text = text[3:-2].strip()
    # GitHub reads an `if:` with `${{` anywhere else (inside a string
    # literal, say) as a template: the whole value becomes a string, truthy
    # when not empty. And a wrap holding only a string literal is read as
    # that string's text, so `${{ '' }}` is an empty `if:`, the default
    # success(). Neither is one expression: both can run (fail closed).
    if "${{" in text:
        return False
    try:
        if wrapped and [k for k, _ in _tokens(text)] == ["str"]:
            return False
    except _Unparsable:
        return False
    if not text:
        text = "success()"
    elif not STATUS_FN_RE.search(text):
        text = "success() && (" + text + ")"
    try:
        return _truth(_PrEval(text, skipped, needs).run()) is False
    except _Unparsable:
        return False


def _needs(job):
    n = (job or {}).get("needs") or []
    return [n] if isinstance(n, str) else [str(x) for x in n]


def pr_reachable_jobs(doc):
    """The jobs of a workflow that can run on a pull_request event."""
    on = (doc or {}).get("on", (doc or {}).get(True))
    events = set(on) if isinstance(on, (dict, list)) else ({on} if on else set())
    jobs = (doc or {}).get("jobs") or {}
    if events - PR_READ_EVENTS:
        # A trigger the evaluator does not read: github.sha can be a PR's
        # merge commit there too (pull_request_review, or workflow_call
        # from a caller on pull_request), so every job counts (fail closed).
        return set(jobs)
    if PR_EVENT not in events:
        return set()
    skipped, done = set(), set()
    progressed = True
    while progressed:
        progressed = False
        for job_id, job in jobs.items():
            if job_id in done or any(n in jobs and n not in done for n in _needs(job)):
                continue
            if pr_condition((job or {}).get("if"), skipped, _needs(job)):
                skipped.add(job_id)
            done.add(job_id)
            progressed = True
    # A job left undone sits on a needs cycle: it counts as able to run.
    return set(jobs) - skipped


def _is_checkout(step):
    """True for an actions/checkout step in any letter case: GitHub resolves
    an action's owner and name case-insensitively, so `Actions/Checkout@v5`
    is the same action (found by #1307's validator, F1)."""
    return str((step or {}).get("uses", "")).lower().startswith("actions/checkout@")


def _with_folded(step):
    """The step's with: keys folded to lower case, as the runner reads an
    action's inputs, and the keys that collide once folded."""
    folded, clashes = {}, []
    for key, value in ((step or {}).get("with") or {}).items():
        low = str(key).lower()
        if low in folded:
            clashes.append(low)
        folded[low] = value
    return folded, clashes


def rule_h_problems(job_id, job):
    """(h) every checkout in a job that can run on a pull_request event
    names this repository and the default branch."""
    problems = []
    for i, step in enumerate((job or {}).get("steps") or []):
        step = step or {}
        if not _is_checkout(step):
            continue
        w, clashes = _with_folded(step)
        if clashes:
            problems.append(
                "{0}: can run on a pull_request event, but step {1} ({2!r}) gives with: key(s) "
                "{3} more than once in different letter cases; the runner reads inputs "
                "case-insensitively, so which one applies is not fixed -- rule (h)".format(
                    job_id, i, step.get("name"), sorted(set(clashes))))
        repo = w.get("repository")
        # No other repository: a literal owner/name can spell this one
        # (actions/checkout then takes github.sha), and the default
        # branch's name resolves in whatever repository an expression names.
        if repo not in TRUSTED_ROOT_REPOS:
            problems.append(
                "{0}: can run on a pull_request event, but step {1} ({2!r}) checks out "
                "repository {3!r}; every checkout there names this repository (no "
                "repository:, or {4!r}) -- rule (h)".format(
                    job_id, i, step.get("name"), repo, TRUSTED_ROOT_REPOS[1]))
        if w.get("ref") != PR_SAFE_REF:
            problems.append(
                "{0}: can run on a pull_request event, where github.sha is the PR's merge "
                "commit, but step {1} ({2!r}) checks out ref {3!r}, not {4!r} -- "
                "rule (h)".format(job_id, i, step.get("name"), w.get("ref"), PR_SAFE_REF))
    return problems


def _uses(step):
    """A step's parsed uses: value, so quoting and folding are already undone."""
    return str((step or {}).get("uses", "") or "").strip()


def _local_under(uses, directory):
    """True when a local (`./`) uses: path, normalised, lies in directory."""
    if not uses.startswith("./"):
        return False
    norm = posixpath.normpath(uses)
    return norm == directory or norm.startswith(directory + "/")


def rule_a_doc_problems(doc):
    """(a) again, over each step's parsed uses: value: a quoted or folded
    scalar, or a path GitHub normalises into the workspace, names the same
    raw reference as the plain form the line scan sees."""
    problems = []
    for job_id, job in ((doc or {}).get("jobs") or {}).items():
        for i, step in enumerate((job or {}).get("steps") or []):
            uses = _uses(step)
            if _local_under(uses, RAW_DIR):
                problems.append("{0}: step {1} ({2!r}) uses {3!r}, a raw workspace "
                                "reference once normalised -- rule (a)".format(
                                    job_id, i, (step or {}).get("name"), uses))
    return problems


def rule_a_problems(text):
    """(a) no line anywhere in the file names the raw, workspace-relative
    form -- file-wide, unconditional, no per-job allowlist."""
    problems = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if RAW_LINE_RE.search(line):
            problems.append("line {0}: raw workspace reference {1!r} -- rule (a)".format(
                lineno, line.strip()))
    return problems


def _dependent_indices(steps):
    """Every step index the trusted-copy checkout must precede: every
    sidecar-relative composite reference, every wing-commander-context
    call (whichever form it is spelled in), every claude-code-action step."""
    idx = []
    for i, step in enumerate(steps):
        uses = _uses(step)
        if not uses:
            continue
        # GitHub folds a remote action's owner and name, so match them folded.
        low = uses.lower()
        if _local_under(uses, SIDECAR_DIR) or CONTEXT_ACTION in low or AGENT_USES in low:
            idx.append(i)
    return idx


def _checkout_indices(steps):
    return [i for i, s in enumerate(steps)
            if (s or {}).get("name") == CHECKOUT_NAME
            and _is_checkout(s)]


def _write_protect_indices(steps):
    return [i for i, s in enumerate(steps) if (s or {}).get("name") == WRITE_PROTECT_NAME]


def job_problems(job_id, job, pr_reachable=False):
    problems = rule_h_problems(job_id, job) if pr_reachable else []
    steps = (job or {}).get("steps") or []
    dependents = _dependent_indices(steps)
    if not dependents:
        return problems
    checkouts = _checkout_indices(steps)
    if not checkouts:
        problems.append("{0}: has a trusted-copy-relative reference but no {1!r} step "
                        "-- rule (b)".format(job_id, CHECKOUT_NAME))
        return problems
    if len(checkouts) > 1:
        problems.append("{0}: more than one {1!r} step -- rule (b)".format(
            job_id, CHECKOUT_NAME))
    checkout = checkouts[0]
    for d in dependents:
        if checkout > d:
            problems.append(
                "{0}: the trusted-copy checkout (step {1}) is not before step {2} "
                "({3!r}) -- rule (b)".format(
                    job_id, checkout, d, (steps[d] or {}).get("name", d)))
    step = steps[checkout] or {}
    folded, clashes = _with_folded(step)
    ref = folded.get("ref")
    if not pr_reachable and (ref != EXPECTED_REF or clashes):
        problems.append("{0}: trusted-copy checkout ref is {1!r}{3}, not {2!r} -- rule (c)".format(
            job_id, ref, EXPECTED_REF, " (with: keys collide once folded)" if clashes else ""))
    # continue-on-error also takes an expression: anything but a literal
    # false (or no key) can let a failed checkout pass.
    if "continue-on-error" in step and step.get("continue-on-error") is not False:
        problems.append(
            "{0}: trusted-copy checkout carries continue-on-error: {1!r}, not false "
            "-- rule (d)".format(job_id, step.get("continue-on-error")))
    step_if = step.get("if")
    job_if = (job or {}).get("if")
    if step_if is not None and step_if != job_if and step_if not in ("!cancelled()", "success()"):
        problems.append(
            "{0}: trusted-copy checkout's if: {1!r} could skip it while a dependent "
            "reference still runs -- rule (d)".format(job_id, step_if))
    write_protects = _write_protect_indices(steps)
    if not write_protects:
        problems.append(
            "{0}: has a trusted-copy checkout but no {1!r} step -- rule (f)".format(
                job_id, WRITE_PROTECT_NAME))
    else:
        if len(write_protects) > 1:
            problems.append("{0}: more than one {1!r} step -- rule (f)".format(
                job_id, WRITE_PROTECT_NAME))
        write_protect = write_protects[0]
        if write_protect < checkout:
            problems.append(
                "{0}: the write-protect step (step {1}) is before the trusted-copy "
                "checkout (step {2}) -- rule (f)".format(job_id, write_protect, checkout))
        for d in dependents:
            if write_protect > d:
                problems.append(
                    "{0}: the write-protect step (step {1}) is not before step {2} "
                    "({3!r}) -- rule (f)".format(
                        job_id, write_protect, d, (steps[d] or {}).get("name", d)))
    return problems


def gitignore_problems(text):
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.rstrip("/") == SIDECAR_PATH:
            return []
    return ["{0!r} has no entry matching {1!r} -- rule (e)".format(GITIGNORE, SIDECAR_PATH)]


def check(text, gitignore_text):
    problems = rule_a_problems(text)
    doc = yaml.safe_load(text)
    problems += rule_a_doc_problems(doc)
    reachable = pr_reachable_jobs(doc)
    for job_id, job in (doc.get("jobs") or {}).items():
        problems += job_problems(job_id, job, job_id in reachable)
    problems += gitignore_problems(gitignore_text)
    return problems


def check_doc(doc, gitignore_text):
    """Same as check(), but the workflow side has already been mutated as a
    parsed document -- re-dumped once so rule (a)'s textual scan still sees
    it (a plain `uses: <value>` mapping always dumps as one line)."""
    dumped = yaml.dump(doc, default_flow_style=False, sort_keys=False)
    problems = rule_a_problems(dumped) + rule_a_doc_problems(doc)
    reachable = pr_reachable_jobs(doc)
    for job_id, job in (doc.get("jobs") or {}).items():
        problems += job_problems(job_id, job, job_id in reachable)
    problems += gitignore_problems(gitignore_text)
    return problems


# --- self-test mutations: each must be caught, attributed to its own rule --

def _job_steps(doc, job_id):
    return doc["jobs"][job_id]["steps"]


def _checkout_index(steps):
    for i, s in enumerate(steps):
        if (s or {}).get("name") == CHECKOUT_NAME:
            return i
    sys.exit("::error::Gate 104 self-test: no {0!r} step found; update the self-test "
             "alongside the workflow.".format(CHECKOUT_NAME))


def _first_sidecar_ref(steps):
    for i, s in enumerate(steps):
        if str((s or {}).get("uses", "")).startswith(SIDECAR_PREFIX):
            return i
    sys.exit("::error::Gate 104 self-test: no sidecar-relative reference found; update "
             "the self-test alongside the workflow.")


def mut_raw_uses_reintroduced(doc):
    """A raw uses: reappears in `fix`, a job already using the sidecar form."""
    steps = _job_steps(doc, "fix")
    step = next(s for s in steps
                if str((s or {}).get("uses", "")).startswith(SIDECAR_PREFIX + CONTEXT_ACTION))
    step["uses"] = RAW_PREFIX + CONTEXT_ACTION
    return doc


def mut_raw_uses_outside_jobs_tuple(doc):
    """The same reintroduction, but in `select` -- not one of Gate 98's own
    JOBS -- proving rule (a) has no per-job carve-out (D7 mutation 7)."""
    steps = _job_steps(doc, "select")
    step = next(s for s in steps
                if str((s or {}).get("uses", "")).startswith(SIDECAR_PREFIX + CONTEXT_ACTION))
    step["uses"] = RAW_PREFIX + CONTEXT_ACTION
    return doc


def mut_checkout_moved_after(doc):
    steps = _job_steps(doc, "review")
    checkout = steps.pop(_checkout_index(steps))
    dep = _first_sidecar_ref(steps)
    steps.insert(dep + 1, checkout)
    return doc


def mut_checkout_dropped(doc):
    steps = _job_steps(doc, "readiness")
    del steps[_checkout_index(steps)]
    return doc


def mut_ref_changed(doc):
    steps = _job_steps(doc, "fix")
    steps[_checkout_index(steps)]["with"]["ref"] = "main"
    return doc


def mut_continue_on_error(doc):
    steps = _job_steps(doc, "fix")
    steps[_checkout_index(steps)]["continue-on-error"] = True
    return doc


def mut_write_protect_dropped(doc):
    """#640 maintainer review: the write-protect step is removed from
    `fix`, leaving the sidecar writable for the fixer agent's Write/Edit."""
    steps = _job_steps(doc, "fix")
    idx = next(i for i, s in enumerate(steps) if (s or {}).get("name") == WRITE_PROTECT_NAME)
    del steps[idx]
    return doc


def mut_gate_job_raw_reference(doc):
    """spec 095: the credential-free gate-suite-fix job resolves its
    contained-gate-suite composite from the workspace -- the job that runs
    the fixer's tree would then run a composite the fixer could have
    edited. File-wide rule (a) covers the new jobs with no list to update."""
    steps = _job_steps(doc, "gate-suite-fix")
    step = next(s for s in steps
                if "wing-commander-contained-gate-suite" in str((s or {}).get("uses", "")))
    step["uses"] = RAW_PREFIX + "wing-commander-contained-gate-suite"
    return doc


def _checkout_named(steps, name):
    for s in steps:
        if (s or {}).get("name") == name and _is_checkout(s):
            return s
    sys.exit("::error::Gate 104 self-test: no {0!r} checkout found; update the self-test "
             "alongside the workflow.".format(name))


def mut_prove_gate_side_ref_sha(doc):
    """prove-gate's trusted copy goes back to github.sha: on an unmerged
    close, the PR's own composites run with the App's private key."""
    _checkout_named(_job_steps(doc, "prove-gate"), CHECKOUT_NAME)["with"]["ref"] = EXPECTED_REF
    return doc


def mut_prove_root_ref_dropped(doc):
    """prove's workspace checkout loses its ref, so the .github/scripts it
    imports would be the PR's merge commit again."""
    del _checkout_named(_job_steps(doc, "prove"), "Checkout")["with"]["ref"]
    return doc


def mut_prove_gate_root_checkout_capitalised(doc):
    """prove-gate's workspace checkout is spelled with capitals and loses its
    ref: GitHub runs the same action, at github.sha (#1307 validator F1)."""
    step = _checkout_named(_job_steps(doc, "prove-gate"), "Checkout")
    step["uses"] = step["uses"].replace("actions/checkout@", "Actions/Checkout@")
    del step["with"]["ref"]
    return doc


def mut_prove_root_ref_twice_in_cases(doc):
    """prove's workspace checkout keeps its ref and adds REF: github.sha; the
    runner folds input names, so the default-branch ref may not apply."""
    _checkout_named(_job_steps(doc, "prove"), "Checkout")["with"]["REF"] = EXPECTED_REF
    return doc


def mut_select_runs_on_pull_request(doc):
    """select's pull_request exclusion is dropped, so a job still at
    github.sha can run on the closed trigger. No job list has to change for
    rule (h) to see it."""
    job = doc["jobs"]["select"]
    job["if"] = str(job["if"]).replace("github.event_name != 'pull_request' && ", "")
    if "pull_request" in job["if"]:
        sys.exit("::error::Gate 104 self-test: select's if: no longer has the expected "
                 "pull_request exclusion; update the self-test alongside the workflow.")
    return doc


def mut_prove_gate_side_repo_spelled_out(doc):
    """prove-gate's trusted copy spells this repository out as an expression
    and goes back to github.sha: rule (c) no longer holds a job that can run
    on a pull_request event, so rule (h) must."""
    w = _checkout_named(_job_steps(doc, "prove-gate"), CHECKOUT_NAME)["with"]
    w["repository"] = "${{ github.event.repository.full_name }}"
    w["ref"] = EXPECTED_REF
    return doc


def mut_review_trigger_added(doc):
    """A pull_request_review trigger is added: github.sha is the PR's merge
    commit there too, so every job is held to rule (h)."""
    on = doc["on"] if "on" in doc else doc[True]
    on["pull_request_review"] = {"types": ["submitted"]}
    return doc


def mut_prove_root_repo_literal(doc):
    """prove's workspace checkout names a repository as a literal owner/name
    and drops its ref: a literal can spell this repository, and with no ref
    actions/checkout then takes the PR's merge commit."""
    w = _checkout_named(_job_steps(doc, "prove"), "Checkout")["with"]
    w["repository"] = "example-owner/wing-commander"
    del w["ref"]
    return doc


def mut_prove_gate_side_other_repo(doc):
    """prove-gate's trusted copy names another repository by expression,
    keeping the default-branch ref: the branch name resolves there."""
    w = _checkout_named(_job_steps(doc, "prove-gate"), CHECKOUT_NAME)["with"]
    w["repository"] = "${{ vars.WC_OTHER_REPOSITORY }}"
    return doc


def mut_workflow_call_trigger_added(doc):
    """A workflow_call trigger is added: a caller on pull_request hands its
    merge commit down as github.sha, so every job is held to rule (h)."""
    on = doc["on"] if "on" in doc else doc[True]
    on["workflow_call"] = {}
    return doc


# Rule (h)'s evaluator on fixed conditions: (if:, jobs certainly skipped on
# a pull_request event, this job's needs, True when it is certainly skipped).
PR_CONDITION_CASES = [
    ("github.event_name != 'pull_request' && inputs.directed-stage == ''", set(), [], True),
    ("github.event_name == 'pull_request' || inputs.x == 'prove'", set(), [], False),
    (None, set(), [], False),
    (None, {"a"}, ["a"], True),
    ("needs.a.outputs.ok == 'true'", {"a"}, ["a"], True),
    ("needs.a.outputs.ok == 'true'", set(), ["a"], False),
    ("!cancelled() && needs.a.result != 'failure' && "
     "(needs.a.outputs.n != '' || inputs.n != '')", {"a"}, ["a"], True),
    ("!cancelled() && needs.a.result != 'failure'", {"a"}, ["a"], False),
    ("always()", {"a"}, ["a"], False),
    ("vars.PAUSED != 'true'", set(), [], False),
    ("contains(github.event.pull_request.labels.*.name, 'x')", set(), [], False),
    ("${{ github.event_name == 'schedule' }}", set(), [], True),
    ("github.event_name == 'pull_request' &&& x", set(), [], False),
    # A missing input, a skipped need's output and null are null, not '':
    # null == '0' coerces both sides to 0.
    ("inputs.n == '0'", set(), [], False),
    ("!cancelled() && needs.a.outputs.n == '0'", {"a"}, ["a"], False),
    ("null == ' '", set(), [], False),
    # `!` binds tighter than `!=`: (!'pull_request') != 'schedule' is true.
    ("!github.event_name != 'schedule'", set(), [], False),
    # needs.c names no direct need, so it is null, not a skipped result.
    ("needs.c.result != 'skipped'", {"c"}, [], False),
    # Function names ignore case: Always() is a status function, so no
    # implicit success() applies.
    ("Always()", {"a"}, ["a"], False),
    # `||` returns an operand: (null || 'a') == true is 'a' == true, false.
    ("!((inputs.x || 'a') == true)", set(), [], False),
    # `&&` returns an operand too: (true && 'a') == true is 'a' == true.
    ("!((true && 'a') == true)", set(), [], False),
    # needs.a.result.x reads a property of a string: null, not 'skipped'.
    ("always() && !needs.a.result.x", {"a"}, ["a"], False),
    # needs.a.outputs is an object, never equal to ''.
    ("always() && needs.a.outputs != ''", {"a"}, ["a"], False),
    # A non-ASCII string compares as unknown: GitHub's ordinal ignore-case
    # does not fold U+212A (KELVIN SIGN) to 'k', as Python's lower() does.
    ("always() && needs.a.result != 's\u212aipped'", {"a"}, ["a"], False),
    # An object filter is an array, truthy even when empty: a skipped
    # need's outputs.* and inputs.* are not null.
    ("always() && needs.a.outputs.*", {"a"}, ["a"], False),
    ("always() && needs.a.outputs.* != ''", {"a"}, ["a"], False),
    ("inputs.*", set(), [], False),
    # A `${{` inside a string literal makes the whole `if:` a template
    # (a non-empty string), and a wrap holding only a string literal is
    # read as that text: `${{ '' }}` is the default success().
    ("inputs.x == '${{ inputs.x }}'", set(), [], False),
    ("github.event_name != 'pull_request' && '${{ false }}'", set(), [], False),
    ("${{ '' }}", set(), [], False),
    # GitHub does not trim U+001F, so it stays beside the wrap: a template.
    ("\x1f${{ false }}", set(), [], False),
    ("${{ false }}\n", set(), [], True),
]


# PR_CONDITION_CASES that GitHub's expression package cannot judge: each
# is about how GitHub turns the YAML value into an expression (a template,
# trimming), which #1307's review pass 5 compared with GitHub's real
# service. Every other hand case must have a corpus entry.
HAND_CASES_OUTSIDE_PACKAGE = {
    "inputs.x == '${{ inputs.x }}'",
    "github.event_name != 'pull_request' && '${{ false }}'",
    "${{ '' }}",
    "\x1f${{ false }}",
    "${{ false }}\n",
}
CORPUS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "if-expression-corpus.json")
CORPUS_KNOWN = ("github.", "inputs.", "needs.", "vars.", "env.")
# Corpus entries where an evaluator here knowingly differs from GitHub's
# published evaluator: {(evaluator, expr, ctx, the runner's verdict):
# reason}. The verdict is part of the key, so a listed entry whose reading
# changes again (to an error, a crash or the other boolean) is a new
# disagreement (code review of #1419, pass 2). Never drop an entry from
# the corpus to get green; list it here, where it is counted.
# Each one below is where that package and the Actions runner's own
# evaluator differ and wc_gha_expr.py follows the runner (code review of
# #1419, pass 1). Files are under actions/runner's src/Sdk/DTExpressions2/
# Expressions2/ unless named in full.
_RADIX = ("the runner's ParseNumber (Sdk/ExpressionUtility.cs) reads only a "
          "lower-case 0x or 0o, held in 32 bits; JavaScript's Number() reads "
          "0X, 0O and 0b too, at any size")
_FOLD = ("the runner compares with .NET's OrdinalIgnoreCase, which upper-cases "
         "one character to one character, so U+00DF and U+FB00 stay as they "
         "are; JavaScript's toUpperCase() expands them")
_NUMBER_TEXT = ("the runner writes a number with .NET's G15 "
                "(ExpressionConstants.cs NumberFormat): 1E-07, 1E+15")
_FORMAT = ("the runner's format() (Sdk/Functions/Format.cs) takes only `}` after "
           "the digits, or a `:` specifier it then rejects unless it is empty")
_INFINITY = ("the runner's ParseNumber (Sdk/ExpressionUtility.cs, which its lexer "
             "uses for a number token too) calls .NET's Double.TryParse, which "
             "matches the Infinity symbol ignoring case and after a sign; "
             "JavaScript's Number() reads only 'Infinity'")
_FROM_JSON = ("the runner's fromJSON() (Sdk/Functions/FromJson.cs) reads with "
              "Newtonsoft's JsonTextReader, which takes NaN, Infinity and -Infinity "
              "as numbers; JavaScript's JSON.parse() rejects them")
_TRIM = ("the runner trims a string with .NET's String.Trim() before reading a "
         "number, which strips U+0085 and keeps U+FEFF")
_SPACE = ("the runner's lexer (Tokens/LexicalAnalyzer.cs) skips .NET's white space "
          "(Char.IsWhiteSpace) between tokens, which U+0085, U+00A0 and U+2028 are; "
          "GitHub's published evaluator rejects them")
_ENV = ("a Linux or macOS runner holds env case-sensitively "
        "(src/Runner.Worker/ExecutionContext.cs, CaseSensitiveDictionaryContextData)")
KNOWN_DIFFERENCES = {
    ("evaluate_if", "'0X10' == 16", "running", False): _RADIX,
    ("evaluate_if", "0X10 == 16", "running", 'error'): _RADIX,
    ("evaluate_if", "'0O17' == 15", "running", False): _RADIX,
    ("evaluate_if", "'0b11' == 3", "running", False): _RADIX,
    ("evaluate_if", "0b11 == 3", "running", 'error'): _RADIX,
    ("evaluate_if", "'0xffffffff' == -1", "running", True): _RADIX,
    ("evaluate_if", "'0x100000000' == 4294967296", "running", False): _RADIX,
    ("evaluate_if", "'\u00df' == 'SS'", "running", False): _FOLD,
    ("evaluate_if", "startsWith('\u00df', 'S')", "running", False): _FOLD,
    ("evaluate_if", "'\ufb00' == 'FF'", "running", False): _FOLD,
    ("evaluate_if", "contains('\u0130', 'i')", "running", False):
        "the runner's contains() is IndexOf with OrdinalIgnoreCase "
        "(Sdk/Functions/Contains.cs): 'i' upper-cases to 'I', never to U+0130",
    ("evaluate_if", "format('{0}', 1e-7) == '1e-7'", "running", False): _NUMBER_TEXT,
    ("evaluate_if", "format('{0}', 1e15) == '1000000000000000'", "running", False):
        _NUMBER_TEXT,
    ("evaluate_if", "format('{0x}', 'a') == 'a'", "running", 'error'): _FORMAT,
    ("evaluate_if", "format('{0:x}', 'a') == 'a'", "running", 'error'): _FORMAT,
    ("evaluate_if", "format('{0:}}}', 'a') == 'a}'", "running", 'error'): _FORMAT,
    ("evaluate_if", "'infinity' == Infinity", "running", True): _INFINITY,
    ("evaluate_if", "'+INFINITY' > 5", "running", True): _INFINITY,
    ("evaluate_if", "'-infinity' == -Infinity", "running", True): _INFINITY,
    ("evaluate_if", "-infinity < 0", "running", True): _INFINITY,
    ("evaluate_if", "fromJSON('Infinity') > 1", "running", True): _FROM_JSON,
    ("evaluate_if", "fromJSON('-Infinity') < 0", "running", True): _FROM_JSON,
    ("evaluate_if", "!fromJSON('NaN')", "running", True): _FROM_JSON,
    ("evaluate_if", "fromJSON('[NaN]')", "running", True): _FROM_JSON,
    ("evaluate_if", "'\x853' == 3", "running", True): _TRIM,
    ("evaluate_if", "'\ufeff3' == 3", "running", False): _TRIM,
    ("evaluate_if", "1 ==\x851", "running", True): _SPACE,
    ("evaluate_if", "1 ==\xa01", "running", True): _SPACE,
    ("evaluate_if", "1 ==\u20281", "running", True): _SPACE,
    ("evaluate_if", "env.word == 'abc'", "env-set", False): _ENV,
    ("evaluate_if", "env.Word", "env-set", False): _ENV,
}


class _CorpusEval(_PrEval):
    """Rule (h)'s evaluator over one corpus context: a reference to a
    string, bool or null there is known, an input it lacks is null (as rule
    (h) reads inputs on pull_request), anything else unknown."""

    def __init__(self, text, values):
        super(_CorpusEval, self).__init__(text, set(), [])
        self.values = dict((k.lower(), v) for k, v in values.items())

    def ident(self, name):
        low = name.lower()
        if low in ("true", "false"):
            return _known(low == "true")
        if low == "null":
            return _known(None)
        if low in self.values:
            v = self.values[low]
            return _known(v) if v is None or isinstance(v, (str, bool)) else UNKNOWN
        if low.startswith("inputs.") and "*" not in low.split("."):
            return _known(None)
        return UNKNOWN


def corpus_failures():
    """(failures, entries checked, rule (h) certain verdicts, known
    differences used) against GitHub's published evaluator's corpus."""
    import json
    from wc_gha_expr import evaluate_if
    with open(CORPUS, encoding="utf-8") as f:
        corpus = json.load(f)
    def hand_key(job_if, skipped, needs):
        return (job_if, tuple(sorted(skipped)), tuple(needs))
    hand = dict((hand_key(*c[:3]), c) for c in PR_CONDITION_CASES)
    failures, certain, used = [], 0, set()

    def differs(evaluator, entry, got):
        key = (evaluator, entry["expr"], entry["ctx"], got)
        if key in KNOWN_DIFFERENCES:
            used.add(key)
            return
        failures.append("{0} reads {1!r} in context {2!r} as {3}; GitHub's published "
                        "evaluator ({4} {5}) gives {6}".format(
                            evaluator, entry["expr"], entry["ctx"], got,
                            corpus["source"]["package"], corpus["source"]["version"],
                            entry["github"]))

    for entry in corpus["entries"]:
        c = corpus["contexts"][entry["ctx"]]
        ctx = dict(c["values"])
        ctx.update(("{0}()".format(k), v) for k, v in c["status"].items())
        try:
            got = evaluate_if(entry["expr"], ctx, CORPUS_KNOWN)
        except ValueError:
            got = "error"
        except Exception as exc:  # a crash is a disagreement too, never a pass
            got = "a crash ({0})".format(type(exc).__name__)
        if got != entry["github"]:
            differs("evaluate_if", entry, got)
        if entry["github"] == "error":
            continue
        text = entry["expr"].strip()
        if text.startswith("${{") and text.endswith("}}"):
            text = text[3:-2]
        try:
            truth = _truth(_CorpusEval(text, c["values"]).run())
        except _Unparsable:
            truth = None
        if truth is not None:
            certain += 1
            if truth != entry["github"]:
                differs("rule (h)", entry, truth)
        if "hand_case" in entry:
            case = hand.get(hand_key(*entry["hand_case"]))
            if case is None:
                failures.append("corpus hand case {0!r} is no longer in PR_CONDITION_CASES; "
                                "regenerate the corpus".format(entry["hand_case"]))
            elif pr_condition(case[0], case[1], case[2]) and entry["github"]:
                failures.append("rule (h) reads hand case {0!r} as certainly skipped; "
                                "GitHub's published evaluator runs it in context "
                                "{1!r}".format(case[0], entry["ctx"]))
    covered = set(hand_key(*e["hand_case"]) for e in corpus["entries"]
                  if "hand_case" in e)
    for case in PR_CONDITION_CASES:
        if hand_key(*case[:3]) not in covered \
                and case[0] not in HAND_CASES_OUTSIDE_PACKAGE:
            failures.append("hand case {0!r} has no corpus entry; regenerate the "
                            "corpus".format(case[0]))
    for key in sorted(set(KNOWN_DIFFERENCES) - used):
        failures.append("known difference {0!r} no longer differs; remove it".format(key))
    return failures, len(corpus["entries"]), certain, len(used)


def known_difference_reading_failures():
    """A listed known difference holds only the runner's verdict: if
    evaluate_if's reading of it changes again, here to an error, the
    corpus check must fail, never count it as known."""
    import wc_gha_expr
    real = wc_gha_expr.evaluate_if
    expr = "'0xffffffff' == -1"

    def broken(text, ctx, known=None):
        if text == expr:
            raise ValueError("broken on purpose")
        return real(text, ctx, known)
    wc_gha_expr.evaluate_if = broken
    try:
        found = corpus_failures()[0]
    finally:
        wc_gha_expr.evaluate_if = real
    if any(expr in f and " as error;" in f for f in found):
        return []
    return ["a known difference read as an error instead of the runner's verdict "
            "({0!r}) is not reported as a disagreement".format(expr)]


def evaluator_context_failures():
    """evaluate_if reads the caller's context and never writes it: a gate
    that reuses one context across scenarios must not see keys leak in
    (code review of #1419, pass 1)."""
    import copy
    from wc_gha_expr import evaluate_if
    out = []
    inner = {"ok": "1"}
    ctx = {"needs.a": {"outputs": inner}, "needs.a.outputs.n": "2"}
    before = copy.deepcopy(ctx)
    for expr in ("NEEDS.a.outputs.ok == '1'", "needs.a.outputs.n == '2'",
                 "needs.a == needs.A"):
        if not evaluate_if(expr, ctx):
            out.append("evaluate_if reads {0!r} as false in {1!r}".format(expr, before))
    if ctx != before:
        out.append("evaluate_if changed the caller's context: {0!r} became "
                   "{1!r}".format(before, ctx))
    # The same context with the flat key first, and the object's own key in
    # another case: GitHub reads one object either way (code review of
    # #1419, pass 3).
    ctx = {"needs.a.outputs.n": "2", "needs.a": {"Outputs": {"ok": "1"}}}
    for expr in ("needs.a.outputs.ok == '1'", "needs.a.outputs.n == '2'"):
        if not evaluate_if(expr, ctx):
            out.append("evaluate_if reads {0!r} as false in {1!r}".format(expr, ctx))

    class Defaults(dict):
        """A caller's mapping that supplies a default through get(), as
        verify-lint-shard-layout.py's and t7_gating.py's do."""
        def get(self, key, default=None):
            if key.endswith(".outcome"):
                return "success"
            return super().get(key, default)
    if not evaluate_if("steps.gate.outcome == 'success'", Defaults()):
        out.append("evaluate_if does not read a reference through the context's "
                   "own get(), so a caller's default is lost")
    return out


def pr_condition_case_failures():
    out = []
    for job_if, skipped, needs, want in PR_CONDITION_CASES:
        got = pr_condition(job_if, skipped, needs)
        if got != want:
            out.append("rule (h)'s evaluator read if: {0!r} (skipped={1}, needs={2}) as {3}, "
                       "expected {4}".format(job_if, sorted(skipped), needs,
                                             "skipped" if got else "able to run",
                                             "skipped" if want else "able to run"))
    return out


def mut_gitignore_removed(text):
    return "".join(line for line in text.splitlines(keepends=True)
                   if SIDECAR_PATH not in line)


def mut_ref_changed_capitalised(doc):
    """fix's trusted-copy checkout keeps ref: github.sha and adds Ref: main;
    the runner folds input names, so main may be what it checks out."""
    steps = _job_steps(doc, "fix")
    steps[_checkout_index(steps)]["with"]["Ref"] = "main"
    return doc


def mut_raw_uses_quoted(text):
    """A raw reference reappears, at the file's first context call (in
    select), as a quoted scalar: GitHub reads
    the same path, and a line regex over `uses: ./` does not see it (found
    by the validation of #1307, on #889)."""
    old = "uses: " + SIDECAR_PREFIX + CONTEXT_ACTION + "\n"
    if old not in text:
        sys.exit("::error::Gate 104 self-test: no {0!r} line found; update the self-test "
                 "alongside the workflow.".format(old.strip()))
    return text.replace(old, 'uses: "' + RAW_PREFIX + CONTEXT_ACTION + '"\n', 1)


def mut_raw_uses_unnormalised(doc):
    """A reference that starts in the trusted copy and climbs back out of it
    (`./.wc-pristine-repo/../.github/actions/...`) resolves in the workspace."""
    steps = _job_steps(doc, "fix")
    step = next(s for s in steps
                if str((s or {}).get("uses", "")).startswith(SIDECAR_PREFIX + CONTEXT_ACTION))
    step["uses"] = "./" + SIDECAR_PATH + "/../.github/actions/" + CONTEXT_ACTION
    return doc


def mut_agent_capitalised_before_checkout(doc):
    """review's agent step is spelled Anthropics/Claude-Code-Action (GitHub
    folds an action's owner and name) and moved ahead of the trusted copy."""
    steps = _job_steps(doc, "review")
    i = next(i for i, s in enumerate(steps)
             if AGENT_USES in str((s or {}).get("uses", "")))
    agent = steps.pop(i)
    agent["uses"] = "Anthropics/Claude-Code-Action@" + agent["uses"].split("@", 1)[1]
    steps.insert(0, agent)
    return doc


def mut_continue_on_error_expression(doc):
    """continue-on-error takes an expression too: anything but a literal
    false can let a failed trusted-copy checkout pass."""
    steps = _job_steps(doc, "fix")
    steps[_checkout_index(steps)]["continue-on-error"] = "${{ !cancelled() }}"
    return doc


# (label, "doc" mutates the parsed workflow / "gitignore" mutates .gitignore
#  text / "text" mutates the workflow text, mutation function, substring the caught problem must contain)
MUTATIONS = [
    ("a raw uses: ./.github/actions/ reappears in fix (already sidecar-relative)",
     "doc", mut_raw_uses_reintroduced, "rule (a)"),
    ("the trusted-copy checkout is moved after a composite reference in review",
     "doc", mut_checkout_moved_after, "rule (b)"),
    ("the trusted-copy checkout is dropped from readiness, orphaning its references",
     "doc", mut_checkout_dropped, "rule (b)"),
    ("the trusted-copy checkout's ref: becomes a literal branch in fix",
     "doc", mut_ref_changed, "rule (c)"),
    ("continue-on-error: true is added to the trusted-copy checkout in fix",
     "doc", mut_continue_on_error, "rule (d)"),
    ("the .gitignore entry for .wc-pristine-repo is removed",
     "gitignore", mut_gitignore_removed, "rule (e)"),
    ("a raw uses: ./.github/actions/ reappears in select -- outside Gate 98's own "
     "JOBS, proving rule (a) admits no per-job carve-out",
     "doc", mut_raw_uses_outside_jobs_tuple, "rule (a)"),
    ("the write-protect step is dropped from fix, leaving the sidecar writable",
     "doc", mut_write_protect_dropped, "rule (f)"),
    ("gate-suite-fix resolves the contained gate suite from the workspace (spec 095)",
     "doc", mut_gate_job_raw_reference, "rule (a)"),
    ("prove-gate's trusted copy goes back to github.sha",
     "doc", mut_prove_gate_side_ref_sha, "rule (h)"),
    ("prove's workspace checkout loses its default-branch ref",
     "doc", mut_prove_root_ref_dropped, "rule (h)"),
    ("select can run on the pull_request trigger with its checkouts still at github.sha",
     "doc", mut_select_runs_on_pull_request, "rule (h)"),
    ("prove-gate's trusted copy names this repository as an expression, at github.sha",
     "doc", mut_prove_gate_side_repo_spelled_out, "rule (h)"),
    ("a pull_request_review trigger is added with every other job still at github.sha",
     "doc", mut_review_trigger_added, "rule (h)"),
    ("prove's workspace checkout names a literal owner/name with no ref",
     "doc", mut_prove_root_repo_literal, "rule (h)"),
    ("prove-gate's trusted copy names another repository by expression, at the default branch",
     "doc", mut_prove_gate_side_other_repo, "rule (h)"),
    ("a workflow_call trigger is added with every other job still at github.sha",
     "doc", mut_workflow_call_trigger_added, "rule (h)"),
    ("prove-gate's workspace checkout is spelled Actions/Checkout and loses its ref",
     "doc", mut_prove_gate_root_checkout_capitalised, "rule (h)"),
    ("prove's workspace checkout adds REF: github.sha beside its default-branch ref",
     "doc", mut_prove_root_ref_twice_in_cases, "rule (h)"),
    ("fix's trusted-copy checkout adds Ref: main beside its github.sha ref",
     "doc", mut_ref_changed_capitalised, "rule (c)"),
    ("a raw uses: reappears in select as a quoted scalar",
     "text", mut_raw_uses_quoted, "rule (a)"),
    ("a uses: in fix climbs out of the trusted copy with ..",
     "doc", mut_raw_uses_unnormalised, "rule (a)"),
    ("review's agent step is spelled Anthropics/Claude-Code-Action and moved before the trusted copy",
     "doc", mut_agent_capitalised_before_checkout, "rule (b)"),
    ("fix's trusted-copy checkout gets continue-on-error: ${{ !cancelled() }}",
     "doc", mut_continue_on_error_expression, "rule (d)"),
]


def main():
    use_utf8_stdout()
    self_test = "--self-test" in sys.argv[1:]
    if not os.path.isfile(WORKFLOW):
        sys.exit("::error::run this from the repository root; {0} not found.".format(WORKFLOW))
    text = open(WORKFLOW, encoding="utf-8").read()
    gitignore_text = open(GITIGNORE, encoding="utf-8").read() if os.path.isfile(GITIGNORE) else ""
    failures = []
    if self_test:
        base = check(text, gitignore_text)
        if base:
            failures += ["the shipped workflow already fails: {0}".format(p) for p in base]
        failures += pr_condition_case_failures()
        found, n_corpus, n_certain, n_known = corpus_failures()
        failures += found
        failures += evaluator_context_failures()
        failures += known_difference_reading_failures()
        for label, kind, mutate, expect in MUTATIONS:
            if kind == "doc":
                doc = mutate(yaml.safe_load(text))
                caught = check_doc(doc, gitignore_text)
            elif kind == "text":
                caught = check(mutate(text), gitignore_text)
            else:
                caught = check(text, mutate(gitignore_text))
            caught = [p for p in caught if expect in p]
            if caught:
                print("note: mutation caught ({0}): {1}".format(label, caught[0]))
            else:
                failures.append("mutation {0!r} was NOT caught by its rule ({1!r})".format(
                    label, expect))
    else:
        failures = check(text, gitignore_text)
    for f in failures:
        print("::error file={0}::Gate 104: {1}".format(WORKFLOW, f))
    if failures:
        return 1
    if self_test:
        print("Gate 104 self-test: rule (h)'s evaluator read {0} fixed condition(s) as "
              "expected; {1} mutation(s), each caught and attributed to its own "
              "rule.".format(len(PR_CONDITION_CASES), len(MUTATIONS)))
        print("Gate 104 self-test: evaluate_if agrees with GitHub's published evaluator on "
              "{0} corpus entries, and rule (h)'s evaluator on all {1} it reads as "
              "certain, apart from {2} known difference(s) where they follow the "
              "Actions runner.".format(n_corpus, n_certain, n_known))
    else:
        print("Gate 104: every uses: ./.github/actions/ reference in board-loop.yml "
              "resolves from the trusted copy, never the workspace.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
