#!/usr/bin/env python3
"""Gate 194 -- every credential-free gate-suite job installs the pinned
zizmor, safely, from one home.

WHY THIS EXISTS
---------------
Gate 179 (verify-zizmor.py) scans only where the analyser pinned in
.github/scripts/zizmor-pin.txt is on PATH. lint-workflows.yml installed it
and nothing else did, so the board loop's and implement's contained gate
suites skipped the scan with a note (#1399). wing-commander-install-zizmor
now installs it in each of those jobs too. An install there runs in a job
that later executes agent-written code, and an analyser on PATH that
cannot run fails Gate 179 everywhere (#1399's rule), so the shape of the
install is what this gate holds.

THE RULE
--------
1. The install has one home, .github/actions/_shared/install-zizmor.sh,
   which takes the pin file as its argument (never the workspace's by
   name); verifies the archive with `sha256sum -c` before `tar -x`; checks
   the extracted binary's `--version`; and appends to $GITHUB_PATH exactly
   once, after all three. The composite
   .github/actions/wing-commander-install-zizmor/action.yml runs it with
   the pin from beside itself ($GITHUB_ACTION_PATH/../../scripts/
   zizmor-pin.txt) and appends nothing itself. Its run body and the script
   are also executed under bash against a stub `curl` and fixture
   archives: a good archive lands on PATH; a wrong checksum, a binary that
   reports another version, a missing `curl`, a missing pin line each exit
   non-zero with nothing on PATH; a workspace with no verify-zizmor.py is a
   no-op; and a workspace pin that differs from the composite's is ignored.
   contained-gate-suite.sh, which takes that directory off the suite's
   PATH for a head that pins another version (Gate 155), names the same
   $RUNNER_TEMP/zizmor-bin.
2. Every credential-free gate-suite job (wc_gate_suite_sites.SITES) has a
   contained-gate-suite step and a step using the composite; every such
   install step is taken from the job's trusted copy (the same `./<dir>/`
   prefix as its contained-gate-suite step), marked
   `continue-on-error: true`, placed before the contained-gate-suite step,
   with no `if:` or exactly implement's pipeline-checkout guard (and that
   only in a job with an earlier `id: pipeline-checkout` step);
   and neither the job nor its workflow's top-level `env:` sets
   WING_COMMANDER_REQUIRE_ZIZMOR (a failed install there must skip the
   scan, not stall the loop).
3. lint-workflows.yml cannot use the composite (Gate 178: no `uses: ./`
   from a pull request's own tree), so its Gate 179 install step runs the
   same script with the pull request's own pin, and nothing else. No other
   file under .github/ downloads or installs zizmor: no zizmorcore/zizmor
   reference, no release archive name, no package-manager install.

--self-test applies one mutation per failure branch and asserts each is
caught for its own reason.

Usage: python3 .github/scripts/verify-install-zizmor.py [--self-test]
           [.github/actions/_shared/install-zizmor.sh]
The optional path names the install script this gate statically checks
and runs against fixture archives; lint-workflows.yml passes it, so
verify-gate-wiring.py sees that run-local-gates.py runs the script lint
runs (#825). It must be that one home.
"""
import copy
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from wc_gate_suite_sites import CONTAINED_COMPOSITE, SITES  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
COMPOSITE = "wing-commander-install-zizmor"
COMPOSITE_PATH = ".github/actions/{0}/action.yml".format(COMPOSITE)
SCRIPT_PATH = ".github/actions/_shared/install-zizmor.sh"
SUITE_SCRIPT_PATH = ".github/actions/_shared/contained-gate-suite.sh"
COMPOSITE_CALL = ('bash "$GITHUB_ACTION_PATH/../_shared/install-zizmor.sh" '
                  '"$GITHUB_ACTION_PATH/../../scripts/zizmor-pin.txt"')
