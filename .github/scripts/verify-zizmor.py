#!/usr/bin/env python3
"""Gate - the pinned zizmor static analyser finds nothing unaccepted.

specs/132-workflow-trigger-security, contracts/zizmor-gate.md.

WHY THIS EXISTS
---------------
Every other gate here checks one named shape. None of them reads a workflow
the way an attacker does: an `${{ github.event.* }}` expanded inside a
`run:` script, a `pull_request_target` trigger, a persisted checkout
credential. zizmor does. This gate runs a version-pinned zizmor offline
over every workflow and composite action and fails on any finding that
`.github/scripts/zizmor-findings-waivers.json` does not record.

THE RULE
--------
1. `zizmor --version` equals the pin in .github/scripts/zizmor-pin.txt.
   A zizmor that is not installed at all fails only where the caller opts
   in with WING_COMMANDER_REQUIRE_ZIZMOR=true, which lint-workflows.yml's
   Gate 179 step sets (the same lint-only opt-in as Gate 171's isolation
   proof, #1235). Everywhere else the scan is skipped with a note naming
   why, and every other check below still runs: a local sweep; the board
   loop's and implement's contained gate suites when their
   wing-commander-install-zizmor step failed (Gate 194), or when the head
   pins another version than the trusted copy installed
   (contained-gate-suite.sh then runs the suite without it on PATH); and
   implement's retry-leg suite, which installs none. A wrong version, or
   an analyser that fails mid-scan, fails everywhere. Every run also checks that lint-workflows.yml's Gate 179
   step still sets the opt-in, so dropping it fails here instead of
   quietly skipping the scan in CI.
2. The file set is found by glob (workflows and composites, nested ones
   under `_shared/` included); an empty set fails, so a moved directory
   cannot turn the gate into a pass.
3. `zizmor --offline --format json --config .github/zizmor.yml <paths>`
   must print parsable JSON.
4. Each finding maps to (file, audit, location), plus the trigger for a
   workflow-level `dangerous-triggers` finding, whose location is the same
   for every trigger in one file (owner decision 2026-12-04, "key waivers
   by trigger"). Such a record must carry `trigger`, one of
   DANGEROUS_TRIGGERS, naming a trigger the workflow's `on:` has; no other
   record may carry one. A finding with no record fails, naming
   `file:line audit`. A record matching no finding is stale and fails;
   two records with one key fail.
5. `.github/zizmor.yml` must carry a non-empty `reason` for the disabled
   `self-repository` audit, and its `unpinned-uses` policy is the single
   home of the trusted-publisher list: a second copy of that list under
   .github/ fails.

Usage:
    python3 .github/scripts/verify-zizmor.py [--root DIR]
    python3 .github/scripts/verify-zizmor.py --self-test
"""
import argparse
import glob
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wc_lint_gate_source  # noqa: E402

PIN_PATH = ".github/scripts/zizmor-pin.txt"
CONFIG_PATH = ".github/zizmor.yml"
REGISTER_PATH = ".github/scripts/zizmor-findings-waivers.json"
# The owner-approved publisher names (spec 132 Q1). The patterns themselves
# live only in CONFIG_PATH; this is the closed set of names a policy key may
# use, so adding a publisher there is an owner decision this gate refuses.
APPROVED_PUBLISHERS = frozenset(("actions", "github", "anthropics"))
IGNORE_COMMENT_RE = re.compile(r"#\s*zizmor\s*:\s*ignore", re.IGNORECASE)
LOCATION_RE = re.compile(r"^(workflow|step:.+|job:[^/]+(/step:.+)?)$")
REQUIRED_FIELDS = ("file", "audit", "location", "reason", "control", "issue")
# The triggers zizmor's dangerous-triggers audit reports (1.33.1). A record
# naming any other trigger fails, so a typo cannot become a stale-looking
# but silently tolerated entry.
DANGEROUS_TRIGGERS = frozenset(("pull_request_target", "workflow_run",
                                "issue_comment"))
UNKNOWN_TRIGGER = "<unknown>"
# The analyser is required only where the caller opts in (rule 1).
OPT_IN = "WING_COMMANDER_REQUIRE_ZIZMOR"
LINT_WORKFLOW = ".github/workflows/lint-workflows.yml"
# The only home of the trusted-publisher policy is CONFIG_PATH; these are
# the places a second copy would plausibly appear.
HOME_SCAN_GLOBS = (".github/**/*.yml", ".github/**/*.yaml", ".github/**/*.json",
                   ".github/**/*.txt", ".github/scripts/*.py")


def _read(root, rel):
    with io.open(os.path.join(root, rel), encoding="utf-8") as fh:
        return fh.read()


def discover(root):
    files = sorted(
        glob.glob(os.path.join(root, ".github", "workflows", "*.yml"))
        + glob.glob(os.path.join(root, ".github", "workflows", "*.yaml"))
        + glob.glob(os.path.join(root, ".github", "actions", "**", "action.yml"),
                    recursive=True)
        + glob.glob(os.path.join(root, ".github", "actions", "**", "action.yaml"),
                    recursive=True))
    return [os.path.relpath(p, root).replace(os.sep, "/") for p in files]


def read_pin(root):
    try:
        text = _read(root, PIN_PATH)
    except OSError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("version="):
            return line.split("=", 1)[1].strip() or None
    return None


def _on_path(name):
    """True when some directory of the PATH subprocess searches holds an
    entry called `name`, runnable or not (a dangling link included). A
    directory this user cannot read counts as holding none."""
    for d in os.get_exec_path():
        try:
            if os.path.lexists(os.path.join(d or ".", name)):
                return True
        except OSError:
            continue
    return False


