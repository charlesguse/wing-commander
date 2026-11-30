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
1. The composite .github/actions/wing-commander-install-zizmor/action.yml
   reads the pin from beside itself ($GITHUB_ACTION_PATH/../../scripts/
   zizmor-pin.txt), never the workspace; verifies the archive with
   `sha256sum -c` before `tar -x`; and appends to $GITHUB_PATH exactly
   once, after the checksum, the extraction and the version check. Its run
   body is also executed under bash against a stub `curl` and fixture
   archives: a good archive lands on PATH; a wrong checksum, a binary that
   reports another version, a missing `curl`, a missing pin line each exit
   non-zero with nothing on PATH; a workspace with no verify-zizmor.py is a
   no-op; and a workspace pin that differs from the composite's is ignored.
2. Every credential-free gate-suite job (wc_gate_suite_sites.SITES) has a
   step using the composite, taken from the job's trusted copy (the same
   `./<dir>/` prefix as its contained-gate-suite step), marked
   `continue-on-error: true`, placed before the contained-gate-suite step;
   and the job sets WING_COMMANDER_REQUIRE_ZIZMOR nowhere (a failed
   install there must skip the scan, not stall the loop).
3. The install has one home and one named other copy. lint-workflows.yml
   cannot use the composite (Gate 178: no `uses: ./` from a pull request's
   own tree), so its Gate 179 install step keeps its own `run:`; that step
   must also verify the checksum before extracting and append to
   $GITHUB_PATH last. No other step or file under .github/ downloads the
   zizmor release.

--self-test applies one mutation per failure branch and asserts each is
caught for its own reason.

Usage: python3 .github/scripts/verify-install-zizmor.py [--self-test]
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
LINT = "lint-workflows.yml"
LINT_INSTALL_STEP = "Install the pinned zizmor for Gate 179 (checksum-verified)"
OPT_IN = "WING_COMMANDER_REQUIRE_ZIZMOR"
RELEASE_MARK = "zizmorcore/zizmor/releases/download"
PIN_LINE_RE = re.compile(r'^\s*pin="\$GITHUB_ACTION_PATH/\.\./\.\./scripts/zizmor-pin\.txt"\s*$',
                         re.MULTILINE)
PATH_APPEND_RE = re.compile(r'>>\s*"?\$GITHUB_PATH"?')
SELF = os.path.basename(__file__)


def _read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8") as f:
        return f.read()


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


def order_problems(label, body, need_version=True):
    """Checksum before extraction, $GITHUB_PATH appended once, last."""
    problems = []
    lines = [ln for ln in body.splitlines() if not ln.strip().startswith("#")]
    if "set -euo pipefail" not in body:
        problems.append("{0}: the step must run under set -euo pipefail".format(label))
    check = _first(lines, lambda ln: "sha256sum -c" in ln)
    extract = _first(lines, lambda ln: re.search(r"\btar\b.*-\w*x", ln))
    version = _first(lines, lambda ln: "--version" in ln) if need_version else -1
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


def static_problems(doc):
    step = composite_body(doc)
    if step is None:
        return ["{0}: needs exactly one run: step".format(COMPOSITE_PATH)]
    problems = []
    if step.get("shell") != "bash":
        problems.append("{0}: the step must say shell: bash".format(COMPOSITE_PATH))
    body = str(step["run"])
    lines = [ln for ln in body.splitlines() if not ln.strip().startswith("#")]
    if not PIN_LINE_RE.search("\n".join(lines)):
        problems.append("{0}: the pin must be read from beside the composite "
                        "($GITHUB_ACTION_PATH/../../scripts/zizmor-pin.txt), never the "
                        "workspace".format(COMPOSITE_PATH))
    return problems + order_problems(COMPOSITE_PATH, body)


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