LINT = "lint-workflows.yml"
LINT_INSTALL_STEP = "Install the pinned zizmor for Gate 179 (checksum-verified)"
LINT_CALL = "bash .github/actions/_shared/install-zizmor.sh .github/scripts/zizmor-pin.txt"
OPT_IN = "WING_COMMANDER_REQUIRE_ZIZMOR"
SCRIPT_BINDIR = 'bindir="$RUNNER_TEMP/zizmor-bin"'
SUITE_BINDIR = 'zizmor_bin="${RUNNER_TEMP:-}/zizmor-bin"'
PIN_ARG_RE = re.compile(r'^\s*pin="\$\{1:\?', re.MULTILINE)
PATH_APPEND_RE = re.compile(r'>>\s*"?\$\{?GITHUB_PATH\}?"?')
# Any other way to fetch or install the analyser: the release repository
# by any URL or `gh release download -R`, a release archive by name, or a
# package-manager install.
SECOND_HOME_RES = (
    re.compile(r"(?:zizmorcore|woodruffw)/zizmor"),
    re.compile(r"zizmor-(?:x86_64|aarch64|i686|arm)"),
    re.compile(r"\b(?:pip3?|pipx|uv|cargo|brew|npm|apt-get|apk|conda)\b[^\n]*\binstall\b"
               r"[^\n]*\bzizmor\b"),
    re.compile(r"\b(?:uvx|pipx run)\s+zizmor\b"),
)
SELF_PATH = ".github/scripts/" + os.path.basename(__file__)
# The only trees the one-home scan skips: the gates' own fixtures.
FIXTURE_PARENT = ".github/scripts"
# The only `if:` an install step may carry: none (board-loop), or the guard
# implement's actionlint install uses, which runs it wherever a suite can
# run. Anything else (`if: false`) could switch the install off with Gate
# 179 skipping its scan quietly.
ALLOWED_INSTALL_IFS = (
    None,
    "steps.pipeline-checkout.outcome == 'success' && "
    "hashFiles('.github/scripts/run-local-gates.py') != ''",
)
# The step the guard reads; the guard is allowed only in a job that has it.
GUARD_STEP_ID = "pipeline-checkout"


def _read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8") as f:
        return f.read()


def _code(text):
    """The text without its comment lines."""
    return "\n".join(ln for ln in text.splitlines() if not ln.strip().startswith("#"))


def composite_body(doc):
    steps = ((doc or {}).get("runs") or {}).get("steps") or []
    runs = [s for s in steps if isinstance(s, dict) and "run" in s]
    if len(runs) != 1:
        return None
    return runs[0]


def _first(lines, pred):
    for i, line in enumerate(lines):
        if pred(line):
            return i
    return None


def order_problems(label, body):
    """Checksum before extraction, $GITHUB_PATH appended once, last."""
    problems = []
    code = _code(body)
    lines = code.splitlines()
    if "set -euo pipefail" not in code:
        problems.append("{0}: the script must run under set -euo pipefail".format(label))
    check = _first(lines, lambda ln: "sha256sum -c" in ln)
    extract = _first(lines, lambda ln: re.search(r"\btar\b.*-\w*x", ln))
    version = _first(lines, lambda ln: "--version" in ln)
    appends = [i for i, ln in enumerate(lines) if PATH_APPEND_RE.search(ln)]
    if check is None:
        problems.append("{0}: no `sha256sum -c` checksum check".format(label))
    if extract is None:
        problems.append("{0}: no `tar -x` extraction".format(label))
    if check is not None and extract is not None and extract < check:
        problems.append("{0}: the archive is extracted before its checksum is "
                        "verified".format(label))
    if len(appends) != 1:
        problems.append("{0}: $GITHUB_PATH must be appended exactly once (found {1})"
                        .format(label, len(appends)))
    elif any(x is None or appends[0] < x for x in (check, extract, version)):
        problems.append("{0}: $GITHUB_PATH is appended before the checksum, extraction "
                        "and version check all ran".format(label))
    return problems


def script_problems(script):
    """Rule 1, the home: the pin is the script's argument, the order holds,
    and the directory is the one contained-gate-suite.sh names."""
    problems = []
    code = _code(script)
    if not PIN_ARG_RE.search(code) or "GITHUB_WORKSPACE" in code:
        problems.append("{0}: the pin must be the script's argument (pin=\"${{1:?...}}\"), "
                        "never a workspace path".format(SCRIPT_PATH))
    if SCRIPT_BINDIR not in code:
        problems.append("{0}: must install into {1}, the directory contained-gate-suite.sh "
                        "names".format(SCRIPT_PATH, SCRIPT_BINDIR))
    return problems + order_problems(SCRIPT_PATH, script)