def run_zizmor(root, files):
    """-> (version_text, json_text); version_text None when not installed,
    json_text None when the installed analyser failed during the scan."""
    try:
        v = subprocess.run(["zizmor", "--version"], capture_output=True,
                           text=True, cwd=root, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        # The PATH search raises PermissionError, not FileNotFoundError,
        # when any PATH directory is closed to this user (the contained
        # suite's sandbox user under the runner's PATH), zizmor or no
        # zizmor; and FileNotFoundError when a `zizmor` entry exists but
        # cannot start (a dangling link, a missing shebang interpreter or
        # loader). Only with no `zizmor` entry on PATH is it not installed.
        if isinstance(e, (FileNotFoundError, PermissionError)) and not _on_path("zizmor"):
            return None, ""
        # Installed but unrunnable (no exec bit, a broken entry, a hung
        # --version): a wrong version, which fails everywhere -- not "not
        # installed", which the opt-in may skip.
        return "unrunnable ({0})".format(type(e).__name__), None
    ver = (v.stdout or "").strip()
    cfg = os.path.join(root, CONFIG_PATH)
    try:
        p = subprocess.run(
            ["zizmor", "--offline", "--format", "json", "--config", cfg] + files,
            capture_output=True, text=True, cwd=root, timeout=600)
    except (OSError, subprocess.SubprocessError):
        # A timeout or a vanished binary mid-scan is a failure, not a
        # traceback -- and not "not installed", which the opt-in may skip.
        return ver, None
    # zizmor exits non-zero when it has findings; the JSON is what counts.
    return ver, p.stdout


def _step_label(step, index):
    if isinstance(step, dict):
        if step.get("id"):
            return str(step["id"])
        if step.get("name"):
            return str(step["name"])
    return "#{0}".format(index)


def location_of(finding, doc):
    """Stable location for a finding: workflow, job:<id>,
    job:<id>/step:<id-or-name>, or step:<id-or-name> inside a composite
    action; never a line."""
    locs = finding.get("locations") or []
    route = []
    for loc in locs:
        sym = loc.get("symbolic") or {}
        if sym.get("kind") in (None, "Primary") or not route:
            r = ((sym.get("route") or {}).get("route")) or []
            if r:
                route = r
                if sym.get("kind") == "Primary":
                    break
    keys = [c.get("Key") if "Key" in c else c.get("Index")
            for c in route if isinstance(c, dict)]
    job = step = None
    if len(keys) >= 2 and keys[0] == "jobs" and isinstance(keys[1], str):
        job = keys[1]
    elif len(keys) >= 3 and keys[0] == "runs" and keys[1] == "steps" \
            and isinstance(keys[2], int):
        # A composite action: its steps live under runs.steps.
        steps = ((doc or {}).get("runs") or {}).get("steps") or []
        idx = keys[2]
        return "step:{0}".format(_step_label(
            steps[idx] if idx < len(steps) else None, idx))
    if job and len(keys) >= 4 and keys[2] == "steps" and isinstance(keys[3], int):
        steps = ((doc or {}).get("jobs") or {}).get(job, {}).get("steps") or []
        idx = keys[3]
        step = _step_label(steps[idx] if idx < len(steps) else None, idx)
    if job and step:
        return "job:{0}/step:{1}".format(job, step)
    if job:
        return "job:{0}".format(job)
    return "workflow"


def _finding_file(finding):
    # zizmor 1.33.1 names the input path `verbatim_path`; older releases
    # used `given_path`.
    for loc in finding.get("locations") or []:
        key = ((loc.get("symbolic") or {}).get("key") or {}).get("Local") or {}
        for field in ("verbatim_path", "given_path"):
            if key.get(field):
                path = str(key[field]).replace(os.sep, "/")
                return path[2:] if path.startswith("./") else path
    return None


def _primary_first(finding):
    """Locations with the Primary one first: zizmor lists Hidden and
    Related context locations too, and the line a finding names is its
    Primary location's."""
    locs = list(finding.get("locations") or [])
    return sorted(locs, key=lambda l: (
        (l.get("symbolic") or {}).get("kind") != "Primary"))


def _finding_line(finding):
    for loc in _primary_first(finding):
        pt = (((loc.get("concrete") or {}).get("location") or {})
              .get("start_point") or {})
        if "row" in pt:
            return int(pt["row"]) + 1
    return 0


def _triggers_of(doc):
    """-> the trigger names of a workflow's `on:` (PyYAML reads the bare key
    `on` as True), in document order; [] when it has none."""
    on = None
    if isinstance(doc, dict):
        on = doc.get("on", doc.get(True))
    if isinstance(on, str):
        return [on]
    if isinstance(on, list):
        return [str(t) for t in on]
    if isinstance(on, dict):
        return [str(t) for t in on]
    return []


def trigger_of(finding, doc):
    """The trigger a workflow-level dangerous-triggers finding names, read
    from its Primary location: `on.<trigger>` (mapping form), `on[<i>]`
    (list form) or `on` itself (a single-trigger string). UNKNOWN_TRIGGER
    when none of those resolves, so no record can match it."""
    for loc in _primary_first(finding)[:1]:
        route = (((loc.get("symbolic") or {}).get("route") or {})
                 .get("route")) or []
        if not route or not isinstance(route[0], dict) or route[0].get("Key") != "on":
            break
        triggers = _triggers_of(doc)
        if len(route) >= 2 and isinstance(route[1], dict):
            if isinstance(route[1].get("Key"), str):
                return route[1]["Key"]
            idx = route[1].get("Index")
            if isinstance(idx, int) and 0 <= idx < len(triggers):
                return triggers[idx]
        elif len(route) == 1 and len(triggers) == 1:
            return triggers[0]
    return UNKNOWN_TRIGGER


def _keyed_by_trigger(audit, location):
    return audit == "dangerous-triggers" and location == "workflow"


def _where(location, trigger):
    return location if trigger is None else "{0}, trigger {1}".format(location, trigger)


def _key_text(k):
    text = "{0} {1} {2}".format(*k[:3])
    return text if k[3] is None else "{0} trigger `{1}`".format(text, k[3])


def map_findings(root, payload):
    """-> [(file, audit, location, line, trigger)]; trigger is None except
    on a workflow-level dangerous-triggers finding. Ignored findings are
    skipped."""
    out, docs = [], {}
    for f in payload:
        if not isinstance(f, dict) or f.get("ignored"):
            continue
        rel = _finding_file(f)
        if rel is None:
            rel = "<unknown>"
        if rel not in docs:
            try:
                docs[rel] = yaml.safe_load(_read(root, rel))
            except (OSError, yaml.YAMLError):
                docs[rel] = None
        audit, loc = str(f.get("ident", "")), location_of(f, docs[rel])
        trig = trigger_of(f, docs[rel]) if _keyed_by_trigger(audit, loc) else None
        out.append((rel, audit, loc, _finding_line(f), trig))
    return out


def load_register(root):
    """-> (entries, failures)."""
    try:
        data = json.loads(_read(root, REGISTER_PATH))
    except OSError:
        return [], ["{0}: cannot read the findings register.".format(REGISTER_PATH)]
    except ValueError as e:
        return [], ["{0}: not valid JSON ({1}).".format(REGISTER_PATH, e)]
    # `waivers` is the key gate 124 (verify-waiver-citations.py) reads in
    # every *-waivers.json register.
    if not isinstance(data, dict) or not isinstance(data.get("waivers"), list):
        return [], ["{0}: must be an object with a `waivers` array."
                    .format(REGISTER_PATH)]
    failures, entries = [], []
    for i, e in enumerate(data["waivers"]):
        where = "{0} waivers[{1}]".format(REGISTER_PATH, i)
        if not isinstance(e, dict):
            failures.append("{0}: not an object.".format(where))
            continue
        for k in REQUIRED_FIELDS:
            if k not in e:
                failures.append("{0}: missing `{1}`.".format(where, k))
        for k in ("reason", "control", "file", "audit"):
            if k in e and not (isinstance(e[k], str) and e[k].strip()):
                failures.append("{0}: `{1}` must be a non-empty string."
                                .format(where, k))
        loc = e.get("location")
        if isinstance(loc, str) and not LOCATION_RE.match(loc):
            failures.append("{0}: location `{1}` must be `workflow`, "
                            "`job:<id>` or `job:<id>/step:<id-or-name>`."
                            .format(where, loc))
        if _keyed_by_trigger(e.get("audit"), loc):
            trig = e.get("trigger")
            if "trigger" not in e:
                failures.append("{0}: missing `trigger` (a workflow-level "
                                "dangerous-triggers record names its trigger)."
                                .format(where))
            elif not (isinstance(trig, str) and trig in DANGEROUS_TRIGGERS):
                failures.append("{0}: trigger `{1}` is not one dangerous-triggers "
                                "reports ({2}).".format(
                                    where, trig, ", ".join(sorted(DANGEROUS_TRIGGERS))))
            elif isinstance(e.get("file"), str):
                try:
                    doc = yaml.safe_load(_read(root, e["file"]))
                except (OSError, yaml.YAMLError):
                    doc = None
                if trig not in _triggers_of(doc):
                    failures.append("{0}: stale record: `{1}` has no `{2}` "
                                    "trigger.".format(where, e["file"], trig))
        elif "trigger" in e:
            failures.append("{0}: `trigger` belongs only on a workflow-level "
                            "dangerous-triggers record.".format(where))
        iss = e.get("issue")
        if iss is None:
            if not (e.get("permanent") is True
                    and str(e.get("permanent_reason", "")).strip()):
                failures.append("{0}: `issue` null needs `permanent: true` "
                                "and a `permanent_reason`.".format(where))
        elif not (isinstance(iss, str) and re.match(r"^#[0-9]+$", iss)):
            failures.append("{0}: `issue` must be \"#N\" or null.".format(where))
        if isinstance(e.get("file"), str) and not os.path.exists(
                os.path.join(root, e["file"])):
            failures.append("{0}: file `{1}` does not exist.".format(where, e["file"]))
        entries.append(e)
    return entries, failures


def self_repository_reason(text):
    """-> the non-empty reason recorded for the disabled self-repository
    audit, or None."""
    lines = text.splitlines()
    in_block = False
    for i, line in enumerate(lines):
        if re.match(r"^\s*self-repository:\s*$", line):
            in_block, indent = True, len(line) - len(line.lstrip())
            continue
        if not in_block:
            continue
        if line.strip() and not line.lstrip().startswith("#") and (
                len(line) - len(line.lstrip())) <= indent:
            return None
        if re.match(r"^\s*disable:\s*true\s*$", line):
            m = re.match(r"^\s*#\s*reason:\s*(.*?)\s*$", lines[i - 1]) if i else None
            return m.group(1) if m and m.group(1) else None
    return None


def check_config(root):
    failures = []
    try:
        cfg = yaml.safe_load(_read(root, CONFIG_PATH)) or {}
    except OSError:
        return ["{0}: missing.".format(CONFIG_PATH)]
    except yaml.YAMLError as e:
        return ["{0}: not valid YAML ({1}).".format(CONFIG_PATH, e)]
    sr = ((cfg.get("rules") or {}).get("self-repository")) or {}
    # zizmor rejects unknown keys in its config, so the reason lives in a
    # `# reason: <text>` comment on the line directly above `disable: true`
    # inside the `self-repository:` block (research D5).
    if sr.get("disable") is True and not self_repository_reason(
            _read(root, CONFIG_PATH)):
        failures.append("{0}: the disabled `self-repository` audit needs a "
                        "non-empty `reason`.".format(CONFIG_PATH))
    if "self-repository" not in ((cfg.get("rules") or {})):
        failures.append("{0}: `rules.self-repository` is missing; its "
                        "disable and reason are the record of why that audit "
                        "is off.".format(CONFIG_PATH))
    pol = ((((cfg.get("rules") or {}).get("unpinned-uses")) or {})
           .get("config") or {}).get("policies")
    if not isinstance(pol, dict):
        failures.append("{0}: `rules.unpinned-uses.config.policies` is "
                        "missing.".format(CONFIG_PATH))
    else:
        # The trusted list is read from its one home; each key must be an
        # approved publisher's `<name>/*` or the `*` catch-all.
        trusted = set()
        for pat, mode in pol.items():
            m = re.match(r"^([^/*]+)/\*$", str(pat))
            if str(pat) == "*":
                continue
            if not m or m.group(1) not in APPROVED_PUBLISHERS:
                failures.append("{0}: policy key `{1}` is outside the "
                                "owner-approved trusted publishers."
                                .format(CONFIG_PATH, pat))
            elif mode != "ref-pin":
                failures.append("{0}: policy `{1}` must be `ref-pin` (trusted "
                                "publisher).".format(CONFIG_PATH, pat))
            else:
                trusted.add(m.group(1))
        for name in sorted(APPROVED_PUBLISHERS - trusted):
            failures.append("{0}: trusted publisher `{1}/*` is missing from "
                            "the policies.".format(CONFIG_PATH, name))
        if pol.get("*") != "hash-pin":
            failures.append("{0}: policy `*` must be `hash-pin`.".format(CONFIG_PATH))
    for name, rule in sorted(((cfg.get("rules") or {}).items())):
        if name != "self-repository" and isinstance(rule, dict) \
                and rule.get("disable"):
            failures.append("{0}: audit `{1}` is disabled; only "
                            "`self-repository` may be.".format(CONFIG_PATH, name))
    return failures


def check_inline_ignores(root, files):
    """A `# zizmor: ignore` comment would hide a finding from the register."""
    failures = []
    for rel in files:
        try:
            text = _read(root, rel)
        except OSError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if IGNORE_COMMENT_RE.search(line):
                failures.append("{0}:{1}: inline `zizmor: ignore` comment; "
                                "record the finding in {2} instead."
                                .format(rel, n, REGISTER_PATH))
    return failures


def check_single_home(root):
    """A second copy of the trusted-publisher list under .github/ fails."""
    failures = []
    needle = re.compile(r"""["']?actions/\*["']?\s*:\s*["']?ref-pin""")
    for g in HOME_SCAN_GLOBS:
        for p in glob.glob(os.path.join(root, g), recursive=True):
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if rel == CONFIG_PATH or "/fixtures/" in rel:
                continue
            try:
                text = _read(root, rel)
            except OSError:
                continue
            if needle.search(text):
                failures.append("{0}: a second copy of the trusted-publisher "
                                "list; its one home is {1}.".format(rel, CONFIG_PATH))
    return failures


DEPENDABOT_PATH = ".github/dependabot.yml"


def _dir_glob_re(pattern):
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile("^" + out + "$")


def check_dependabot_coverage(root):
    """Every composite action directory must match a Dependabot
    `directories` glob, or its SHA pins are never bumped."""
    try:
        cfg = yaml.safe_load(_read(root, DEPENDABOT_PATH)) or {}
    except OSError:
        return ["{0}: missing; the SHA pins are never bumped.".format(DEPENDABOT_PATH)]
    except yaml.YAMLError as e:
        return ["{0}: not valid YAML ({1}).".format(DEPENDABOT_PATH, e)]
    pats = []
    for u in cfg.get("updates") or []:
        if isinstance(u, dict) and u.get("package-ecosystem") == "github-actions":
            pats += [str(d) for d in (u.get("directories") or [])]
            if u.get("directory"):
                pats.append(str(u["directory"]))
    res = [_dir_glob_re(p) for p in pats]
    failures = []
    for f in discover(root):
        if not f.startswith(".github/actions/"):
            continue
        d = "/" + os.path.dirname(f)
        if not any(r.match(d) for r in res):
            failures.append("{0}: composite directory `{1}` matches no "
                            "github-actions `directories` entry, so Dependabot "
                            "never bumps its pins.".format(DEPENDABOT_PATH, d))
    return failures


def proof_required(environ):
    """The analyser is required only where the caller opts in (rule 1)."""
    return environ.get(OPT_IN) == "true"


def opt_in_problems(lint_wf):
    """Every lint-workflows.yml step that runs this gate without --self-test
    must set the opt-in, or the lint run would turn a failed install into
    a skip note with nothing failing."""
    return wc_lint_gate_source.opt_in_problems(
        lint_wf, "verify-zizmor.py", OPT_IN, "skip the analyser when it is not installed")


def lint_opt_in_problems(root):
    try:
        lint_wf = yaml.safe_load(_read(root, LINT_WORKFLOW)) or {}
    except OSError:
        return ["{0}: missing, so the Gate 179 opt-in cannot be checked."
                .format(LINT_WORKFLOW)]
    except yaml.YAMLError as e:
        return ["{0}: not valid YAML ({1}).".format(LINT_WORKFLOW, e)]
    return opt_in_problems(lint_wf)


def evaluate(root, runner=run_zizmor, environ=None, notes=None):
    """-> failures. A skipped scan (rule 1) appends its reason to `notes`."""
    environ = os.environ if environ is None else environ
    notes = [] if notes is None else notes
    failures = []
    pin = read_pin(root)
    if pin is None:
        failures.append("{0}: no `version=` line; the analyser version is "
                        "unpinned.".format(PIN_PATH))
    files = discover(root)
    if not files:
        failures.append("no workflow or composite action files were found "
                        "under .github/; refusing to pass on an empty set.")
    failures += check_config(root)
    failures += check_inline_ignores(root, files)
    failures += check_single_home(root)
    failures += check_dependabot_coverage(root)
    entries, reg_failures = load_register(root)
    failures += reg_failures
    # Duplicate records need no analyser, so a skipped scan still finds them.
    keys = {}
    for e in entries:
        k = (e.get("file"), e.get("audit"), e.get("location"), e.get("trigger"))
        if k in keys:
            failures.append("duplicate record for {0}.".format(_key_text(k)))
        keys[k] = e
    if files and pin is not None:
        ver, out = runner(root, files)
        if ver is None and proof_required(environ):
            failures.append("analyser missing or wrong version: zizmor is not "
                            "installed (need {0}).".format(pin))
        elif ver is None:
            notes.append("note: zizmor {0} is not installed; {1} is not set, so "
                         "the analyser scan is skipped (it is required on the "
                         "lint runner), and with it the unwaived-finding and "
                         "stale-record checks. Every other check ran.".format(pin, OPT_IN))
        elif ver.split()[-1:] != [pin]:
            failures.append("analyser missing or wrong version: found `{0}`, "
                            "need {1}.".format(ver, pin))
        elif out is None:
            failures.append("zizmor {0} failed during the scan (timeout or "
                            "crash); refusing to read it as clean.".format(pin))
        else:
            try:
                payload = json.loads(out)
                if not isinstance(payload, list):
                    raise ValueError("top level is not an array")
            except ValueError as e:
                failures.append("zizmor output is not parsable JSON ({0}); "
                                "refusing to read it as clean.".format(e))
                payload = None
            if payload is not None:
                findings = map_findings(root, payload)
                seen = set()
                counts = {}
                for f, audit, loc, line, trig in findings:
                    k = (f, audit, loc, trig)
                    counts[k] = counts.get(k, 0) + 1
                    if k in keys and counts[k] > 1:
                        failures.append("{0}:{1} {2} ({3}): a second finding "
                                        "under one waiver record; each "
                                        "finding needs its own record."
                                        .format(f, line, audit, _where(loc, trig)))
                    elif k in keys:
                        seen.add(k)
                    else:
                        failures.append("{0}:{1} {2} ({3}): unwaived finding."
                                        .format(f, line, audit, _where(loc, trig)))
                for k in keys:
                    if k not in seen:
                        failures.append("stale record: {0} matches no "
                                        "current finding.".format(_key_text(k)))
    return failures


# ---------------------------------------------------------------- self-test

def _finding(file, audit, route, row=3):
    return {"ident": audit, "ignored": False, "locations": [{
        "symbolic": {"kind": "Primary", "key": {"Local": {"verbatim_path": file}},
                     "route": {"route": route}},
        "concrete": {"location": {"start_point": {"row": row, "column": 0}}}}]}


STEP_ROUTE = [{"Key": "jobs"}, {"Key": "j"}, {"Key": "steps"}, {"Index": 0}]
WF = ("on: push\njobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n"
      "      - id: s\n        run: echo hi\n")
CFG = ("rules:\n  self-repository:\n    # reason: because\n    disable: true\n"
       "  unpinned-uses:\n    config:\n      policies:\n"
       "        \"actions/*\": ref-pin\n        \"github/*\": ref-pin\n"
       "        \"anthropics/*\": ref-pin\n        \"*\": hash-pin\n")


DEPENDABOT = ("version: 2\nupdates:\n  - package-ecosystem: github-actions\n"
              "    directories:\n      - \"/\"\n      - \"/.github/actions/**/*\"\n")
COMPOSITE = ("name: c\ndescription: d\nruns:\n  using: composite\n  steps:\n"
             "    - id: first\n      run: echo a\n      shell: bash\n"
             "    - id: relay\n      run: echo b\n      shell: bash\n")


def _scan_timeout_case():
    """run_zizmor must report a scan-time failure as a failed scan."""
    real = subprocess.run
    calls = []

    def fake(cmd, **kw):
        calls.append(cmd)
        if "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "zizmor 1.33.1\n", "")
        raise subprocess.TimeoutExpired(cmd, 600)
    subprocess.run = fake
    try:
        ver, out = run_zizmor(".", ["x"])
    finally:
        subprocess.run = real
    if ver == "zizmor 1.33.1" and out is None and len(calls) == 2:
        return 0
    print("SELF-TEST FAIL: a scan timeout must report a failed scan, not a "
          "missing analyser the opt-in could skip.")
    return 1


def _version_under_denied_path(with_entry):
    """run_zizmor's (version, json) when `zizmor --version` raises
    PermissionError and PATH is one directory, holding a non-runnable
    `zizmor` entry or nothing."""
    real, real_path = subprocess.run, os.environ.get("PATH")
    bindir = tempfile.mkdtemp(prefix="zizmor-selftest-path-")
    if with_entry:
        with io.open(os.path.join(bindir, "zizmor"), "w") as fh:
            fh.write("")

    def fake(cmd, **kw):
        raise PermissionError(13, "Permission denied")
    subprocess.run = fake
    os.environ["PATH"] = bindir
    try:
        return run_zizmor(".", ["x"])
    finally:
        subprocess.run = real
        if real_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = real_path
        shutil.rmtree(bindir, ignore_errors=True)


def _unrunnable_version_case():
    """An installed zizmor whose --version cannot run (PermissionError) is a
    failure even without the opt-in, never the 'not installed' skip; the
    same PermissionError with no zizmor on PATH (a PATH directory closed to
    this user) is 'not installed', which skips without the opt-in."""
    bad = 0
    ver, out = _version_under_denied_path(with_entry=True)
    d = _tree({})
    try:
        got = evaluate(d, lambda root, files: (ver, out), environ={})
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if ver is None or not any("wrong version" in g for g in got):
        bad += 1
        print("SELF-TEST FAIL: an installed zizmor whose --version cannot run must "
              "fail without the opt-in; got version {0!r}, failures {1}".format(ver, got))
    ver, out = _version_under_denied_path(with_entry=False)
    d = _tree({})
    try:
        notes = []
        got = evaluate(d, lambda root, files: (ver, out), environ={}, notes=notes)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if ver is not None or got or not notes:
        bad += 1
        print("SELF-TEST FAIL: a PermissionError from a PATH directory closed to "
              "this user, with no zizmor on PATH, must read as not installed and "
              "skip without the opt-in; got version {0!r}, failures {1}, notes {2}"
              .format(ver, got, notes))
    return bad


def _version_on_real_path(entry):
    """run_zizmor's (version, json), with the real subprocess, when PATH is
    one directory holding `entry`: "dangling" (a `zizmor` link to nothing,
    so the exec raises FileNotFoundError) or None (no `zizmor` at all)."""
    real_path = os.environ.get("PATH")
    bindir = tempfile.mkdtemp(prefix="zizmor-selftest-path-")
    if entry == "dangling":
        os.symlink(os.path.join(bindir, "gone", "zizmor"), os.path.join(bindir, "zizmor"))
    os.environ["PATH"] = bindir
    try:
        return run_zizmor(".", ["x"])
    finally:
        if real_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = real_path
        shutil.rmtree(bindir, ignore_errors=True)


def _broken_entry_case():
    """A `zizmor` entry on PATH that cannot start with FileNotFoundError (a
    dangling link; a missing shebang interpreter or loader is the same
    errno) is installed but unrunnable, so it fails without the opt-in;
    an empty PATH directory is still 'not installed'."""
    if os.name != "posix":
        return 0
    bad = 0
    ver, out = _version_on_real_path("dangling")
    d = _tree({})
    try:
        got = evaluate(d, lambda root, files: (ver, out), environ={})
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if ver is None or not any("wrong version" in g for g in got):
        bad += 1
        print("SELF-TEST FAIL: a broken zizmor entry on PATH (exec raises "
              "FileNotFoundError) must fail without the opt-in, not read as not "
              "installed; got version {0!r}, failures {1}".format(ver, got))
    ver, _ = _version_on_real_path(None)
    if ver is not None:
        bad += 1
        print("SELF-TEST FAIL: no zizmor on PATH must read as not installed; got "
              "version {0!r}".format(ver))
    return bad


def _tree(files):
    d = tempfile.mkdtemp(prefix="zizmor-selftest-")
    base = {".github/workflows/a.yml": WF, CONFIG_PATH: CFG,
            PIN_PATH: "version=1.33.1\n",
            DEPENDABOT_PATH: DEPENDABOT,
            REGISTER_PATH: json.dumps({"waivers": []})}
    base.update(files)
    for rel, text in base.items():
        if text is None:
            continue
        p = os.path.join(d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with io.open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
    return d


def _runner(version="1.33.1", payload=None, raw=None, scan_failed=False):
    def run(root, files):
        if version is None:
            return None, ""
        if scan_failed:
            return version, None
        return version, raw if raw is not None else json.dumps(payload or [])
    return run


def _entry(**kw):
    e = {"file": ".github/workflows/a.yml", "audit": "template-injection",
         "location": "job:j/step:s", "reason": "r", "control": "c",
         "issue": "#1"}
    e.update(kw)
    return e


TWO_TRIGGER_WF = WF.replace(
    "on: push\n", "on:\n  pull_request_target:\n  workflow_run:\n"
    "    workflows: [w]\n")


def _dt_entry(trigger):
    return _entry(audit="dangerous-triggers", location="workflow",
                  trigger=trigger)


def _dt_finding(route, row=1):
    return _finding(".github/workflows/a.yml", "dangerous-triggers", route, row)


TWO_TRIGGER_FINDINGS = [
    _dt_finding([{"Key": "on"}, {"Key": "pull_request_target"}], row=1),
    _dt_finding([{"Key": "on"}, {"Key": "workflow_run"}], row=2)]


def _real_analyser_policy_case():
    """FR-006/FR-009: with the shipped .github/zizmor.yml, the real analyser
    fails a tag-pinned action outside the trusted set and accepts a tag on a
    trusted publisher. Runs only when the pinned zizmor is installed; without
    it the gate fails with "analyser missing" where the opt-in is set (lint),
    and skips the scan with a note elsewhere (rule 1)."""
    pin = read_pin(".")
    try:
        ver = subprocess.run(["zizmor", "--version"], capture_output=True,
                             text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        ver = ""
    if not pin or ver.split()[-1:] != [pin]:
        print("note: real-analyser policy case skipped: zizmor {0} is not "
              "installed.".format(pin))
        return 0
    wf = ("on: push\npermissions: {}\njobs:\n  j:\n    runs-on: ubuntu-latest\n"
          "    steps:\n      - uses: actions/checkout@v5\n"
          "        with:\n          persist-credentials: false\n"
          "      - uses: docker/login-action@v3\n")
    d = _tree({".github/workflows/a.yml": wf,
               CONFIG_PATH: _read(".", CONFIG_PATH)})
    try:
        got = evaluate(d, environ={OPT_IN: "true"})
    finally:
        shutil.rmtree(d, ignore_errors=True)
    unpinned = [g for g in got if "unpinned-uses" in g]
    if len(unpinned) == 1 and "a.yml:10 " in unpinned[0]:
        return 0
    print("SELF-TEST FAIL: tag-pinned action outside the trusted set: wanted "
          "one unpinned-uses finding on a.yml:10 only, got {0}".format(got))
    return 1


def _opt_in_cases():
    """Rule 1: a missing analyser fails exactly under the opt-in, a failed
    scan fails without it, and lint-workflows.yml losing the opt-in on its
    Gate 179 step is caught."""
    bad = 0

    def fail(msg):
        print("SELF-TEST FAIL: " + msg)
        return 1
    if (not proof_required({OPT_IN: "true"}) or proof_required({})
            or proof_required({OPT_IN: "false"})
            or proof_required({"GITHUB_ACTIONS": "true"})):
        bad += fail("the analyser is not required exactly under " + OPT_IN)
    d = _tree({})
    try:
        notes = []
        got = evaluate(d, _runner(version=None), environ={}, notes=notes)
        if got or not any(OPT_IN in n and "not installed" in n for n in notes):
            bad += fail("opt-in unset + analyser missing must skip with a note "
                        "naming {0}; got failures {1}, notes {2}".format(OPT_IN, got, notes))
        notes = []
        got = evaluate(d, _runner(version=None), environ={OPT_IN: "true"}, notes=notes)
        if not any("zizmor is not installed" in g for g in got) or notes:
            bad += fail("opt-in set + analyser missing must fail; got {0}".format(got))
        got = evaluate(d, _runner(scan_failed=True), environ={})
        if not any("failed during the scan" in g for g in got):
            bad += fail("a failed scan must fail without the opt-in; got {0}".format(got))
        # The skip leaves every other check running.
        with io.open(os.path.join(d, CONFIG_PATH), "w", encoding="utf-8") as fh:
            fh.write(CFG.replace("# reason: because", "# reason:"))
        got = evaluate(d, _runner(version=None), environ={})
        if not any("non-empty `reason`" in g for g in got):
            bad += fail("a skipped scan must still run the config checks; got {0}".format(got))
        with io.open(os.path.join(d, REGISTER_PATH), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"waivers": [_entry(), _entry()]}))
        got = evaluate(d, _runner(version=None), environ={})
        if not any("duplicate record" in g for g in got):
            bad += fail("a skipped scan must still find a duplicate record; got {0}".format(got))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    here = os.path.dirname(os.path.abspath(__file__))
    real_root = os.path.normpath(os.path.join(here, "..", ".."))
    got = lint_opt_in_problems(real_root)
    if got:
        bad += fail("the real lint-workflows.yml fails the opt-in check: {0}".format(got))
    else:
        lint_wf = yaml.safe_load(_read(real_root, LINT_WORKFLOW))
        for label, drop in (("env removed", lambda s: s.pop("env", None)),
                            ("value false", lambda s: s.setdefault("env", {}).update(
                                {OPT_IN: "false"}))):
            clone = yaml.safe_load(yaml.safe_dump(lint_wf))
            for job in (clone.get("jobs") or {}).values():
                for step in (job or {}).get("steps") or []:
                    run = str((step or {}).get("run") or "")
                    if "verify-zizmor.py" in run and "--self-test" not in run:
                        drop(step)
            if not opt_in_problems(clone):
                bad += fail("lint-workflows.yml losing the {0} opt-in ({1}) is not "
                            "caught".format(OPT_IN, label))
        if not opt_in_problems({"jobs": {}}):
            bad += fail("a lint-workflows.yml that no longer runs the gate is not caught")
    return bad


def self_test():
    inj = [_finding(".github/workflows/a.yml", "template-injection", STEP_ROUTE)]
    cases = [
        ("clean", {}, _runner(payload=[]), None),
        ("unwaived finding", {}, _runner(payload=inj), "unwaived finding"),
        ("waived finding passes",
         {REGISTER_PATH: json.dumps({"waivers": [_entry()]})},
         _runner(payload=inj), None),
        ("stale record",
         {REGISTER_PATH: json.dumps({"waivers": [_entry()]})},
         _runner(payload=[]), "stale record"),
        ("duplicate record",
         {REGISTER_PATH: json.dumps({"waivers": [_entry(), _entry()]})},
         _runner(payload=inj), "duplicate record"),
        # US1 acceptance 2: an inline `${{ github.event.* }}` in `run:` is a
        # finding that fails naming file, line and audit; the same value
        # moved to `env:` yields no finding and passes.
        ("inline expansion names file line audit",
         {".github/workflows/a.yml": WF.replace(
             "echo hi", "echo ${{ github.event.issue.title }}")},
         _runner(payload=[_finding(".github/workflows/a.yml",
                                   "template-injection", STEP_ROUTE, row=6)]),
         "a.yml:7 template-injection"),
        # zizmor lists Hidden/Related context locations before the Primary
        # one; the line named must be the Primary location's.
        ("primary location names the line",
         {}, _runner(payload=[{"ident": "template-injection", "ignored": False,
                               "locations": [
             {"symbolic": {"kind": "Hidden",
                           "key": {"Local": {"verbatim_path": ".github/workflows/a.yml"}},
                           "route": {"route": STEP_ROUTE}},
              "concrete": {"location": {"start_point": {"row": 1, "column": 0}}}}]
             + _finding(".github/workflows/a.yml", "template-injection",
                        STEP_ROUTE, row=6)["locations"]}]),
         "a.yml:7 template-injection (job:j/step:s)"),
        ("self-repository reason left empty",
         {CONFIG_PATH: CFG.replace("# reason: because", "# reason:")},
         _runner(payload=[]), "non-empty `reason`"),
        ("env form passes",
         {".github/workflows/a.yml": WF.replace(
             "        run: echo hi\n",
             "        env:\n          T: ${{ github.event.issue.title }}\n"
             "        run: echo \"$T\"\n")},
         _runner(payload=[]), None),
        ("tag-pinned action outside the trusted set",
         {}, _runner(payload=[_finding(".github/workflows/a.yml",
                                       "unpinned-uses", STEP_ROUTE)]),
         "unpinned-uses (job:j/step:s): unwaived finding"),
        ("analyser missing", {}, _runner(version=None), "analyser missing"),
        ("wrong version", {}, _runner(version="zizmor 1.0.0"), "wrong version"),
        ("empty file set", {".github/workflows/a.yml": None},
         _runner(payload=[]), "empty set"),
        ("unparsable output", {}, _runner(raw="not json"), "not parsable"),
        ("self-repository reason removed",
         {CONFIG_PATH: CFG.replace("    # reason: because\n", "")},
         _runner(payload=[]), "non-empty `reason`"),
        ("trusted list second copy",
         {".github/scripts/other.json": "{\"actions/*\": \"ref-pin\"}"},
         _runner(payload=[]), "second copy"),
        ("policy differing from home",
         {CONFIG_PATH: CFG.replace('"*": hash-pin', '"*": ref-pin')},
         _runner(payload=[]), "must be `hash-pin`"),
        ("composite finding names its step",
         {".github/actions/c/action.yml": COMPOSITE},
         _runner(payload=[_finding(".github/actions/c/action.yml", "github-env",
                                   [{"Key": "runs"}, {"Key": "steps"},
                                    {"Index": 1}])]),
         "github-env (step:relay): unwaived finding"),
        ("composite waiver does not cover another step",
         {".github/actions/c/action.yml": COMPOSITE,
          REGISTER_PATH: json.dumps({"waivers": [_entry(
              file=".github/actions/c/action.yml", audit="github-env",
              location="step:relay")]})},
         _runner(payload=[_finding(".github/actions/c/action.yml", "github-env",
                                   [{"Key": "runs"}, {"Key": "steps"},
                                    {"Index": 0}])]),
         "github-env (step:first): unwaived finding"),
        ("deeply nested composite is covered by Dependabot",
         {".github/actions/_shared/a/b/c/action.yml": COMPOSITE},
         _runner(payload=[]), None),
        ("composite outside Dependabot's directories",
         {".github/actions/_shared/a/b/action.yml": COMPOSITE,
          DEPENDABOT_PATH: DEPENDABOT.replace("/.github/actions/**/*",
                                              "/.github/actions/*")},
         _runner(payload=[]), "matches no github-actions `directories`"),
        ("scan timeout fails", {},
         _runner(scan_failed=True), "failed during the scan"),
        ("two findings under one record",
         {".github/workflows/a.yml": TWO_TRIGGER_WF,
          REGISTER_PATH: json.dumps({"waivers": [_dt_entry("workflow_run")]})},
         _runner(payload=[
             _dt_finding([{"Key": "on"}, {"Key": "workflow_run"}]),
             _dt_finding([{"Key": "on"}, {"Key": "workflow_run"}], row=4)]),
         "a second finding under one waiver record"),
        # Key waivers by trigger (owner decision 2026-12-04): a workflow-level
        # dangerous-triggers finding has the same location for every trigger.
        ("two dangerous triggers, one record each, pass",
         {".github/workflows/a.yml": TWO_TRIGGER_WF,
          REGISTER_PATH: json.dumps({"waivers": [
              _dt_entry("pull_request_target"), _dt_entry("workflow_run")]})},
         _runner(payload=TWO_TRIGGER_FINDINGS), None),
        ("list-form triggers resolve by index",
         {".github/workflows/a.yml": WF.replace(
             "on: push\n", "on: [push, workflow_run, pull_request_target]\n"),
          REGISTER_PATH: json.dumps({"waivers": [
              _dt_entry("pull_request_target"), _dt_entry("workflow_run")]})},
         _runner(payload=[_dt_finding([{"Key": "on"}, {"Index": 1}]),
                          _dt_finding([{"Key": "on"}, {"Index": 2}])]), None),
        ("one-trigger string form resolves",
         {".github/workflows/a.yml": WF.replace("on: push\n",
                                                "on: pull_request_target\n"),
          REGISTER_PATH: json.dumps({"waivers": [
              _dt_entry("pull_request_target")]})},
         _runner(payload=[_dt_finding([{"Key": "on"}])]), None),
        ("the other trigger stays unwaived",
         {".github/workflows/a.yml": TWO_TRIGGER_WF,
          REGISTER_PATH: json.dumps({"waivers": [
              _dt_entry("pull_request_target")]})},
         _runner(payload=TWO_TRIGGER_FINDINGS),
         "(workflow, trigger workflow_run): unwaived finding"),
        ("duplicate trigger record",
         {".github/workflows/a.yml": TWO_TRIGGER_WF,
          REGISTER_PATH: json.dumps({"waivers": [
              _dt_entry("pull_request_target"), _dt_entry("workflow_run"),
              _dt_entry("workflow_run")]})},
         _runner(payload=TWO_TRIGGER_FINDINGS), "duplicate record for "
         ".github/workflows/a.yml dangerous-triggers workflow trigger `workflow_run`"),
        ("record naming a trigger the workflow lacks",
         {".github/workflows/a.yml": TWO_TRIGGER_WF,
          REGISTER_PATH: json.dumps({"waivers": [
              _dt_entry("pull_request_target"), _dt_entry("workflow_run"),
              _dt_entry("issue_comment")]})},
         _runner(payload=TWO_TRIGGER_FINDINGS), "has no `issue_comment` trigger"),
        ("trigger the workflow lacks fails with the scan skipped",
         {".github/workflows/a.yml": TWO_TRIGGER_WF,
          REGISTER_PATH: json.dumps({"waivers": [_dt_entry("issue_comment")]})},
         _runner(version=None), "has no `issue_comment` trigger"),
        ("unknown trigger",
         {".github/workflows/a.yml": TWO_TRIGGER_WF,
          REGISTER_PATH: json.dumps({"waivers": [
              _dt_entry("pull_request_target"), _dt_entry("workflow_run"),
              _dt_entry("push")]})},
         _runner(payload=TWO_TRIGGER_FINDINGS), "trigger `push` is not one"),
        ("workflow-level dangerous-triggers record without trigger",
         {".github/workflows/a.yml": TWO_TRIGGER_WF,
          REGISTER_PATH: json.dumps({"waivers": [_entry(
              audit="dangerous-triggers", location="workflow")]})},
         _runner(payload=TWO_TRIGGER_FINDINGS), "missing `trigger`"),
        ("trigger on another record",
         {REGISTER_PATH: json.dumps({"waivers": [_entry(trigger="workflow_run")]})},
         _runner(payload=inj), "`trigger` belongs only on"),
        ("unresolvable trigger is unwaived",
         {".github/workflows/a.yml": TWO_TRIGGER_WF,
          REGISTER_PATH: json.dumps({"waivers": [
              _dt_entry("pull_request_target"), _dt_entry("workflow_run")]})},
         _runner(payload=TWO_TRIGGER_FINDINGS + [
             _dt_finding([{"Key": "on"}, {"Index": 9}])]),
         "(workflow, trigger <unknown>): unwaived finding"),
        ("inline zizmor ignore",
         {".github/workflows/a.yml": WF.replace(
             "echo hi", "echo hi  # zizmor: ignore[template-injection]")},
         _runner(payload=[]), "inline `zizmor: ignore`"),
        ("another audit disabled",
         {CONFIG_PATH: CFG + "  template-injection:\n    disable: true\n"},
         _runner(payload=[]), "audit `template-injection` is disabled"),
        ("policy for an unapproved publisher",
         {CONFIG_PATH: CFG.replace('        "*": hash-pin',
                                   '        "docker/*": ref-pin\n'
                                   '        "*": hash-pin')},
         _runner(payload=[]), "outside the owner-approved"),
        ("trusted list copy in a gate script",
         # Built at run time, so this file's own text holds no copy of the list.
         {".github/scripts/other.py": "X = {'actions/" + "*': 'ref-pin'}\n"},
         _runner(payload=[]), "second copy"),
        ("record without control",
         {REGISTER_PATH: json.dumps({"waivers": [
             {k: v for k, v in _entry().items() if k != "control"}]})},
         _runner(payload=inj), "missing `control`"),
    ]
    bad = (_real_analyser_policy_case() + _scan_timeout_case() + _opt_in_cases()
           + _unrunnable_version_case() + _broken_entry_case())
    for name, files, runner, want in cases:
        d = _tree(files)
        try:
            got = evaluate(d, runner, environ={OPT_IN: "true"})
        finally:
            shutil.rmtree(d, ignore_errors=True)
        ok = (not got) if want is None else any(want in g for g in got)
        if not ok:
            bad += 1
            print("SELF-TEST FAIL: {0}: wanted {1!r}, got {2}".format(
                name, want, got))
    if bad:
        return 1
    print("verify-zizmor self-test: {0} cases ok.".format(len(cases)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    notes = []
    failures = evaluate(args.root, notes=notes) + lint_opt_in_problems(args.root)
    for n in notes:
        print(n)
    for f in failures:
        print("::error::verify-zizmor: {0}".format(f))
    if failures:
        return 1
    print("verify-zizmor: {0}".format(
        "the analyser scan was skipped; every other check holds." if notes
        else "no unwaived findings, no stale records."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