def _scenario(body, tmp, name, version_reported="1.2.3", sha_override=None,
              curl=True, pin_lines=True, workspace_gate=True, workspace_pin=None):
    """Run `body` under bash in a fresh tree; -> (exit code, PATH lines, output)."""
    base = os.path.join(tmp, name)
    action = os.path.join(base, "pipe", ".github", "actions", COMPOSITE)
    scripts = os.path.join(base, "pipe", ".github", "scripts")
    ws = os.path.join(base, "ws")
    runner_temp = os.path.join(base, "rt")
    stub = os.path.join(base, "stub")
    for d in (action, scripts, ws, runner_temp, stub):
        os.makedirs(d)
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
    script = os.path.join(base, "body.sh")
    with open(script, "w") as f:
        f.write(body)
    env = {"PATH": stub, "GITHUB_ACTION_PATH": action, "GITHUB_WORKSPACE": ws,
           "RUNNER_TEMP": runner_temp, "GITHUB_PATH": gh_path, "HOME": base}
    p = subprocess.run([shutil.which("bash"), script], cwd=ws, env=env,
                       capture_output=True, text=True, timeout=60)
    with open(gh_path) as f:
        added = [ln for ln in f.read().splitlines() if ln.strip()]
    return p.returncode, added, p.stdout + p.stderr