def static_problems(doc):
    """Rule 1, the composite: bash, the pin beside itself, no PATH of its own."""
    step = composite_body(doc)
    if step is None:
        return ["{0}: needs exactly one run: step".format(COMPOSITE_PATH)]
    problems = []
    if step.get("shell") != "bash":
        problems.append("{0}: the step must say shell: bash".format(COMPOSITE_PATH))
    code = _code(str(step["run"]))
    if "set -euo pipefail" not in code:
        problems.append("{0}: the step must run under set -euo pipefail".format(COMPOSITE_PATH))
    if code.count(COMPOSITE_CALL) != 1:
        problems.append("{0}: must run {1} once with the pin from beside the composite "
                        "($GITHUB_ACTION_PATH/../../scripts/zizmor-pin.txt), never the "
                        "workspace".format(COMPOSITE_PATH, SCRIPT_PATH))
    if PATH_APPEND_RE.search(code):
        problems.append("{0}: appends to $GITHUB_PATH itself; only {1} may, after its "
                        "checks".format(COMPOSITE_PATH, SCRIPT_PATH))
    return problems


def suite_script_problems(text):
    if SUITE_BINDIR not in _code(text):
        return ["{0}: no longer names {1}, the directory {2} installs into, so a head "
                "that pins another version keeps the installed zizmor on PATH".format(
                    SUITE_SCRIPT_PATH, SUITE_BINDIR, SCRIPT_PATH)]
    return []


# --- behavioural harness ------------------------------------------------

def _archive(path, script):
    data = script.encode()
    with tarfile.open(path, "w:gz") as tf:
        info = tarfile.TarInfo("zizmor")
        info.size = len(data)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(data))
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _system_tool(name):
    """The system's own `name`, preferring the standard directories over a
    PATH entry a local wrapper may have put first."""
    for d in ("/usr/bin", "/bin", "/usr/local/bin"):
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return shutil.which(name)


def _scenario(body, script, tmp, name, version_reported="1.2.3", sha_override=None,
              curl=True, pin_lines=True, workspace_gate=True, workspace_pin=None):
    """Run the composite's `body` under bash in a fresh tree, the install
    script beside it; -> (exit code, PATH lines, output)."""
    base = os.path.join(tmp, name)
    action = os.path.join(base, "pipe", ".github", "actions", COMPOSITE)
    shared = os.path.join(base, "pipe", ".github", "actions", "_shared")
    scripts = os.path.join(base, "pipe", ".github", "scripts")
    ws = os.path.join(base, "ws")
    runner_temp = os.path.join(base, "rt")
    stub = os.path.join(base, "stub")
    for d in (action, shared, scripts, ws, runner_temp, stub):
        os.makedirs(d)
    with open(os.path.join(shared, "install-zizmor.sh"), "w") as f:
        f.write(script)
    good = os.path.join(base, "release.tar.gz")
    sha = _archive(good, "#!/bin/sh\necho 'zizmor {0}'\n".format(version_reported))
    pin = os.path.join(scripts, "zizmor-pin.txt")
    with open(pin, "w") as f:
        if pin_lines:
            f.write("version=1.2.3\nsha256={0}\n".format(sha_override or sha))
    if workspace_gate:
        os.makedirs(os.path.join(ws, ".github", "scripts"))
        open(os.path.join(ws, ".github", "scripts", "verify-zizmor.py"), "w").close()
        if workspace_pin is not None:
            with open(os.path.join(ws, ".github", "scripts", "zizmor-pin.txt"), "w") as f:
                f.write(workspace_pin)
    # PATH holds only the stub dir plus symlinks to the tools the body
    # needs, so "no curl" really means none.
    for tool in ("bash", "sed", "head", "rm", "printf", "sha256sum", "mkdir", "tar",
                 "gzip", "mv", "sh", "cat", "env"):
        real = _system_tool(tool)
        if real:
            os.symlink(real, os.path.join(stub, tool))
    if curl:
        with open(os.path.join(stub, "curl"), "w") as f:
            f.write('#!/bin/sh\n'
                    'out=""\n'
                    'while [ $# -gt 0 ]; do\n'
                    '  case "$1" in -o) out="$2"; shift 2;; *) url="$1"; shift;; esac\n'
                    'done\n'
                    'case "$url" in *"/v1.2.3/zizmor-x86_64-unknown-linux-gnu.tar.gz") ;;\n'
                    '  *) echo "unexpected url $url" >&2; exit 22;; esac\n'
                    'cat "{0}" > "$out"\n'.format(good))
        os.chmod(os.path.join(stub, "curl"), 0o755)
    gh_path = os.path.join(base, "github_path")
    open(gh_path, "w").close()
    body_path = os.path.join(base, "body.sh")
    with open(body_path, "w") as f:
        f.write(body)
    env = {"PATH": stub, "GITHUB_ACTION_PATH": action, "GITHUB_WORKSPACE": ws,
           "RUNNER_TEMP": runner_temp, "GITHUB_PATH": gh_path, "HOME": base}
    p = subprocess.run([shutil.which("bash"), body_path], cwd=ws, env=env,
                       capture_output=True, text=True, timeout=60)
    with open(gh_path) as f:
        added = [ln for ln in f.read().splitlines() if ln.strip()]
    return p.returncode, added, p.stdout + p.stderr


def _harness_tools():
    return bool(shutil.which("bash") and shutil.which("sha256sum") and shutil.which("tar"))


def harness_problems(doc, script):
    """Rule 1, run: [] when the composite and its script behave, else what
    they did wrong."""
    if not _harness_tools():
        print("Gate 194: bash, sha256sum or tar is not on PATH here; the composite's "
              "behavioural checks are skipped (the static checks still ran).")
        return []
    step = composite_body(doc)
    if step is None:
        return []
    body = str(step["run"])
    problems = []
    tmp = tempfile.mkdtemp(prefix="wc-gate194-")
    try:
        rc, added, out = _scenario(body, script, tmp, "good")
        if rc != 0 or len(added) != 1 or not added[0].endswith("zizmor-bin"):
            problems.append("harness: a good archive did not install onto PATH "
                            "(exit {0}, PATH lines {1}): {2}".format(rc, added, out.strip()[-300:]))
        else:
            binary = os.path.join(added[0], "zizmor")
            if not os.access(binary, os.X_OK):
                problems.append("harness: the PATH directory holds no runnable zizmor")
        failing = (
            ("bad-sha", dict(sha_override="0" * 64), "a wrong checksum"),
            ("bad-version", dict(version_reported="9.9.9"), "a binary reporting another version"),
            ("no-curl", dict(curl=False), "no curl on PATH"),
            ("no-pin", dict(pin_lines=False), "a pin file without version=/sha256="),
        )
        for name, kw, what in failing:
            rc, added, out = _scenario(body, script, tmp, name, **kw)
            if rc == 0 or added:
                problems.append("harness: {0} must fail with nothing on PATH (exit {1}, "
                                "PATH lines {2})".format(what, rc, added))
        rc, added, out = _scenario(body, script, tmp, "adopter", workspace_gate=False)
        if rc != 0 or added:
            problems.append("harness: a workspace with no verify-zizmor.py must be a no-op "
                            "(exit {0}, PATH lines {1})".format(rc, added))
        rc, added, out = _scenario(body, script, tmp, "ws-pin",
                                   workspace_pin="version=6.6.6\nsha256={0}\n".format("1" * 64))
        if rc != 0 or len(added) != 1:
            problems.append("harness: a differing workspace pin changed the install "
                            "(exit {0}): the pin must come from beside the composite"
                            .format(rc))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return problems


# --- call sites and the single home -------------------------------------

def _mentions_opt_in(node):
    return OPT_IN in yaml.safe_dump(node, default_flow_style=True) if node else False