def harness_problems(doc):
    """Rule 1, run: [] when the body behaves, else what it did wrong."""
    if not (shutil.which("bash") and shutil.which("sha256sum") and shutil.which("tar")):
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
        rc, added, out = _scenario(body, tmp, "good")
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
            rc, added, out = _scenario(body, tmp, name, **kw)
            if rc == 0 or added:
                problems.append("harness: {0} must fail with nothing on PATH (exit {1}, "
                                "PATH lines {2})".format(what, rc, added))
        rc, added, out = _scenario(body, tmp, "adopter", workspace_gate=False)
        if rc != 0 or added:
            problems.append("harness: a workspace with no verify-zizmor.py must be a no-op "
                            "(exit {0}, PATH lines {1})".format(rc, added))
        rc, added, out = _scenario(body, tmp, "ws-pin", sha_override=None,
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
        if not inst:
            problems.append("{0}: no step installs zizmor through {1}".format(label, COMPOSITE))
        elif suite:
            st = steps[inst[0]]
            prefix = str(steps[suite[0]]["uses"]).split(".github/actions/")[0]
            if not str(st["uses"]).startswith(prefix + ".github/actions/"):
                problems.append("{0}: the install must come from the job's trusted copy "
                                "({1}), as its suite step does".format(label, prefix))
            if st.get("continue-on-error") is not True:
                problems.append("{0}: the install step must be continue-on-error: true (a "
                                "failed install skips the scan, never the suite)".format(label))
            if inst[0] > suite[0]:
                problems.append("{0}: the install must come before the suite step".format(label))
        if _mentions_opt_in(job):
            problems.append("{0}: sets {1}; outside lint a failed install must skip the "
                            "scan, not fail the suite".format(label, OPT_IN))
    return problems


def lint_install_steps(lint):
    found = []
    for job in ((lint or {}).get("jobs") or {}).values():
        for st in (job or {}).get("steps") or []:
            if isinstance(st, dict) and st.get("name") == LINT_INSTALL_STEP:
                found.append(st)
    return found


def lint_problems(lint):
    """Rule 3, lint's copy: one step, checksum first, PATH last."""
    steps = lint_install_steps(lint)
    if len(steps) != 1 or "run" not in steps[0]:
        return ["{0}: needs exactly one {1!r} run: step (found {2})".format(
            LINT, LINT_INSTALL_STEP, len(steps))]
    return order_problems("{0} step {1!r}".format(LINT, LINT_INSTALL_STEP),
                          str(steps[0]["run"]), need_version=False)


def second_home_problems(root, workflows=None):
    """Rule 3, the one home: the release is downloaded only by the composite
    and by lint's one named install step."""
    problems = []
    if workflows is not None:
        for job_id, job in ((workflows.get(LINT) or {}).get("jobs") or {}).items():
            for st in (job or {}).get("steps") or []:
                if isinstance(st, dict) and st.get("name") != LINT_INSTALL_STEP and \
                        RELEASE_MARK in yaml.safe_dump(st):
                    problems.append("{0} job {1} step {2!r}: downloads the zizmor release "
                                    "outside {3} (one home)".format(
                                        LINT, job_id, st.get("name"), COMPOSITE_PATH))
    for dirpath, dirnames, files in os.walk(os.path.join(root, ".github")):
        dirnames[:] = [d for d in dirnames if d != "fixtures"]
        for name in files:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if rel in (COMPOSITE_PATH, ".github/workflows/" + LINT) or name == SELF:
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except (OSError, UnicodeDecodeError):
                continue
            if RELEASE_MARK in text:
                problems.append("{0}: downloads the zizmor release outside {1} (one home)"
                                .format(rel, COMPOSITE_PATH))
    return problems


def load(root):
    composite = yaml.safe_load(_read(root, COMPOSITE_PATH))
    names = {s.workflow for s in SITES.values()} | {LINT}
    workflows = {n: yaml.safe_load(_read(root, os.path.join(".github", "workflows", n)))
                 for n in names}
    return composite, workflows


def check(composite, workflows, root=ROOT, harness=True):
    problems = static_problems(composite)
    if harness and not problems:
        problems += harness_problems(composite)
    problems += site_problems(workflows)
    problems += lint_problems(workflows.get(LINT))
    problems += second_home_problems(root, workflows)
    return problems


def run():
    try:
        composite, workflows = load(ROOT)
    except (OSError, yaml.YAMLError) as e:
        print("::error::Gate 194: cannot read the composite or a workflow: {0}".format(e))
        return 1
    problems = check(composite, workflows)
    for p in problems:
        print("::error::Gate 194: " + p)
    if problems:
        return 1
    print("Gate 194: every credential-free gate-suite job installs the pinned zizmor from "
          "one home, checksum first, PATH last, never required.")
    return 0


# --- self-test ----------------------------------------------------------

def _body_edit(fn):
    def apply(composite, workflows):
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
        return b.replace('pin="$GITHUB_ACTION_PATH/../../scripts/zizmor-pin.txt"',
                         'pin="$GITHUB_WORKSPACE/.github/scripts/zizmor-pin.txt"')

    def extract_first(b):
        lines = b.splitlines()
        ex = [ln for ln in lines if re.search(r"\btar\b.*-\w*x", ln)][0]
        lines.remove(ex)
        at = [i for i, ln in enumerate(lines) if "sha256sum -c" in ln][0]
        lines.insert(at, '        mkdir -p "$stage"')
        lines.insert(at + 1, ex)
        return "\n".join(lines) + "\n"

    def no_version_check(b):
        return re.sub(r'(?ms)^\s*got="\$\("\$stage/zizmor" --version\)"\n.*?^\s*fi\n', "", b)

    def lose_coe(c, w):
        del _install_step(w, "board-loop.yml", "gate-suite-fix")["continue-on-error"]

    def set_opt_in(c, w):
        _install_step(w, "implement.yml", "gate-suite-implement-post")["env"] = {OPT_IN: "true"}

    def job_opt_in(c, w):
        _job(w, "board-loop.yml", "gate-suite-review-fixup")["env"] = {OPT_IN: "true"}

    def drop_site(c, w):
        steps = _job(w, "implement.yml", "gate-suite-implement-cycle")["steps"]
        steps[:] = [s for s in steps if COMPOSITE not in str(s.get("uses", ""))]

    def after_suite(c, w):
        steps = _job(w, "board-loop.yml", "gate-suite-fix")["steps"]
        st = _install_step(w, "board-loop.yml", "gate-suite-fix")
        steps.remove(st)
        steps.append(st)

    def workspace_copy(c, w):
        _install_step(w, "implement.yml", "gate-suite-implement-post")["uses"] = \
            "./.github/actions/" + COMPOSITE

    def lint_unchecked(c, w):
        st = lint_install_steps(w[LINT])[0]
        st["run"] = "\n".join(ln for ln in st["run"].splitlines()
                              if "sha256sum -c" not in ln) + "\n"

    def lint_second_copy(c, w):
        job = next(iter(w[LINT]["jobs"].values()))
        job["steps"].append({"name": "another install",
                             "run": "curl -o z https://github.com/{0}/v1/z.tgz".format(
                                 RELEASE_MARK)})

    return (
        ("checksum line removed", _body_edit(drop_checksum), "no `sha256sum -c`"),
        ("PATH append moved before the checksum", _body_edit(path_first),
         "$GITHUB_PATH is appended before"),
        ("pin read from the workspace", _body_edit(workspace_pin), "beside the composite"),
        ("extraction moved before the checksum", _body_edit(extract_first),
         "extracted before its checksum"),
        ("version check removed", _body_edit(no_version_check),
         "$GITHUB_PATH is appended before"),
        ("a call site loses continue-on-error", lose_coe, "continue-on-error: true"),
        ("a call site sets the opt-in", set_opt_in, "sets " + OPT_IN),
        ("a job sets the opt-in", job_opt_in, "sets " + OPT_IN),
        ("a suite job drops the install", drop_site, "no step installs zizmor"),
        ("the install moved after the suite", after_suite, "before the suite step"),
        ("the install taken from the workspace", workspace_copy, "trusted copy"),
        ("lint's copy loses its checksum", lint_unchecked, "no `sha256sum -c`"),
        ("a second download step in lint", lint_second_copy, "(one home)"),
    )


def _harness_mutations():
    """Body edits the static checks are not told about: the harness alone
    must catch them by running the body."""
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
    composite, workflows = load(ROOT)
    failures = []
    base = check(composite, workflows)
    if base:
        failures.append("the shipped tree fails: {0}".format(base))
    for name, mutate, expect in _mutations():
        c, w = copy.deepcopy(composite), copy.deepcopy(workflows)
        mutate(c, w)
        got = check(c, w, harness=False)
        if not any(expect in p for p in got):
            failures.append("{0}: not caught for its own reason (want {1!r}, got {2})"
                            .format(name, expect, got))
    # The second-home scan reads files, so it gets a tree of its own.
    tmp = tempfile.mkdtemp(prefix="wc-gate194-home-")
    try:
        os.makedirs(os.path.join(tmp, ".github", "workflows"))
        with open(os.path.join(tmp, ".github", "workflows", "x.yml"), "w") as f:
            f.write("# fetches https://github.com/{0}/v1/z.tgz\n".format(RELEASE_MARK))
        if not any("one home" in p for p in second_home_problems(tmp)):
            failures.append("a second copy of the download: not caught")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if shutil.which("bash") and shutil.which("sha256sum") and shutil.which("tar"):
        for name, edit, expect in _harness_mutations():
            c = copy.deepcopy(composite)
            step = composite_body(c)
            before = step["run"]
            step["run"] = edit(before)
            if step["run"] == before:
                failures.append("{0}: the mutation no longer applies".format(name))
                continue
            got = harness_problems(c)
            if not any(expect in p for p in got):
                failures.append("{0}: not caught by the harness (want {1!r}, got {2})"
                                .format(name, expect, got))
    else:
        print("Gate 194 self-test: bash, sha256sum or tar missing; harness mutations skipped.")
    for f in failures:
        print("::error::Gate 194 self-test: " + f)
    if failures:
        return 1
    print("Gate 194 self-test: {0} mutation(s), each caught for its own reason."
          .format(len(_mutations()) + len(_harness_mutations()) + 1))
    return 0


if __name__ == "__main__":
    sys.exit(self_test() if "--self-test" in sys.argv[1:] else run())