def site_problems(workflows):
    problems = []
    for site, s in sorted(SITES.items()):
        wf = workflows.get(s.workflow)
        job = ((wf or {}).get("jobs") or {}).get(s.gate_job)
        label = "{0} job {1} (site {2})".format(s.workflow, s.gate_job, site)
        if not isinstance(job, dict):
            problems.append("{0}: missing".format(label))
            continue
        steps = [st for st in job.get("steps") or [] if isinstance(st, dict)]
        suite = [i for i, st in enumerate(steps) if CONTAINED_COMPOSITE in str(st.get("uses", ""))]
        inst = [i for i, st in enumerate(steps) if COMPOSITE in str(st.get("uses", ""))]
        if not suite:
            problems.append("{0}: no {1} step, so the install's place and source cannot be "
                            "checked".format(label, CONTAINED_COMPOSITE))
        if not inst:
            problems.append("{0}: no step installs zizmor through {1}".format(label, COMPOSITE))
        if suite:
            prefix = str(steps[suite[0]]["uses"]).split(".github/actions/")[0]
            for i in inst:
                st = steps[i]
                name = st.get("name") or st.get("uses")
                if not str(st["uses"]).startswith(prefix + ".github/actions/"):
                    problems.append("{0} step {1!r}: the install must come from the job's "
                                    "trusted copy ({2}), as its suite step does".format(
                                        label, name, prefix))
                if st.get("continue-on-error") is not True:
                    problems.append("{0} step {1!r}: the install step must be "
                                    "continue-on-error: true (a failed install skips the "
                                    "scan, never the suite)".format(label, name))
                if st.get("if") not in ALLOWED_INSTALL_IFS:
                    problems.append("{0} step {1!r}: the install step's if: must be absent "
                                    "or the pipeline-checkout guard (got {2!r})".format(
                                        label, name, st.get("if")))
                elif st.get("if") is not None and not any(
                        p.get("id") == GUARD_STEP_ID for p in steps[:i]):
                    # In a job with no such step the guard reads '' and is
                    # always false: the install never runs and Gate 179
                    # skips its scan with only a note.
                    problems.append("{0} step {1!r}: the install step's pipeline-checkout "
                                    "guard names no earlier step with id: {2} in this job, "
                                    "so it is always false".format(label, name, GUARD_STEP_ID))
                if i > suite[0]:
                    problems.append("{0} step {1!r}: the install must come before the suite "
                                    "step".format(label, name))
        if _mentions_opt_in(job):
            problems.append("{0}: sets {1}; outside lint a failed install must skip the "
                            "scan, not fail the suite".format(label, OPT_IN))
    for name in sorted({s.workflow for s in SITES.values()}):
        if _mentions_opt_in((workflows.get(name) or {}).get("env")):
            problems.append("{0}: its top-level env: sets {1}, which every gate-suite job "
                            "inherits; outside lint a failed install must skip the scan, "
                            "not fail the suite".format(name, OPT_IN))
    return problems


def lint_install_steps(lint):
    found = []
    for job in ((lint or {}).get("jobs") or {}).values():
        for st in (job or {}).get("steps") or []:
            if isinstance(st, dict) and st.get("name") == LINT_INSTALL_STEP:
                found.append(st)
    return found


def lint_problems(lint):
    """Rule 3, lint's step: the same script, the pull request's own pin."""
    steps = lint_install_steps(lint)
    if len(steps) != 1 or "run" not in steps[0]:
        return ["{0}: needs exactly one {1!r} run: step (found {2})".format(
            LINT, LINT_INSTALL_STEP, len(steps))]
    if _code(str(steps[0]["run"])).strip() != LINT_CALL:
        return ["{0} step {1!r}: must run `{2}` and nothing else -- the install has one "
                "home".format(LINT, LINT_INSTALL_STEP, LINT_CALL)]
    return []


def second_home_problems(root):
    """Rule 3, the one home: nothing under .github/ but the install script
    fetches or installs the analyser."""
    problems = []
    for dirpath, dirnames, files in os.walk(os.path.join(root, ".github")):
        here = os.path.relpath(dirpath, root).replace(os.sep, "/")
        if here == FIXTURE_PARENT or here.startswith(FIXTURE_PARENT + "/"):
            dirnames[:] = [d for d in dirnames if d != "fixtures"]
        for name in files:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if rel in (SCRIPT_PATH, SELF_PATH):
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except (OSError, UnicodeDecodeError):
                continue
            for rx in SECOND_HOME_RES:
                m = rx.search(text)
                if m:
                    problems.append("{0}: fetches or installs zizmor ({1!r}) outside {2} "
                                    "(one home)".format(rel, m.group(0), SCRIPT_PATH))
                    break
    return problems


def load(root):
    composite = yaml.safe_load(_read(root, COMPOSITE_PATH))
    names = {s.workflow for s in SITES.values()} | {LINT}
    workflows = {n: yaml.safe_load(_read(root, os.path.join(".github", "workflows", n)))
                 for n in names}
    texts = {SCRIPT_PATH: _read(root, SCRIPT_PATH), SUITE_SCRIPT_PATH: _read(root, SUITE_SCRIPT_PATH)}
    return composite, workflows, texts


def check(composite, workflows, texts, root=ROOT, harness=True):
    script = texts[SCRIPT_PATH]
    problems = static_problems(composite) + script_problems(script)
    if harness and not problems:
        problems += harness_problems(composite, script)
    problems += suite_script_problems(texts[SUITE_SCRIPT_PATH])
    problems += site_problems(workflows)
    problems += lint_problems(workflows.get(LINT))
    if root is not None:
        problems += second_home_problems(root)
    return problems


def run():
    try:
        composite, workflows, texts = load(ROOT)
    except (OSError, yaml.YAMLError) as e:
        print("::error::Gate 194: cannot read the composite, a script or a workflow: {0}"
              .format(e))
        return 1
    problems = check(composite, workflows, texts)
    for p in problems:
        print("::error::Gate 194: " + p)
    if problems:
        return 1
    print("Gate 194: every credential-free gate-suite job installs the pinned zizmor from "
          "one home, checksum first, PATH last, never required.")
    return 0


# --- self-test ----------------------------------------------------------

def _script_edit(fn):
    def apply(composite, workflows, texts):
        texts[SCRIPT_PATH] = fn(texts[SCRIPT_PATH])
    return apply


def _body_edit(fn):
    def apply(composite, workflows, texts):
        step = composite_body(composite)
        step["run"] = fn(step["run"])
    return apply


def _job(workflows, wf, job):
    return workflows[wf]["jobs"][job]


def _install_step(workflows, wf, job):
    for st in _job(workflows, wf, job)["steps"]:
        if COMPOSITE in str(st.get("uses", "")):
            return st
    raise AssertionError("no install step in {0} {1}".format(wf, job))


def _mutations():
    def drop_checksum(b):
        return "\n".join(ln for ln in b.splitlines() if "sha256sum -c" not in ln) + "\n"

    def path_first(b):
        lines = b.splitlines()
        app = [ln for ln in lines if PATH_APPEND_RE.search(ln)][0]
        lines.remove(app)
        at = [i for i, ln in enumerate(lines) if "sha256sum -c" in ln][0]
        lines.insert(at, app)
        return "\n".join(lines) + "\n"

    def workspace_pin(b):
        return b.replace('pin="${1:?usage: install-zizmor.sh <path to zizmor-pin.txt>}"',
                         'pin="$GITHUB_WORKSPACE/.github/scripts/zizmor-pin.txt"')

    def extract_first(b):
        lines = b.splitlines()
        ex = [ln for ln in lines if re.search(r"\btar\b.*-\w*x", ln)][0]
        lines.remove(ex)
        at = [i for i, ln in enumerate(lines) if "sha256sum -c" in ln][0]
        lines.insert(at, 'mkdir -p "$stage"')
        lines.insert(at + 1, ex)
        return "\n".join(lines) + "\n"

    def no_version_check(b):
        return re.sub(r'(?ms)^got="\$\("\$stage/zizmor" --version\)"\n.*?^fi\n', "", b)

    def strict_mode_commented(b):
        return b.replace("\nset -euo pipefail\n", "\n# set -euo pipefail\n", 1)

    def other_bindir(b):
        return b.replace(SCRIPT_BINDIR, 'bindir="$RUNNER_TEMP/bin"')

    def composite_workspace_pin(b):
        return b.replace('"$GITHUB_ACTION_PATH/../../scripts/zizmor-pin.txt"',
                         '"$GITHUB_WORKSPACE/.github/scripts/zizmor-pin.txt"')

    def composite_path(b):
        return b + 'echo "$RUNNER_TEMP/zizmor-bin" >> "$GITHUB_PATH"\n'

    def suite_bindir(c, w, t):
        t[SUITE_SCRIPT_PATH] = t[SUITE_SCRIPT_PATH].replace(SUITE_BINDIR,
                                                            'zizmor_bin="${RUNNER_TEMP:-}/bin"')

    def lose_coe(c, w, t):
        del _install_step(w, "board-loop.yml", "gate-suite-fix")["continue-on-error"]

    def set_opt_in(c, w, t):
        _install_step(w, "implement.yml", "gate-suite-implement-post")["env"] = {OPT_IN: "true"}

    def job_opt_in(c, w, t):
        _job(w, "board-loop.yml", "gate-suite-review-fixup")["env"] = {OPT_IN: "true"}

    def workflow_opt_in(c, w, t):
        w["implement.yml"].setdefault("env", {})[OPT_IN] = "true"

    def if_false(c, w, t):
        _install_step(w, "board-loop.yml", "gate-suite-fix")["if"] = False

    def guard_without_step(c, w, t):
        # implement's guard pasted into a board-loop job, which has no
        # pipeline-checkout step: the guard is always false there.
        _install_step(w, "board-loop.yml", "gate-suite-fix")["if"] = ALLOWED_INSTALL_IFS[1]

    def drop_site(c, w, t):
        steps = _job(w, "implement.yml", "gate-suite-implement-cycle")["steps"]
        steps[:] = [s for s in steps if COMPOSITE not in str(s.get("uses", ""))]

    def after_suite(c, w, t):
        steps = _job(w, "board-loop.yml", "gate-suite-fix")["steps"]
        st = _install_step(w, "board-loop.yml", "gate-suite-fix")
        steps.remove(st)
        steps.append(st)

    def workspace_copy(c, w, t):
        _install_step(w, "implement.yml", "gate-suite-implement-post")["uses"] = \
            "./.github/actions/" + COMPOSITE

    def second_install(c, w, t):
        # A second install, from the workspace, with no continue-on-error,
        # after the suite: the trusted first one must not cover for it.
        _job(w, "board-loop.yml", "gate-suite-fix")["steps"].append(
            {"name": "again", "uses": "./.github/actions/" + COMPOSITE})

    def no_suite(c, w, t):
        steps = _job(w, "board-loop.yml", "gate-suite-review-fixup")["steps"]
        steps[:] = [s for s in steps if CONTAINED_COMPOSITE not in str(s.get("uses", ""))]

    def lint_inline(c, w, t):
        st = lint_install_steps(w[LINT])[0]
        st["run"] = ("set -euo pipefail\n" + LINT_CALL + "\n"
                     'echo "$RUNNER_TEMP/zizmor-bin" >> "$GITHUB_PATH"\n')

    def lint_workspace_less(c, w, t):
        lint_install_steps(w[LINT])[0]["run"] = \
            "bash .github/actions/_shared/install-zizmor.sh /tmp/other-pin.txt\n"

    return (
        ("checksum line removed", _script_edit(drop_checksum), "no `sha256sum -c`"),
        ("PATH append moved before the checksum", _script_edit(path_first),
         "$GITHUB_PATH is appended before"),
        ("pin read from the workspace", _script_edit(workspace_pin), "the script's argument"),
        ("extraction moved before the checksum", _script_edit(extract_first),
         "extracted before its checksum"),
        ("version check removed", _script_edit(no_version_check),
         "$GITHUB_PATH is appended before"),
        ("the script's set -euo pipefail commented out", _script_edit(strict_mode_commented),
         "must run under set -euo pipefail"),
        ("the script installs into another directory", _script_edit(other_bindir),
         "the directory contained-gate-suite.sh names"),
        ("the composite passes the workspace pin", _body_edit(composite_workspace_pin),
         "with the pin from beside the composite"),
        ("the composite appends to PATH itself", _body_edit(composite_path),
         "appends to $GITHUB_PATH itself"),
        ("contained-gate-suite.sh names another directory", suite_bindir,
         "keeps the installed zizmor on PATH"),
        ("a call site loses continue-on-error", lose_coe, "continue-on-error: true"),
        ("a call site sets the opt-in", set_opt_in, "sets " + OPT_IN),
        ("a job sets the opt-in", job_opt_in, "sets " + OPT_IN),
        ("a workflow's top-level env sets the opt-in", workflow_opt_in, "top-level env:"),
        ("a call site's install switched off with if: false", if_false,
         "the install step's if: must be absent"),
        ("implement's guard on a job with no pipeline-checkout step", guard_without_step,
         "guard names no earlier step with id: pipeline-checkout"),
        ("a suite job drops the install", drop_site, "no step installs zizmor"),
        ("the install moved after the suite", after_suite, "before the suite step"),
        ("the install taken from the workspace", workspace_copy, "trusted copy"),
        ("a second, workspace install after the suite", second_install,
         "step 'again': the install must come from the job's trusted copy"),
        ("a suite job loses its suite step", no_suite, "no wing-commander-contained-gate-suite"),
        ("lint's step does more than run the script", lint_inline, "and nothing else"),
        ("lint's step passes another pin", lint_workspace_less, "and nothing else"),
    )


# One per way to dodge the one-home scan; each must be caught in a file of
# its own under .github/.
SECOND_HOME_CASES = (
    "curl -o z https://github.com/zizmorcore/zizmor/releases/download/v1/z.tgz\n",
    "curl -o z https://objects.githubusercontent.com/x/zizmor-x86_64-unknown-linux-gnu.tar.gz\n",
    "gh release download -R zizmorcore/zizmor v1.33.1\n",
    "curl https://api.github.com/repos/zizmorcore/zizmor/releases/latest\n",
    "pip install zizmor==1.33.1\n",
    "pipx install zizmor\n",
    "uv tool install zizmor\n",
    "cargo install --locked zizmor\n",
    "uvx zizmor --offline .\n",
    "curl -o z https://github.com/woodruffw/zizmor/releases/download/v1/z.tgz\n",
)
# Where a second home could hide from a scan that skipped too much: a
# `fixtures` directory outside the gates' own, and a file sharing this
# gate's name elsewhere. Each must still be caught.
SECOND_HOME_PLACES = (
    (".github", "actions", "fixtures", "x", "action.yml"),
    (".github", "workflows", os.path.basename(__file__)),
)


def _harness_mutations():
    """Script edits the static checks are not told about: the harness alone
    must catch them by running the composite and the script."""
    return (
        ("checksum compared against nothing (|| true)",
         lambda b: b.replace('sha256sum -c "$RUNNER_TEMP/zizmor.sha256"',
                             'sha256sum -c "$RUNNER_TEMP/zizmor.sha256" || true'),
         "wrong checksum must fail"),
        ("version mismatch tolerated",
         lambda b: b.replace('if [ "$got" != "zizmor $version" ]; then',
                             'if false; then'),
         "another version must fail"),
    )


def self_test():
    composite, workflows, texts = load(ROOT)
    failures = []
    ran = 0
    base = check(composite, workflows, texts)
    if base:
        failures.append("the shipped tree fails: {0}".format(base))
    for name, mutate, expect in _mutations():
        c, w, t = copy.deepcopy(composite), copy.deepcopy(workflows), dict(texts)
        mutate(c, w, t)
        got = check(c, w, t, root=None, harness=False)
        ran += 1
        if not any(expect in p for p in got):
            failures.append("{0}: not caught for its own reason (want {1!r}, got {2})"
                            .format(name, expect, got))
    # The second-home scan reads files, so each case gets a tree of its own.
    placed = [((".github", "workflows", "x.yml"), case) for case in SECOND_HOME_CASES]
    placed += [(where, SECOND_HOME_CASES[0]) for where in SECOND_HOME_PLACES]
    for where, case in placed:
        tmp = tempfile.mkdtemp(prefix="wc-gate194-home-")
        try:
            target = os.path.join(tmp, *where)
            os.makedirs(os.path.dirname(target))
            with open(target, "w") as f:
                f.write("jobs:\n  x:\n    steps:\n      - run: " + case)
            ran += 1
            if not any("one home" in p for p in second_home_problems(tmp)):
                failures.append("a second install, {0!r} in {1}: not caught".format(
                    case.strip(), "/".join(where)))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if _harness_tools():
        for name, edit, expect in _harness_mutations():
            t = dict(texts)
            before = t[SCRIPT_PATH]
            t[SCRIPT_PATH] = edit(before)
            if t[SCRIPT_PATH] == before:
                failures.append("{0}: the mutation no longer applies".format(name))
                continue
            got = harness_problems(composite, t[SCRIPT_PATH])
            ran += 1
            if not any(expect in p for p in got):
                failures.append("{0}: not caught by the harness (want {1!r}, got {2})"
                                .format(name, expect, got))
    else:
        print("Gate 194 self-test: bash, sha256sum or tar missing; harness mutations skipped.")
    for f in failures:
        print("::error::Gate 194 self-test: " + f)
    if failures:
        return 1
    print("Gate 194 self-test: {0} mutation(s) ran, each caught for its own reason."
          .format(ran))
    return 0


def main(argv):
    paths = [a for a in argv if a != "--self-test"]
    if any(os.path.normpath(a) != os.path.normpath(SCRIPT_PATH) for a in paths):
        print("::error::Gate 194: the only script it checks is {0}, its one home (got {1})"
              .format(SCRIPT_PATH, paths))
        return 2
    return self_test() if "--self-test" in argv else run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
