#!/usr/bin/env python3
"""Gate 152 -- the gate suite runs in a credential-free job at every site
spec 095 names (FR-001, FR-004, FR-005, FR-006).

WHY THIS EXISTS
---------------
run-local-gates.py executes every verify-*.py an agent-written branch
carries. Run in a job that holds the loop's App token, any of them could
read the token, rewrite the pristine snapshot, or append to $GITHUB_ENV /
$GITHUB_PATH for every later step (spec 095 paths 1 and 2). Spec 095 moves
each run into its own job holding `permissions: contents: read` and no App
token, returning a verdict artifact the acting job reads fail-closed. This
gate holds that shape so a later edit cannot quietly move the suite back.

WHAT IT CHECKS
--------------
For every site in wc_gate_suite_sites.SITES:
  1. the credential-free job exists and runs the
     wing-commander-contained-gate-suite composite with `site: <site>`;
  2. that job is credential-free: job-level `permissions:` present, every
     scope `read` or `none`; no `environment:` (environment secrets); no
     step that mints the App token (create-github-app-token,
     wing-commander-context); every actions/checkout step has
     `persist-credentials: false` and, if it names a `token:`, names only
     the job's own `github.token` (a secret the job references sits in its
     runner's memory, reachable by the code it runs); and no `secrets.`,
     `secrets[...]`, whole `secrets` or `github` context in a ${{ }}
     expression (any letter case), job-level `secrets:` (a called workflow),
     `WC_BOT_TOKEN`, `github.token` / `github['token']`, `GITHUB_TOKEN` or
     `ACTIONS_ID_TOKEN_REQUEST` reference anywhere else in the job or in
     the workflow's top-level `env:`, except the image-pull pair
     (container-registry-username/-password) in `container.credentials`;
  3. the job that acts on the verdict exists, lists the gate job in its
     `needs:`, and reads it through wing-commander-gate-verdict with the
     same `site:`.
For every job in CREDENTIAL_FREE_JOBS -- a job outside the gate-suite
sites that runs code it did not write, such as auto-update-spec-kit.yml's
`verify`, which runs the prepared candidate's own .specify/scripts, and
dismiss-decided-alerts.yml's `preconditions`, which runs the decided-alert
register's commands -- rule 2 holds as well, `environment:` included: no
binding (it would put that environment's secrets in the job's `secrets`
context), no App-token mint, no id-token, and no secret named but the
image pull. Gate 7 registers such a job in a published stage as unbound by
design. Each such workflow is loaded beside the
covered workflows, so the paragraph below covers its other jobs too.
For every job in the covered workflows (wc_gate_suite_sites
.COVERED_WORKFLOWS) that is NOT credential-free by rule 2, no `run:` step
invokes run-local-gates.py and no step uses the contained composite --
except a (workflow, job, step id) listed in EXEMPT_GATE_SUITE_SITES, and an
exemption whose step no longer runs the suite is itself a failure.
Split-job guards (spec 145 FR-010/FR-011): every gate-suite job, verdict
reader and publish job (SPLIT_FROM, which must list each one; a publish
job is any job in a covered workflow that uses PUBLISH_COMPOSITES, found
from the workflows themselves) holds the
concurrency group of the job it was split from, with cancel-in-progress:
false; one that acts (a reader or a publisher) also runs the parent's
lifecycle check (wing-commander-lifecycle-gate) and, when the parent reads
the kill switch at all, re-checks it (wing-commander-board-stop-check).
A gate-suite job whose parent runs the lifecycle check carries it through
its job-level `if:`, which reads an output of a job it needs that runs the
check itself (fold-turn-implement for gate-suite-implement-cycle).
Fails LOUD when the job graph cannot be determined: a covered workflow that
is missing or does not parse, a `needs:` naming a job that does not exist,
a site whose jobs are missing.

CANDIDATE CODE (owner decision, 2026-12-01; #1350)
--------------------------------------------------
Code from an upstream Spec Kit release this repository has not adopted yet
(a candidate) runs only in a job that holds no App token, App private key,
scratch-repository token or id-token. Every workflow is scanned (the owner's
clarify answer on #1350: the rule covers any workflow that can run an
unadopted release, not only the updater). A job runs candidate code when it
  - installs uv (astral-sh/setup-uv) or a `run:` command is `uvx` (at a
    line start or after `;`, `&&`, `||`, `|`, `(`, `$(` or a backquote) --
    the Spec Kit CLI, unless the job is registered in
    EXEMPT_ADOPTED_RELEASE_JOBS as running only an adopted release; or
  - downloads a candidate artifact (CANDIDATE_ARTIFACTS: by name, by a
    `pattern:` that matches one, or every artifact with neither) and a
    `run:` line executes a `.specify/scripts/` script, or the job has an
    agent step (whatever its tool grants) -- the candidate's scripts, and
    the agent driving a scaffold.
So a job that gains the CLI anywhere is held to the rule until someone
classifies it. Every such job must have job-level `permissions:` with every scope `read`
or `none` (so no id-token: write), no `environment:`, no step that mints
an App token (create-github-app-token, wing-commander-context,
scoped-app-token), no actions/checkout that persists a credential or uses
a token other than the job's own github.token, and no reference to
WC_BOT_TOKEN, WC_SCRATCH_TOKEN, the OIDC request variables, a token-named
step or job output, or any secret except the model credentials
(MODEL_SECRETS), each named whole -- in the job, its steps or the
workflow's top-level env:, read the way rule 2 reads them (`secrets[...]`,
a whole `secrets` context in a ${{ }}, any letter case);
`container.credentials` may name the image-pull pair and nothing else. The job's own read-only github.token is allowed: the
decision names the four above.
No candidate job binds an environment, a CREDENTIAL_FREE_JOBS one
included. A job in EXEMPT_CANDIDATE_JOBS is skipped while it still runs candidate
code, and fails as stale once it no longer needs the entry; an
EXEMPT_ADOPTED_RELEASE_JOBS entry fails as stale once its job no longer
runs the CLI; an entry of either kind fails once its workflow file is gone.
The updater (UPDATER_WORKFLOW) must have at least one
candidate job, or the rule has nothing to hold.

--self-test runs every fixture under fixtures/095-gate-suite/ (one per
failure branch, plus a passing one) and a set of mutations of the shipped
workflows, and asserts each is caught for its own reason.

NOTE ON GATE NUMBERING: this gate was first registered as Gate 144. It is
numbered 152, not 144: 141-146 were taken by spec 110's PR #982 and 147-148
by spec 112's PR #1003, which claimed them first among the open
lifecycle branches.

Usage: python3 .github/scripts/verify-gate-suite-credential-free.py [--self-test]
"""
import copy
import fnmatch
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from wc_gate_suite_sites import (CONTAINED_COMPOSITE, COVERED_WORKFLOWS, Exemption,  # noqa: E402
                                 EXEMPT_GATE_SUITE_SITES, SITES, SUITE_INVOCATION_RE,
                                 Site, suite_steps)
from wc_gha_expr import segments  # noqa: E402
from wc_regex_probe import finishes  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")
FIXTURES = os.path.join(HERE, "fixtures", "095-gate-suite")
VERDICT_COMPOSITE = "wing-commander-gate-verdict"
MINTS_TOKEN = ("create-github-app-token", "wing-commander-context")
READ_SCOPES = ("read", "none")
# Expression contexts and property names are case-insensitive
# (${{ Secrets.X }} reads secrets.X); env-var names are not.
CREDENTIAL_RE = re.compile(
    r"(?i:secrets\s*[.\[]|github\s*(?:\.\s*token\b|\[\s*['\"]token['\"]))|"
    r"WC_BOT_TOKEN|GITHUB_TOKEN|ACTIONS_ID_TOKEN_REQUEST")
# Inside a ${{ }} expression, a whole context names every credential in it
# at once: toJSON(secrets) every secret, toJSON(github) the job token.
# GitHub refuses secrets in an if:, so only ${{ }} needs reading; plain
# text such as "no secrets" stays allowed, and so does a quoted literal.
WHOLE_CONTEXT_RE = re.compile(r"(?i)(?<![\w.-])(?:secrets|github)(?![\w-]|\s*[.\[])")
STRING_LITERAL_RE = re.compile(r"'(?:[^']|'')*'")
# The only secrets container.credentials may name: the image pull.
IMAGE_PULL_SECRET_RE = re.compile(
    r"secrets\s*\.\s*container-registry-(?:username|password)(?![\w-])")

# (workflow, job) -> why the job must stay credential-free. Each is held to
# the whole of rule 2 (see the module docstring).
CREDENTIAL_FREE_JOBS = {
    ("auto-update-spec-kit.yml", "verify"): (
        "runs the prepared candidate's own .specify/scripts; no step reads the "
        "App token, the pipeline checkout or an id-token"),
    ("dismiss-decided-alerts.yml", "preconditions"): (
        "runs each decided-alert register entry's precondition (spec 138); "
        "only the dismiss job beside it holds security-events: write, so a "
        "precondition never runs where the write token is (owner decision, "
        "2026-12-03)"),
}
CREDENTIAL_FREE_WORKFLOWS = tuple(sorted({wf for wf, _ in CREDENTIAL_FREE_JOBS}
                                         - set(COVERED_WORKFLOWS)))


class Undeterminable(Exception):
    pass


def _steps(job):
    steps = (job or {}).get("steps")
    return [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []


def _needs(job):
    needs = (job or {}).get("needs") or []
    return [needs] if isinstance(needs, str) else list(needs)


def _strings(node):
    """Every mapping key and scalar under `node`, as text."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)
    elif node is not None:
        yield str(node)


def _expressions(text):
    """The body of each ${{ }} in `text`, its quoted literals blanked.
    wc_gha_expr.segments does the quote-aware split, so a `}}` inside a
    literal (format('}}', ...)) does not end the expression. An unclosed
    `${{` (GitHub refuses the workflow) is read whole, failing closed."""
    try:
        bodies = [src for kind, src in segments(text) if kind == "expr"]
    except ValueError:
        bodies = [text]
    return [STRING_LITERAL_RE.sub("''", body) for body in bodies]


def names_credential(node):
    """True when `node` names a secret, the job token or an id-token request."""
    for text in _strings(node):
        if CREDENTIAL_RE.search(text) or any(
                WHOLE_CONTEXT_RE.search(e) for e in _expressions(text)):
            return True
    return False


def credential_problems(job_id, job, workflow_env=None):
    """Rule 2: why `job` is not credential-free ([] when it is).
    `workflow_env` is the workflow's top-level env:, which every job gets."""
    problems = []
    if names_credential(workflow_env):
        problems.append("{0}: the workflow's top-level env: names a credential, and every "
                        "job gets it".format(job_id))
    perms = job.get("permissions")
    if perms is None:
        problems.append("{0}: no job-level permissions: (it inherits the caller's or "
                        "the workflow's, which this gate cannot bound)".format(job_id))
    elif isinstance(perms, dict):
        for scope, level in perms.items():
            if str(level) not in READ_SCOPES:
                problems.append("{0}: permissions {1}: {2} is above read".format(
                    job_id, scope, level))
    else:
        problems.append("{0}: permissions: {1!r} is not a per-scope read/none map".format(
            job_id, perms))
    if "secrets" in job:
        problems.append("{0}: passes secrets: to a called workflow".format(job_id))
    if "environment" in job:
        problems.append("{0}: binds an environment: (its secrets would be reachable)".format(
            job_id))
    scan = {k: v for k, v in job.items() if k != "steps"}
    if isinstance(scan.get("container"), dict):
        # The image-pull credential is used by the runner before any step
        # starts; everything else under container: (its env above all)
        # reaches the steps. credentials: may name the image-pull pair and
        # nothing else.
        scan["container"] = {k: v for k, v in scan["container"].items() if k != "credentials"}
        pull = [IMAGE_PULL_SECRET_RE.sub("", t)
                for t in _strings(job["container"].get("credentials"))]
        if names_credential(pull):
            problems.append("{0}: container.credentials names a credential other than the "
                            "image-pull pair (container-registry-username/-password)".format(
                                job_id))
    if names_credential(scan):
        problems.append("{0}: names a credential outside its steps".format(job_id))
    for step in _steps(job):
        label = "{0}: step {1!r}".format(job_id, step.get("name") or step.get("id") or "?")
        uses = str(step.get("uses", ""))
        if any(m in uses for m in MINTS_TOKEN):
            problems.append("{0} mints the App token ({1})".format(label, uses))
        scan = copy.deepcopy(step)
        if uses.startswith("actions/checkout@"):
            with_ = scan.get("with") or {}
            if str(with_.get("persist-credentials", "")).lower() != "false":
                problems.append("{0}: actions/checkout without persist-credentials: "
                                "false".format(label))
            # Only the job's own read-only token: any secret a job references
            # sits in its runner's memory, which the agent-authored code it
            # runs can read (passwordless sudo on a hosted runner) -- even
            # when persist-credentials keeps it out of .git/config.
            token = str(with_.pop("token", "${{ github.token }}") or "")
            if token.replace(" ", "") != "${{github.token}}":
                problems.append("{0}: actions/checkout token {1!r} is not the job's own "
                                "github.token".format(label, token))
        if names_credential(scan):
            problems.append("{0} names a credential".format(label))
    return problems


# --- candidate code (owner decision, 2026-12-01; #1350) ---------------------

UPDATER_WORKFLOW = "auto-update-spec-kit.yml"
# What a candidate job hands on: anything a later job downloads by these
# names was produced by candidate code.
CANDIDATE_ARTIFACTS = (
    "auto-update-spec-kit-prepare-candidate",
    "auto-update-spec-kit-prepare-bundle",
    "auto-update-spec-kit-e2e-scaffold",
    "auto-update-spec-kit-e2e-agent-output",
)
EXPRESSION_RE = re.compile(r"\$\{\{.*?\}\}", re.S)
UV_ACTION = "astral-sh/setup-uv@"
# A shell command that is `uvx` (not one that names it in an echo or a
# comment): at the start of a line or after `;`, `&&`, `||`, `|`, `(`, `$(`
# or a backquote, with optional `if`, `then`, `elif`, `do`, `!`, `(` or `{`
# in front.
UVX_RE = re.compile(
    r"^[^#\n]*?(?:^|[;&|(`])\s*(?:(?:if|then|elif|do)\s+|!\s*|\(\s*|\{\s*)*uvx\b",
    re.MULTILINE)
# A shell line that executes a .specify script (bash <path>, or the path).
SPECIFY_SCRIPT_RE = re.compile(
    r"^[^#\n]*?(?:^|[\s;&|(])(?:bash\s+)?(?:\S*/)?\.specify/scripts/\S+\.sh\b", re.MULTILINE)
MODEL_SECRETS = ("claude-code-oauth-token", "anthropic-api-key")
CANDIDATE_MINTS = MINTS_TOKEN + ("scoped-app-token",)
# Main's CREDENTIAL_RE, minus the job's own github.token (the decision
# allows it), plus the scratch token and a token-named step or job output.
# Read through main's _strings/_expressions the way names_credential is.
CANDIDATE_CREDENTIAL_RE = re.compile(
    r"(?i:secrets\s*(?:\.\s*[\w-]*|\[[^\]\n]*\]?))|WC_BOT_TOKEN|WC_SCRATCH_TOKEN|ACTIONS_ID_TOKEN_REQUEST"
    r"|(?i:(?:steps|needs)\s*\.\s*[\w-]+\s*\.\s*outputs\s*(?:\.\s*[\w-]*|\[\s*'[^']*)token)")
# The model credentials, each named whole (secrets.anthropic-api-key-admin
# is another secret), in either form and any letter case.
MODEL_SECRET_RE = re.compile(
    r"(?i)secrets\s*(?:\.\s*(?:{0})(?![\w-])|\[\s*'(?:{0})'\s*\])".format(
        "|".join(re.escape(m) for m in MODEL_SECRETS)))
# A whole secrets context in a ${{ }} (toJSON(secrets)); a whole github
# context carries only the job's own token, which the decision allows.
WHOLE_SECRETS_RE = re.compile(r"(?i)(?<![\w.-])secrets(?![\w-]|\s*[.\[])")

# (workflow, job) -> why a job that runs the Spec Kit CLI runs an ADOPTED
# release, so the candidate rule does not apply to it.
EXEMPT_ADOPTED_RELEASE_JOBS = {
    ("auto-release.yml", "verify-e2e"): Exemption(
        reason=(
            "scaffolds the release-verification test repository with the "
            "Spec Kit version read from SPECKIT_SUPPORTED_VERSION at the "
            "wing-commander head under verification, a merged (adopted) pin"),
        issue=(),
        permanent=True,
        permanent_reason=(
            "An adopted release runs in every stage with credentials; the "
            "rule covers only a release not yet adopted."),
        decided_by=(1350,),
    ),
}

# (workflow, job) -> why a job still runs candidate code beside a credential.
EXEMPT_CANDIDATE_JOBS = {}


def runs_spec_kit_cli(job):
    """Why `job` runs the Spec Kit CLI ([] when it does not)."""
    why = []
    for step in _steps(job):
        label = repr(step.get("name") or step.get("id") or "?")
        if str(step.get("uses", "")).startswith(UV_ACTION):
            why.append("step {0} installs uv for the Spec Kit CLI".format(label))
        if UVX_RE.search(str(step.get("run", ""))):
            why.append("step {0} runs uvx (the Spec Kit CLI)".format(label))
    return why


def _expand_braces(pattern):
    """download-artifact's `pattern:` is a minimatch glob: expand its
    {a,b} alternations (unnested) so fnmatch can read it."""
    m = re.search(r"\{([^{}]*)\}", pattern)
    if not m:
        return [pattern]
    out = []
    for alt in m.group(1).split(","):
        out += _expand_braces(pattern[:m.start()] + alt + pattern[m.end():])
    return out


def downloads_candidate(step):
    """True when a download-artifact step can fetch a candidate artifact:
    by name, by a `pattern:` that matches one, or with neither (every
    artifact of the run). An expression in either stands for any text."""
    if not str(step.get("uses", "")).startswith("actions/download-artifact@"):
        return False
    with_ = step.get("with") or {}
    name, pattern = with_.get("name"), with_.get("pattern")
    if name:
        name = re.sub(r"[\[\]*?]", "[\\g<0>]", EXPRESSION_RE.sub("\0", str(name)))
        return any(fnmatch.fnmatchcase(a, name.replace("\0", "*"))
                   for a in CANDIDATE_ARTIFACTS)
    if not pattern:
        return True
    pattern = EXPRESSION_RE.sub("*", str(pattern))
    return any(fnmatch.fnmatchcase(a, p) for p in _expand_braces(pattern)
               for a in CANDIDATE_ARTIFACTS)


def names_candidate_credential(node):
    """The first credential the decision forbids that `node` names, or None.
    The model credentials and the job's own github.token are allowed."""
    for text in _strings(node):
        text = MODEL_SECRET_RE.sub("", text)
        hit = CANDIDATE_CREDENTIAL_RE.search(text)
        if hit:
            return hit.group(0)
        for e in _expressions(text):
            hit = WHOLE_SECRETS_RE.search(e)
            if hit:
                return hit.group(0)
    return None


def candidate_code(job, adopted=False):
    """Why `job` runs candidate code ([] when it does not). `adopted`: the
    job is registered as running only an adopted release's CLI."""
    why = [] if adopted else runs_spec_kit_cli(job)
    steps = _steps(job)
    if not any(downloads_candidate(s) for s in steps):
        return why
    for step in steps:
        label = repr(step.get("name") or step.get("id") or "?")
        uses = str(step.get("uses", ""))
        run = str(step.get("run", ""))
        if SPECIFY_SCRIPT_RE.search(run):
            why.append("step {0} runs a .specify script from a candidate artifact".format(label))
        if uses.startswith("anthropics/claude-code-action@"):
            # Whatever its tool grants say (a literal --allowedTools, or one
            # built by wing-commander-tool-args): an agent in a job holding
            # a candidate artifact is the agent driving a scaffold.
            why.append("agent step {0} works beside a candidate artifact".format(label))
    return why


def candidate_credential_problems(job_id, job, workflow_env=None):
    """Why a candidate-code job holds a credential the decision forbids.
    `workflow_env` is the workflow's top-level env:, which every job gets."""
    problems = []
    hit = names_candidate_credential(workflow_env)
    if hit:
        problems.append("{0}: the workflow's top-level env: names {1!r}, and every job "
                        "gets it".format(job_id, hit))
    perms = job.get("permissions")
    if not isinstance(perms, dict):
        problems.append("{0}: no job-level permissions: map (it inherits the "
                        "workflow's, id-token: write included)".format(job_id))
    else:
        for scope, level in perms.items():
            if str(level) not in READ_SCOPES:
                problems.append("{0}: permissions {1}: {2} is above read".format(
                    job_id, scope, level))
    if "environment" in job:
        problems.append("{0}: binds an environment: (its secrets would be reachable)".format(
            job_id))
    scan = {k: v for k, v in job.items() if k != "steps"}
    if isinstance(scan.get("container"), dict):
        # The image pull, as rule 2 allows it: the pair and nothing else.
        scan["container"] = {k: v for k, v in scan["container"].items() if k != "credentials"}
        pull = [IMAGE_PULL_SECRET_RE.sub("", t)
                for t in _strings(job["container"].get("credentials"))]
        hit = names_candidate_credential(pull)
        if hit:
            problems.append("{0}: container.credentials names {1!r}, not only the "
                            "image-pull pair".format(job_id, hit))
    hit = names_candidate_credential(scan)
    if hit:
        problems.append("{0}: names {1!r} outside its steps".format(job_id, hit))
    for step in _steps(job):
        label = "{0}: step {1!r}".format(job_id, step.get("name") or step.get("id") or "?")
        uses = str(step.get("uses", ""))
        if any(m in uses for m in CANDIDATE_MINTS):
            problems.append("{0} mints an App token ({1})".format(label, uses))
        if uses.startswith("actions/checkout@"):
            with_ = step.get("with") or {}
            if str(with_.get("persist-credentials", "")).lower() != "false":
                problems.append("{0}: actions/checkout without persist-credentials: "
                                "false".format(label))
            token = str(with_.get("token", "${{ github.token }}") or "")
            if token.replace(" ", "") != "${{github.token}}":
                problems.append("{0}: actions/checkout token {1!r} is not the job's own "
                                "github.token".format(label, token))
        hit = names_candidate_credential(step)
        if hit:
            problems.append("{0} names {1!r}".format(label, hit))
    return problems


def check_candidate_docs(docs, exempt, adopted=None):
    """`docs`: {workflow name: parsed document}. Returns problems."""
    adopted = EXEMPT_ADOPTED_RELEASE_JOBS if adopted is None else adopted
    problems = []
    if UPDATER_WORKFLOW not in docs:
        raise Undeterminable("{0} not read".format(UPDATER_WORKFLOW))
    for name, doc in docs.items():
        jobs = (doc or {}).get("jobs")
        if not isinstance(jobs, dict) or not jobs:
            raise Undeterminable("{0}: no jobs: mapping".format(name))
        runs_any = False
        workflow_env = (doc or {}).get("env")
        for job_id, job in jobs.items():
            key = (name, job_id)
            if key in adopted and not runs_spec_kit_cli(job or {}):
                problems.append("{0}: adopted-release exemption for job {1!r} is stale -- "
                                "it no longer runs the Spec Kit CLI; drop the "
                                "entry".format(name, job_id))
            why = candidate_code(job or {}, adopted=key in adopted)
            runs_any = runs_any or bool(why)
            if key in exempt:
                if not why:
                    problems.append("{0}: candidate exemption for job {1!r} is stale -- it "
                                    "no longer runs candidate code; drop the entry".format(
                                        name, job_id))
                elif not candidate_credential_problems(job_id, job or {}, workflow_env):
                    problems.append("{0}: candidate exemption for job {1!r} is stale -- it "
                                    "is credential-free now; drop the entry".format(
                                        name, job_id))
                continue
            if not why:
                continue
            for p in candidate_credential_problems(job_id, job or {}, workflow_env):
                problems.append("{0}: job {1!r} runs candidate code ({2}) and {3} -- "
                                "candidate code runs only in a job with no App token, "
                                "App key, scratch-repository token or id-token".format(
                                    name, job_id, why[0], p.split(": ", 1)[-1]))
        for entry in list(exempt) + list(adopted):
            if entry[0] == name and entry[1] not in jobs:
                problems.append("{0}: exemption for job {1!r} names no job; drop the "
                                "entry".format(*entry))
        if name == UPDATER_WORKFLOW and not runs_any:
            raise Undeterminable("{0}: no job runs candidate code, so the candidate "
                                 "rule has nothing to hold".format(name))
    # An entry whose workflow is gone matches no name above; it would
    # exempt a job again the day a workflow by that name returns.
    for entry in sorted(set(exempt) | set(adopted)):
        if entry[0] not in docs:
            problems.append("{0}: exemption for job {1!r} names a workflow that is not "
                            "in the repository; drop the entry".format(*entry))
    return problems


def all_workflows(directory=WORKFLOWS):
    """Every workflow file's name: the rule covers any workflow that can run
    an unadopted release, today's and later ones alike."""
    return tuple(sorted(n for n in os.listdir(directory) if n.endswith((".yml", ".yaml"))))


def check_candidates(docs, exempt=EXEMPT_CANDIDATE_JOBS, adopted=None):
    try:
        return check_candidate_docs(docs, exempt, adopted)
    except Undeterminable as exc:
        return ["candidate jobs cannot be determined: {0}".format(exc)]


def _uses_with_site(job, composite, site):
    for step in _steps(job):
        if composite in str(step.get("uses", "")) and \
                str((step.get("with") or {}).get("site", "")) == site:
            return True
    return False


def check_docs(docs, sites, exempt, cf_jobs=None):
    """`docs`: {workflow name: parsed document}. Returns problems."""
    problems = []
    used_exemptions = set()
    for (name, job_id), why in (cf_jobs or {}).items():
        jobs = (docs.get(name) or {}).get("jobs")
        if not isinstance(jobs, dict) or not isinstance(jobs.get(job_id), dict):
            raise Undeterminable("{0}: credential-free job {1!r} not found".format(
                name, job_id))
        for p in credential_problems(job_id, jobs[job_id],
                                     workflow_env=docs[name].get("env")):
            problems.append("{0}: {1} -- this job must stay credential-free: it {2}".format(
                name, p, why))
    for name, doc in docs.items():
        jobs = (doc or {}).get("jobs")
        if not isinstance(jobs, dict) or not jobs:
            raise Undeterminable("{0}: no jobs: mapping".format(name))
        for job_id, job in jobs.items():
            for need in _needs(job):
                if need not in jobs:
                    raise Undeterminable("{0}: job {1!r} needs {2!r}, which does not "
                                         "exist".format(name, job_id, need))
            if not credential_problems(job_id, job or {}, workflow_env=(doc or {}).get("env")):
                continue
            for key, how in suite_steps(job or {}):
                if (name, job_id, key) in exempt:
                    used_exemptions.add((name, job_id, key))
                    continue
                problems.append("{0}: job {1!r} holds credentials and its step {2!r} {3} "
                                "-- the gate suite runs only in a credential-free job "
                                "(FR-001/FR-006)".format(name, job_id, key, how))
    for entry in exempt:
        if entry[0] in docs and entry not in used_exemptions:
            problems.append("{0}: exemption for job {1!r} step {2!r} is stale -- that step "
                            "no longer runs the suite; drop the entry".format(*entry))
    for site, where in sites.items():
        doc = docs.get(where.workflow)
        if doc is None:
            raise Undeterminable("site {0}: {1} not read".format(site, where.workflow))
        jobs = doc.get("jobs") or {}
        gate = jobs.get(where.gate_job)
        reader = jobs.get(where.reader)
        if gate is None or reader is None:
            raise Undeterminable("site {0}: {1} has no job {2!r}".format(
                site, where.workflow, where.gate_job if gate is None else where.reader))
        if not _uses_with_site(gate, CONTAINED_COMPOSITE, site):
            problems.append("site {0}: job {1!r} does not run {2} with site: {0}".format(
                site, where.gate_job, CONTAINED_COMPOSITE))
        # A hung suite must end as a failed step (no verdict: red), never as
        # a job timeout, which ends the job 'cancelled' -- read as a gate job
        # replaced while pending (code review of #990).
        for st in _steps(gate):
            if CONTAINED_COMPOSITE in str(st.get("uses", "")) and not st.get("timeout-minutes"):
                problems.append("site {0}: job {1!r} runs the suite with no step "
                                "timeout-minutes, so a hung suite ends the job cancelled, "
                                "not red".format(site, where.gate_job))
        for p in credential_problems(where.gate_job, gate, workflow_env=doc.get("env")):
            problems.append("site {0}: {1}".format(site, p))
        if where.gate_job not in _needs(reader):
            problems.append("site {0}: job {1!r} does not need {2!r}, so it cannot wait for "
                            "the verdict".format(site, where.reader, where.gate_job))
        if not _uses_with_site(reader, VERDICT_COMPOSITE, site):
            problems.append("site {0}: job {1!r} does not read the verdict through {2} with "
                            "site: {0}".format(site, where.reader, VERDICT_COMPOSITE))
    return problems


# --- split-job guards (spec 145 FR-010/FR-011) ------------------------------

# (workflow, job) -> the job it was split from, whose guards it carries.
# Every gate-suite job and verdict reader in SITES and every publish job is
# here; GUARD_PROBLEM fails on one missing from this table.
SPLIT_FROM = {
    # The cycle verdict's reader is the parent itself: its guards are its own.
    ("implement.yml", "implement"): "implement",
    ("implement.yml", "implement-publish"): "implement",
    ("implement.yml", "gate-suite-implement-cycle"): "implement",
    ("implement.yml", "gate-suite-implement-retry"): "implement",
    ("implement.yml", "implement-retry"): "implement",
    ("implement.yml", "implement-retry-publish"): "implement",
    ("implement.yml", "implement-finish"): "implement",
    ("implement.yml", "gate-suite-implement-post"): "implement",
    ("implement.yml", "implement-dispatch"): "implement",
    ("board-loop.yml", "gate-suite-fix"): "fix-agent",
    ("board-loop.yml", "fix"): "fix-agent",
    ("board-loop.yml", "gate-suite-review-fixup"): "review",
    ("board-loop.yml", "review-fixup-publish"): "review",
    ("pr-conversation.yml", "act-publish"): "act",
}
# The composites a job publishes through. Every job in COVERED_WORKFLOWS that
# uses one is a publish job (publish_jobs), derived from the workflows, never
# hand-kept, so a new publisher fails as
# unlisted in SPLIT_FROM until its guards are held (spec 145 FR-011).
PUBLISH_COMPOSITES = ("wing-commander-publish-stranded-commits",
                      "wing-commander-hardened-push")
LIFECYCLE_CHECK = "wing-commander-lifecycle-gate"
KILL_SWITCH_CHECK = "wing-commander-board-stop-check"


def _uses_step(job, composite):
    return any(composite in str(s.get("uses", "")) for s in _steps(job))


def _lifecycle_gated_if(job, jobs):
    """True when the job's own if: reads an output of a job in its needs:
    that runs the lifecycle check."""
    cond = str(job.get("if", ""))
    for need in _needs(job):
        upstream = jobs.get(need)
        if (isinstance(upstream, dict) and _uses_step(upstream, LIFECYCLE_CHECK)
                and "needs.{0}.outputs.".format(need) in cond):
            return True
    return False


def publish_jobs(docs):
    """(workflow, job) for every job in a covered workflow that pushes
    through one of PUBLISH_COMPOSITES."""
    found = set()
    for name in COVERED_WORKFLOWS:
        jobs = (docs.get(name) or {}).get("jobs") or {}
        for job_id, job in jobs.items():
            if isinstance(job, dict) and any(_uses_step(job, c) for c in PUBLISH_COMPOSITES):
                found.add((name, job_id))
    return found


def guard_problems(docs, sites=SITES, split_from=None, publish=None):
    """FR-010/FR-011: every gate-suite job, verdict reader and publish job
    holds the concurrency group of the job it was split from. One that
    acts (a reader or publisher; a gate-suite job's only output is its
    verdict artifact, and Gate 152 keeps the lifecycle read's token out of
    it) also re-runs the parent's lifecycle check and kill-switch re-check."""
    split_from = SPLIT_FROM if split_from is None else split_from
    publish = publish_jobs(docs) if publish is None else publish
    gate_jobs = {(s.workflow, s.gate_job) for s in sites.values()}
    acting = {(s.workflow, s.reader) for s in sites.values()} | set(publish)
    problems = []
    for key in sorted(gate_jobs | acting):
        if key not in split_from:
            problems.append("{0}: job {1!r} is a gate-suite, reader or publish job with no "
                            "entry in SPLIT_FROM, so its guards are not held".format(*key))
    for (name, job_id), parent_id in sorted(split_from.items()):
        jobs = (docs.get(name) or {}).get("jobs") or {}
        job, parent = jobs.get(job_id), jobs.get(parent_id)
        if not isinstance(job, dict) or not isinstance(parent, dict):
            raise Undeterminable("{0}: guarded job {1!r} or its parent {2!r} not found".format(
                name, job_id, parent_id))
        want = (parent.get("concurrency") or {}).get("group")
        got = (job.get("concurrency") or {}) if isinstance(job.get("concurrency"), dict) else {}
        if not want:
            raise Undeterminable("{0}: parent job {1!r} has no concurrency group".format(
                name, parent_id))
        if got.get("group") != want or got.get("cancel-in-progress") is not False:
            problems.append("{0}: job {1!r} does not hold {2!r}'s concurrency group {3!r} with "
                            "cancel-in-progress: false (FR-010)".format(name, job_id, parent_id,
                                                                        want))
        # A gate-suite job may not hold the lifecycle read's token (rule 2),
        # so its lifecycle guard is a job-level if: on an output of a job it
        # needs that ran the lifecycle check itself.
        if ((name, job_id) in gate_jobs and _uses_step(parent, LIFECYCLE_CHECK)
                and not _lifecycle_gated_if(job, jobs)):
            problems.append("{0}: gate-suite job {1!r} has no job-level if: on an output of a "
                            "job it needs that runs {2!r}'s lifecycle check ({3}) "
                            "(FR-010)".format(name, job_id, parent_id, LIFECYCLE_CHECK))
        if job_id == parent_id or (name, job_id) not in acting:
            continue
        # A parent that reads the kill switch at all -- a re-check step, or
        # the pause variable in its job-level if: -- obliges a job that acts
        # after it to re-check it: the switch can be set in between.
        parent_paused = _uses_step(parent, KILL_SWITCH_CHECK) or "_PAUSED" in str(
            parent.get("if", ""))
        for composite, what, owed in (
                (LIFECYCLE_CHECK, "lifecycle check", _uses_step(parent, LIFECYCLE_CHECK)),
                (KILL_SWITCH_CHECK, "kill-switch re-check", parent_paused)):
            if owed and not _uses_step(job, composite):
                problems.append("{0}: job {1!r} acts without {2!r}'s {3} ({4}) (FR-010)".format(
                    name, job_id, parent_id, what, composite))
    return problems


def guards(docs, **kw):
    try:
        return guard_problems(docs, **kw)
    except Undeterminable as exc:
        return ["split-job guards cannot be determined: {0}".format(exc)]


def _guard_mutations():
    def jobs(docs, wf):
        return docs[wf]["jobs"]

    def drop_steps(job, composite):
        job["steps"] = [s for s in job["steps"] if composite not in str(s.get("uses", ""))]

    return (
        ("gate-suite-implement-cycle loses its concurrency group",
         lambda d: jobs(d, "implement.yml")["gate-suite-implement-cycle"].pop("concurrency"),
         "job 'gate-suite-implement-cycle' does not hold 'implement''s concurrency group"),
        ("gate-suite-implement-retry cancels in progress",
         lambda d: jobs(d, "implement.yml")["gate-suite-implement-retry"]["concurrency"].update(
             {"cancel-in-progress": True}),
         "job 'gate-suite-implement-retry' does not hold"),
        ("gate-suite-fix joins another group",
         lambda d: jobs(d, "board-loop.yml")["gate-suite-fix"]["concurrency"].update(
             {"group": "wing-commander-board-loop-gate"}),
         "job 'gate-suite-fix' does not hold 'fix-agent''s concurrency group"),
        ("review-fixup-publish loses its kill-switch re-check",
         lambda d: drop_steps(jobs(d, "board-loop.yml")["review-fixup-publish"], KILL_SWITCH_CHECK),
         "job 'review-fixup-publish' acts without 'review''s kill-switch re-check"),
        ("fix loses its kill-switch re-check",
         lambda d: drop_steps(jobs(d, "board-loop.yml")["fix"], KILL_SWITCH_CHECK),
         "job 'fix' acts without 'fix-agent''s kill-switch re-check"),
        ("implement-retry-publish loses its lifecycle check",
         lambda d: drop_steps(jobs(d, "implement.yml")["implement-retry-publish"], LIFECYCLE_CHECK),
         "job 'implement-retry-publish' acts without 'implement''s lifecycle check"),
        ("gate-suite-implement-cycle's if: drops the lifecycle read",
         lambda d: jobs(d, "implement.yml")["gate-suite-implement-cycle"].update(
             {"if": "!cancelled() && needs.fold-turn-implement.result == 'success'"}),
         "gate-suite job 'gate-suite-implement-cycle' has no job-level if: on an output"),
        ("fold-turn-implement loses the lifecycle read the cycle suite is gated on",
         lambda d: drop_steps(jobs(d, "implement.yml")["fold-turn-implement"], LIFECYCLE_CHECK),
         "gate-suite job 'gate-suite-implement-cycle' has no job-level if: on an output"),
        ("implement-dispatch loses its lifecycle check",
         lambda d: drop_steps(jobs(d, "implement.yml")["implement-dispatch"], LIFECYCLE_CHECK),
         "job 'implement-dispatch' acts without 'implement''s lifecycle check"),
    )


def guard_self_test(base):
    failures = []
    shipped = guards(base)
    if shipped:
        failures += ["the shipped workflows already fail the guard check: " + p for p in shipped]
    for label, mutate, expect in _guard_mutations():
        docs = copy.deepcopy(base)
        mutate(docs)
        got = guards(docs)
        if any(expect in p for p in got):
            print("note: guard mutation caught ({0}): {1}".format(
                label, next(p for p in got if expect in p)))
        else:
            failures.append("guard mutation {0!r} not caught for {1!r}: {2}".format(
                label, expect, got))
    unlisted = dict(SPLIT_FROM)
    del unlisted[("implement.yml", "implement-retry-publish")]
    got = guards(base, split_from=unlisted)
    if not any("'implement-retry-publish' is a gate-suite, reader or publish job with no entry"
               in p for p in got):
        failures.append("a publish job missing from SPLIT_FROM not caught: {0}".format(got))
    # A new publisher is found from the workflow itself, not from a list.
    docs = copy.deepcopy(base)
    docs["implement.yml"]["jobs"]["planted-publish"] = {
        "needs": ["implement"], "runs-on": "ubuntu-latest",
        "steps": [{"uses": "./.wing-commander-pipeline/.github/actions/"
                           "wing-commander-hardened-push"}]}
    got = guards(docs)
    if not any("'planted-publish' is a gate-suite, reader or publish job with no entry"
               in p for p in got):
        failures.append("an unguarded publish job added to a workflow not caught: {0}".format(
            got))
    return failures


def load(directory, names):
    docs = {}
    for name in names:
        path = os.path.join(directory, name)
        try:
            with open(path, encoding="utf-8") as fh:
                docs[name] = yaml.safe_load(fh)
        except (OSError, yaml.YAMLError) as exc:
            raise Undeterminable("{0}: {1}".format(name, exc))
    return docs


def check(docs, sites=SITES, exempt=EXEMPT_GATE_SUITE_SITES, cf_jobs=CREDENTIAL_FREE_JOBS):
    try:
        return check_docs(docs, sites, exempt, cf_jobs)
    except Undeterminable as exc:
        return ["job graph cannot be determined: {0}".format(exc)]


def run():
    try:
        docs = load(WORKFLOWS, COVERED_WORKFLOWS + CREDENTIAL_FREE_WORKFLOWS)
    except Undeterminable as exc:
        problems = ["job graph cannot be determined: {0}".format(exc)]
    else:
        problems = check(docs) + guards(docs)
    try:
        problems += check_candidates(load(WORKFLOWS, all_workflows()))
    except Undeterminable as exc:
        problems.append("candidate jobs cannot be determined: {0}".format(exc))
    for p in problems:
        print("::error::Gate 152: " + p)
    if problems:
        return 1
    print("Gate 152: the gate suite runs only in credential-free jobs at {0} site(s); "
          "{1} recorded deferral(s); {2} other credential-free job(s) hold. Candidate "
          "Spec Kit code runs only in credential-free jobs; {3} recorded deferral(s).".format(
              len(SITES), len(EXEMPT_GATE_SUITE_SITES), len(CREDENTIAL_FREE_JOBS),
              len(EXEMPT_CANDIDATE_JOBS)))
    return 0


# --- self-test ---------------------------------------------------------------

FIXTURE_SITES = {"board-fix": Site("w.yml", "gate", "publish")}
FIXTURE_CASES = (
    ("good.yml", None),
    ("app-token.yml", "mints the App token"),
    ("permissions-write.yml", "above read"),
    ("persisted-credentials.yml", "persist-credentials"),
    ("secret-in-gate.yml", "names a credential"),
    ("in-job.yml", "holds credentials and its step"),
    ("undeterminable.yml", "cannot be determined"),
    ("no-verdict-reader.yml", "does not read the verdict"),
)


def _mutations():
    def gate_write(docs):
        docs["board-loop.yml"]["jobs"]["gate-suite-fix"]["permissions"]["contents"] = "write"

    def gate_ctx(docs):
        docs["implement.yml"]["jobs"]["gate-suite-implement-cycle"]["steps"].insert(
            1, {"name": "ctx", "uses": "./.wing-commander-pipeline/.github/actions/"
                "wing-commander-context"})

    def suite_back_in_fix(docs):
        docs["board-loop.yml"]["jobs"]["fix"]["steps"].append(
            {"id": "gate-suite-again", "run": "set +e\npython3 .github/scripts/run-local-gates.py\n"})

    def suite_back_in_review(docs):
        docs["board-loop.yml"]["jobs"]["review"]["steps"].append(
            {"id": "x", "uses": "./.wc-pristine-repo/.github/actions/" + CONTAINED_COMPOSITE})

    def gate_job_gone(docs):
        del docs["implement.yml"]["jobs"]["gate-suite-implement-cycle"]
        docs["implement.yml"]["jobs"]["implement"]["needs"].remove("gate-suite-implement-cycle")

    def container_env_secret(docs):
        docs["implement.yml"]["jobs"]["gate-suite-implement-cycle"]["container"]["env"][
            "TOK"] = "${{ secrets.speckit-app-private-key }}"

    def pat_checkout(docs):
        for st in docs["implement.yml"]["jobs"]["gate-suite-implement-cycle"]["steps"]:
            if st.get("name") == "Checkout pipeline repository (shared composite actions)":
                st["with"]["token"] = "${{ secrets.pipeline-repo-token || github.token }}"

    def no_step_timeout(docs):
        for st in docs["board-loop.yml"]["jobs"]["gate-suite-fix"]["steps"]:
            st.pop("timeout-minutes", None)

    def reader_not_waiting(docs):
        docs["board-loop.yml"]["jobs"]["review-fixup-publish"]["needs"].remove(
            "gate-suite-review-fixup")

    def stale_exemption(docs):
        # No exemption is shipped, so one is invented for a step that runs
        # no suite.
        return {("implement.yml", "implement-retry", "gate-suite-retry"): Exemption(
            reason="self-test", issue=(1,))}

    def suite_back_in_retry(docs):
        docs["implement.yml"]["jobs"]["implement-retry"]["steps"].append(
            {"id": "suite-inline", "uses": "./.wing-commander-pipeline/.github/actions/"
             + CONTAINED_COMPOSITE})

    def _retry_suite_step(docs):
        steps = docs["implement.yml"]["jobs"]["gate-suite-implement-retry"]["steps"]
        return next(s for s in steps if CONTAINED_COMPOSITE in str(s.get("uses", "")))

    def retry_suite_moved_to_publish(docs):
        # spec 145 T008: the retry suite step moved out of its credential-free
        # job into the job that holds the App token to push.
        jobs = docs["implement.yml"]["jobs"]
        step = _retry_suite_step(docs)
        jobs["gate-suite-implement-retry"]["steps"].remove(step)
        jobs["implement-retry-publish"]["steps"].append(dict(step, id="retry-suite-moved"))

    def retry_gate_write(docs):
        docs["implement.yml"]["jobs"]["gate-suite-implement-retry"]["permissions"][
            "contents"] = "write"

    def retry_gate_ctx(docs):
        docs["implement.yml"]["jobs"]["gate-suite-implement-retry"]["steps"].insert(
            1, {"name": "ctx", "uses": "./.wing-commander-pipeline/.github/actions/"
                "wing-commander-context"})

    def retry_reader_not_waiting(docs):
        docs["implement.yml"]["jobs"]["implement-retry"]["needs"].remove(
            "gate-suite-implement-retry")

    def post_gate_write(docs):
        docs["implement.yml"]["jobs"]["gate-suite-implement-post"]["permissions"][
            "contents"] = "write"

    def post_gate_ctx(docs):
        docs["implement.yml"]["jobs"]["gate-suite-implement-post"]["steps"].insert(
            1, {"name": "ctx", "uses": "./.wing-commander-pipeline/.github/actions/"
                "wing-commander-context"})

    def dispatch_runs_suite(docs):
        docs["implement.yml"]["jobs"]["implement-dispatch"]["steps"].append(
            {"id": "suite-again", "run": "python3 .github/scripts/run-local-gates.py\n"})

    def dispatch_not_waiting(docs):
        docs["implement.yml"]["jobs"]["implement-dispatch"]["needs"].remove(
            "gate-suite-implement-post")

    def _verify(docs):
        return docs["auto-update-spec-kit.yml"]["jobs"]["verify"]

    def updater_verify_ctx(docs):
        # The three setup steps verify carried before it went credential-free.
        _verify(docs)["steps"][1:1] = [
            {"name": "Resolve pipeline ref", "id": "pipeline-ref",
             "env": {"JOB_WORKFLOW_SHA": "${{ github.job_workflow_sha }}"},
             "run": 'ref="$JOB_WORKFLOW_SHA"\n'},
            {"name": "Checkout pipeline repository (shared composite actions)",
             "uses": "actions/checkout@v7",
             "with": {"repository": "${{ inputs.pipeline-repo }}",
                      "ref": "${{ steps.pipeline-ref.outputs.ref }}",
                      "token": "${{ github.token }}", "path": ".wing-commander-pipeline",
                      "persist-credentials": False}},
            {"name": "Wing Commander context", "id": "ctx",
             "uses": "./.wing-commander-pipeline/.github/actions/wing-commander-context",
             "with": {"app-id": "${{ secrets.speckit-app-id }}",
                      "private-key": "${{ secrets.speckit-app-private-key }}"}},
        ]

    def updater_verify_direct_mint(docs):
        _verify(docs)["steps"].insert(1, {"uses": "actions/create-github-app-token@v3"})

    def updater_verify_app_key(docs):
        _verify(docs)["steps"][-1].setdefault("env", {})["KEY"] = (
            "${{ secrets.speckit-app-private-key }}")

    def updater_verify_bot_token(docs):
        _verify(docs)["steps"].insert(1, {"run": 'echo "$WC_BOT_TOKEN" >/dev/null\n'})

    def updater_verify_id_token(docs):
        _verify(docs)["permissions"]["id-token"] = "write"

    def updater_verify_oidc_request(docs):
        _verify(docs)["steps"].insert(1, {"run": 'curl -H "x: $ACTIONS_ID_TOKEN_REQUEST_TOKEN"\n'})

    def updater_verify_inherits(docs):
        del _verify(docs)["permissions"]

    def updater_verify_write(docs):
        _verify(docs)["permissions"]["contents"] = "write"

    def updater_verify_persisted_checkout(docs):
        _verify(docs)["steps"][0]["with"].pop("persist-credentials")

    def site_binds_environment(docs):
        # Rule 2 holds a gate-suite site job to no environment: binding.
        docs["board-loop.yml"]["jobs"]["gate-suite-fix"]["environment"] = {
            "name": "${{ inputs.environment }}"}

    def updater_verify_binds_environment(docs):
        # The shape verify carried before it was held to rule 2 whole.
        _verify(docs)["environment"] = {
            "name": "${{ inputs.environment }}",
            "deployment": "${{ inputs.environment-deployment }}"}

    def updater_verify_whole_context(docs):
        _verify(docs)["steps"][-1].setdefault("env", {})["ALL"] = "${{ toJSON(secrets) }}"

    def updater_verify_indexed_secret(docs):
        _verify(docs)["steps"][-1].setdefault("env", {})["KEY"] = (
            "${{ secrets['speckit-app-private-key'] }}")

    def updater_verify_indexed_token(docs):
        _verify(docs)["steps"][-1].setdefault("env", {})["TOK"] = '${{ github["token"] }}'

    def updater_verify_case(docs):
        _verify(docs)["steps"][-1].setdefault("env", {})["KEY"] = (
            "${{ Secrets.speckit-app-private-key }}")

    def updater_verify_token_case(docs):
        _verify(docs)["steps"][-1].setdefault("env", {})["TOK"] = "${{ github.TOKEN }}"

    def updater_verify_whole_github(docs):
        _verify(docs)["steps"][-1].setdefault("env", {})["CTX"] = "${{ toJSON(github) }}"

    def updater_verify_literal_close(docs):
        _verify(docs)["steps"][-1].setdefault("env", {})["ALL"] = (
            "${{ format('}}', toJSON(secrets)) }}")

    def updater_verify_inherit(docs):
        _verify(docs)["secrets"] = "inherit"

    def updater_workflow_env(docs):
        docs["auto-update-spec-kit.yml"]["env"] = {
            "KEY": "${{ secrets.speckit-app-private-key }}"}

    def updater_verify_pull_secret(docs):
        _verify(docs)["container"]["credentials"] = {
            "username": "x", "password": "${{ secrets.speckit-app-private-key }}"}

    def updater_verify_gone(docs):
        del docs["auto-update-spec-kit.yml"]["jobs"]["verify"]
        act = docs["auto-update-spec-kit.yml"]["jobs"]["act"]
        act["needs"] = [n for n in act["needs"] if n != "verify"]

    return (
        ("updater verify regains its context step, pipeline checkout and App secrets",
         updater_verify_ctx, "verify: step 'Wing Commander context' mints the App token"),
        ("updater verify mints the App token directly", updater_verify_direct_mint,
         "mints the App token"),
        ("updater verify names the App key", updater_verify_app_key, "names a credential"),
        ("updater verify reads WC_BOT_TOKEN", updater_verify_bot_token, "names a credential"),
        ("updater verify granted id-token: write", updater_verify_id_token,
         "permissions id-token: write is above read"),
        ("updater verify requests an OIDC token", updater_verify_oidc_request,
         "names a credential"),
        ("updater verify loses its permissions: block", updater_verify_inherits,
         "verify: no job-level permissions"),
        ("updater verify granted contents: write", updater_verify_write,
         "verify: permissions contents: write is above read"),
        ("updater verify's checkout persists credentials", updater_verify_persisted_checkout,
         "verify: step 'Checkout consumer repository (bootstrap, default token)': "
         "actions/checkout without persist-credentials"),
        ("updater verify binds an environment", updater_verify_binds_environment,
         "verify: binds an environment: (its secrets would be reachable) -- this job must "
         "stay credential-free"),
        ("gate-suite-fix binds an environment", site_binds_environment,
         "site board-fix: gate-suite-fix: binds an environment"),
        ("updater verify dumps the whole secrets context", updater_verify_whole_context,
         "verify: step 'Upload verify diagnostics' names a credential"),
        ("updater verify indexes a secret by name", updater_verify_indexed_secret,
         "verify: step 'Upload verify diagnostics' names a credential"),
        ("updater verify indexes github['token']", updater_verify_indexed_token,
         "verify: step 'Upload verify diagnostics' names a credential"),
        ("updater verify names a secret as Secrets.", updater_verify_case,
         "verify: step 'Upload verify diagnostics' names a credential"),
        ("updater verify names github.TOKEN", updater_verify_token_case,
         "verify: step 'Upload verify diagnostics' names a credential"),
        ("updater verify dumps the whole github context", updater_verify_whole_github,
         "verify: step 'Upload verify diagnostics' names a credential"),
        ("updater verify hides toJSON(secrets) after a quoted }}", updater_verify_literal_close,
         "verify: step 'Upload verify diagnostics' names a credential"),
        ("updater verify passes secrets: inherit", updater_verify_inherit,
         "verify: passes secrets: to a called workflow"),
        ("the updater's top-level env: names a secret", updater_workflow_env,
         "verify: the workflow's top-level env: names a credential"),
        ("updater verify's container.credentials names the App key", updater_verify_pull_secret,
         "verify: container.credentials names a credential other than the image-pull pair"),
        ("updater verify removed", updater_verify_gone, "credential-free job 'verify' not found"),
        ("gate-suite-fix granted contents: write", gate_write, "above read"),
        ("gate-suite-implement-cycle mints the App token", gate_ctx, "mints the App token"),
        ("the suite runs in fix again", suite_back_in_fix, "holds credentials and its step"),
        ("review uses the contained composite itself", suite_back_in_review,
         "holds credentials and its step"),
        ("gate-suite-implement-cycle removed", gate_job_gone, "cannot be determined"),
        ("a secret in the gate job's container env", container_env_secret,
         "names a credential outside its steps"),
        ("the implement gate job checks the pipeline out with pipeline-repo-token",
         pat_checkout, "is not the job's own github.token"),
        ("gate-suite-fix's suite step loses its timeout", no_step_timeout,
         "no step timeout-minutes"),
        ("review-fixup-publish no longer needs its gate job", reader_not_waiting,
         "cannot wait for the verdict"),
        ("an exemption outlives its step", stale_exemption, "is stale"),
        ("the retry leg's suite moves back beside its agent", suite_back_in_retry,
         "holds credentials and its step 'suite-inline'"),
        ("the retry suite step moves into implement-retry-publish",
         retry_suite_moved_to_publish,
         "job 'implement-retry-publish' holds credentials and its step 'retry-suite-moved'"),
        ("gate-suite-implement-retry granted contents: write", retry_gate_write,
         "site implement-retry: gate-suite-implement-retry: permissions contents: write"),
        ("gate-suite-implement-retry mints the App token", retry_gate_ctx,
         "site implement-retry: gate-suite-implement-retry: step 'ctx' mints the App token"),
        ("implement-retry no longer needs its gate job", retry_reader_not_waiting,
         "site implement-retry: job 'implement-retry' does not need"),
        ("gate-suite-implement-post granted contents: write", post_gate_write, "above read"),
        ("gate-suite-implement-post mints the App token", post_gate_ctx,
         "mints the App token"),
        ("implement-dispatch runs the suite itself", dispatch_runs_suite,
         "holds credentials and its step 'suite-again'"),
        ("implement-dispatch no longer needs the post-agent job", dispatch_not_waiting,
         "cannot wait for the verdict"),
    )


def _candidate_mutations():
    W = "auto-update-spec-kit.yml"

    def jobs(docs):
        return docs[W]["jobs"]

    def step(job, name):
        return next(s for s in job["steps"] if s.get("name") == name)

    def agent(docs):
        return next(s for s in jobs(docs)["e2e-agent"]["steps"]
                    if str(s.get("uses", "")).startswith("anthropics/claude-code-action@"))

    def cli_back_in_prepare(docs):
        # The shape before the decision: prepare ran the CLI itself.
        cand = jobs(docs)["prepare-candidate"]["steps"]
        jobs(docs)["prepare"]["steps"][-1:-1] = [copy.deepcopy(s) for s in cand
                                                 if "setup-uv" in str(s.get("uses", ""))
                                                 or s.get("id") == "candidate"]

    def scaffold_back_in_stage(docs):
        jobs(docs)["e2e-stage"]["steps"].append({
            "name": "Scaffold", "run": "cd e2e-scratch\nuvx --from \"git+https://github.com/"
            "github/spec-kit.git@v${CANDIDATE}\" specify init . --force\n"})

    def agent_app_token(docs):
        agent(docs)["with"]["github_token"] = "${{ env.WC_BOT_TOKEN }}"

    def agent_ctx(docs):
        jobs(docs)["e2e-agent"]["steps"].insert(2, {
            "name": "ctx", "id": "ctx",
            "uses": "./.wing-commander-pipeline/.github/actions/wing-commander-context"})

    def agent_scratch_mint(docs):
        jobs(docs)["e2e-agent"]["steps"].insert(2, {
            "name": "mint", "uses": "./.wing-commander-pipeline/.github/actions/_shared/"
            "scoped-app-token"})

    def candidate_id_token(docs):
        jobs(docs)["prepare-candidate"]["permissions"]["id-token"] = "write"

    def scaffold_environment(docs):
        jobs(docs)["e2e-scaffold"]["environment"] = {"name": "${{ inputs.environment }}"}

    def verify_environment(docs):
        # A CREDENTIAL_FREE_JOBS job is held to the candidate rule whole,
        # environment: included (#1442 removed the binding rule 2 allowed).
        jobs(docs)["verify"]["environment"] = {
            "name": "${{ inputs.environment }}",
            "deployment": "${{ inputs.environment-deployment }}"}

    def agent_no_permissions(docs):
        del jobs(docs)["e2e-agent"]["permissions"]

    def scaffold_scratch_token(docs):
        step(jobs(docs)["e2e-scaffold"], "Scaffold the candidate")["env"]["GH_TOKEN"] = \
            "${{ env.WC_SCRATCH_TOKEN }}"

    def agent_app_key(docs):
        agent(docs)["env"]["KEY"] = "${{ secrets.speckit-app-private-key }}"

    def scaffold_container_secret(docs):
        jobs(docs)["e2e-scaffold"]["container"]["env"]["T"] = "${{ secrets.speckit-app-id }}"

    def agent_pat_checkout(docs):
        step(jobs(docs)["e2e-agent"], "Checkout pipeline repository (shared composite "
             "actions)")["with"]["token"] = "${{ secrets.pipeline-repo-token }}"

    def agent_relayed_token(docs):
        agent(docs)["env"]["T"] = "${{ needs.prepare.outputs.scratch-token }}"

    def candidate_persists(docs):
        step(jobs(docs)["prepare-candidate"], "Checkout consumer repository (default branch, "
             "no credential kept)")["with"]["persist-credentials"] = True

    def cli_in_another_workflow(docs):
        # A later workflow gains the CLI beside the App token: held to the
        # rule until someone classifies it.
        docs["watchdog.yml"]["jobs"]["speckit-probe"] = {"steps": [
            {"name": "ctx", "uses": "./.wing-commander-pipeline/.github/actions/"
             "wing-commander-context"},
            {"name": "Install uv", "uses": "astral-sh/setup-uv@v0"},
            {"name": "Probe", "run": "uvx --from git+https://github.com/github/spec-kit.git@v9 "
             "specify version\n"}]}

    def adopted_job_without_cli(docs):
        job = docs["auto-release.yml"]["jobs"]["verify-e2e"]
        job["steps"] = [s for s in job["steps"]
                        if "setup-uv" not in str(s.get("uses", ""))
                        and "uvx" not in str(s.get("run", ""))]

    def adopted_job_renamed(docs):
        jobs = docs["auto-release.yml"]["jobs"]
        jobs["verify-e2e-renamed"] = jobs.pop("verify-e2e")

    def no_candidate_job(docs):
        for name in ("prepare-candidate", "e2e-scaffold", "e2e-agent", "verify"):
            jobs(docs)[name] = {"steps": []}

    # main's matcher forms (#1432), held for candidate jobs too.
    def agent_indexed_app_key(docs):
        agent(docs)["env"]["KEY"] = "${{ secrets['speckit-app-private-key'] }}"

    def agent_whole_secrets(docs):
        agent(docs)["env"]["ALL"] = "${{ toJSON(secrets) }}"

    def agent_near_model_secret(docs):
        agent(docs)["env"]["K"] = "${{ secrets.anthropic-api-key-admin }}"

    def agent_upper_case_secret(docs):
        agent(docs)["env"]["K"] = "${{ SECRETS.speckit-app-id }}"

    def workflow_env_secret(docs):
        docs[W]["env"] = {"K": "${{ secrets.speckit-app-id }}"}

    def scaffold_pull_credentials_app_key(docs):
        jobs(docs)["e2e-scaffold"]["container"]["credentials"] = \
            "${{ secrets.speckit-app-private-key }}"

    def uvx_in_substitution(docs):
        jobs(docs)["e2e-stage"]["steps"].append({
            "name": "Probe", "run": "ver=\"$(uvx --from git+https://github.com/github/"
            "spec-kit.git@v${CANDIDATE} specify version)\"\n"})

    def uvx_after_and(docs):
        jobs(docs)["e2e-stage"]["steps"].append({
            "name": "Probe", "run": "cd e2e-scratch && uvx --from x specify init .\n"})

    def unnamed_download_runs_script(docs):
        jobs(docs)["pr-merged"]["steps"] += [
            {"name": "Fetch everything", "uses": "actions/download-artifact@v8"},
            {"name": "Check", "run": "bash .specify/scripts/bash/check-prerequisites.sh\n"}]

    def pattern_download_runs_script(docs):
        jobs(docs)["pr-merged"]["steps"] += [
            {"name": "Fetch", "uses": "actions/download-artifact@v8",
             "with": {"pattern": "auto-update-spec-kit-{e2e-scaffold,other}"}},
            {"name": "Check", "run": "bash .specify/scripts/bash/check-prerequisites.sh\n"}]

    def agent_beside_candidate_artifact(docs):
        jobs(docs)["act"]["steps"].append({
            "name": "Agent", "uses": "anthropics/claude-code-action@v1",
            "with": {"claude_args": "--allowedTools ${{ steps.tools.outputs.allowed }}"}})

    return (
        ("the candidate CLI back in prepare (the shape before the decision)",
         cli_back_in_prepare, "job 'prepare' runs candidate code"),
        ("e2e-stage runs specify init itself again", scaffold_back_in_stage,
         "job 'e2e-stage' runs candidate code"),
        ("e2e-agent's github_token is the App token", agent_app_token, "WC_BOT_TOKEN"),
        ("e2e-agent mints the App token", agent_ctx, "mints an App token"),
        ("e2e-agent mints the scratch token", agent_scratch_mint, "mints an App token"),
        ("prepare-candidate granted id-token: write", candidate_id_token, "above read"),
        ("e2e-scaffold bound to an environment", scaffold_environment, "binds an environment"),
        ("the registered credential-free verify bound to an environment",
         verify_environment, "job 'verify' runs candidate code"),
        ("e2e-agent inherits the workflow's permissions", agent_no_permissions,
         "no job-level permissions"),
        ("e2e-scaffold handed the scratch token", scaffold_scratch_token, "WC_SCRATCH_TOKEN"),
        ("e2e-agent handed the App key", agent_app_key, "secrets.speckit-app-private-key"),
        ("an App secret in e2e-scaffold's container env", scaffold_container_secret,
         "outside its steps"),
        ("e2e-agent checks the pipeline out with pipeline-repo-token", agent_pat_checkout,
         "is not the job's own github.token"),
        ("e2e-agent handed a token another job relays", agent_relayed_token,
         "outputs.scratch-token"),
        ("prepare-candidate persists its checkout credential", candidate_persists,
         "persist-credentials"),
        ("no job runs candidate code", no_candidate_job, "cannot be determined"),
        ("another workflow's job runs the Spec Kit CLI beside the App token",
         cli_in_another_workflow, "job 'speckit-probe' runs candidate code"),
        ("the adopted-release exemption outlives its job's CLI", adopted_job_without_cli,
         "adopted-release exemption for job 'verify-e2e' is stale"),
        ("the adopted-release exemption's job renamed: the renamed job is held to "
         "the rule", adopted_job_renamed, "job 'verify-e2e-renamed' runs candidate code"),
        ("e2e-agent handed the App key by index", agent_indexed_app_key,
         "secrets['speckit-app-private-key']"),
        ("e2e-agent handed every secret at once", agent_whole_secrets, "names 'secrets'"),
        ("e2e-agent handed a secret whose name starts with a model credential's",
         agent_near_model_secret, "secrets.anthropic-api-key-admin"),
        ("e2e-agent handed an App secret in upper case", agent_upper_case_secret,
         "SECRETS.speckit-app-id"),
        ("an App secret in the updater's top-level env:", workflow_env_secret,
         "top-level env:"),
        ("e2e-scaffold's image-pull credentials name the App key",
         scaffold_pull_credentials_app_key, "container.credentials names"),
        ("e2e-stage runs uvx in a command substitution", uvx_in_substitution,
         "job 'e2e-stage' runs candidate code"),
        ("e2e-stage runs uvx after &&", uvx_after_and, "job 'e2e-stage' runs candidate code"),
        ("pr-merged downloads every artifact and runs a .specify script",
         unnamed_download_runs_script, "job 'pr-merged' runs candidate code"),
        ("pr-merged downloads by a pattern and runs a .specify script",
         pattern_download_runs_script, "job 'pr-merged' runs candidate code"),
        ("act runs an agent beside the prepared candidate, its tools granted indirectly",
         agent_beside_candidate_artifact, "job 'act' runs candidate code (agent step"),
    )


def candidate_self_test():
    failures = []
    base = load(WORKFLOWS, all_workflows())
    shipped = check_candidates(base)
    if shipped:
        failures += ["the shipped workflow already fails: " + p for p in shipped]
    # An exemption outliving its need, both ways it can: the job is
    # credential-free already, or runs no candidate code at all.
    for job_id, expect in (("e2e-agent", "is credential-free now"),
                           ("detect", "no longer runs candidate code")):
        got = check_candidates(base, exempt={("auto-update-spec-kit.yml", job_id): None})
        if not any(expect in p for p in got):
            failures.append("a stale candidate exemption for {0!r} not caught for {1!r}: "
                            "{2}".format(job_id, expect, got))
    # The workflow an adopted-release entry names is renamed away.
    renamed = {("auto-release-renamed.yml" if k == "auto-release.yml" else k): v
               for k, v in base.items()}
    got = check_candidates(renamed)
    if not any("adopted-release" not in p and "names a workflow that is not in the "
               "repository" in p and "'verify-e2e'" in p for p in got):
        failures.append("an exemption naming a workflow that is gone not caught: "
                        "{0}".format(got))
    for label, mutate, expect in _candidate_mutations():
        docs = copy.deepcopy(base)
        mutate(docs)
        got = check_candidates(docs)
        if any(expect in p for p in got):
            print("note: candidate mutation caught ({0}): {1}".format(
                label, next(p for p in got if expect in p)[:200]))
        else:
            failures.append("candidate mutation {0!r} not caught for {1!r}: {2}".format(
                label, expect, got))
    for line in ("uvx --from x specify init .", "  if ! uvx --from x", "( uvx x",
                 "then uvx x", "! uvx x", 'ver="$(uvx --from x specify version)"',
                 "cd d && uvx x", "true || uvx x", "cmd; uvx x", "a | uvx x", "x=`uvx y`",
                 "while true; do uvx x; done"):
        if not UVX_RE.search(line):
            failures.append("`{0}` not recognised as a uvx invocation".format(line))
    for line in ("echo \"'uvx' is not available\"", "# uvx --from x",
                 "  echo 'uvx --from x failed'", "command -v uvxx", "true  # a; uvx x"):
        if UVX_RE.search(line):
            failures.append("`{0}` misread as a uvx invocation".format(line))
    for line in ('out="$(cd "$w" && bash .specify/scripts/bash/check-prerequisites.sh --json)"',
                 "e2e-scratch/.specify/scripts/bash/create-new-feature.sh --json x"):
        if not SPECIFY_SCRIPT_RE.search(line):
            failures.append("`{0}` not recognised as a .specify script run".format(line))
    for line in ("# bash .specify/scripts/bash/x.sh", "cat .specify/init-options.json"):
        if SPECIFY_SCRIPT_RE.search(line):
            failures.append("`{0}` misread as a .specify script run".format(line))
    for text in ("${{ secrets.claude-code-oauth-token }}", "${{ secrets['anthropic-api-key'] }}",
                 "${{ Secrets.Anthropic-Api-Key }}", "${{ github.token }}",
                 "${{ toJSON(github) }}", "${{ format('secrets') }}", "no secrets here",
                 "${{ steps.x.outputs.passed }}"):
        if names_candidate_credential(text):
            failures.append("`{0}` misread as a credential the decision forbids".format(text))
    for label, rx, line in (("UVX_RE", UVX_RE, "if " + "!if " * 40),
                            ("UVX_RE", UVX_RE, "; " * 2000 + "x"),
                            ("UVX_RE", UVX_RE, "$(" * 2000),
                            ("CANDIDATE_CREDENTIAL_RE", CANDIDATE_CREDENTIAL_RE,
                             "secrets [" * 2000),
                            ("CANDIDATE_CREDENTIAL_RE", CANDIDATE_CREDENTIAL_RE,
                             "steps . x . outputs . " * 2000),
                            ("SPECIFY_SCRIPT_RE", SPECIFY_SCRIPT_RE,
                             " x/.specify/scripts/" * 400)):
        if not finishes(rx, line):
            failures.append("{0} takes unbounded time on a long line".format(label))
    return failures


def self_test():
    failures = []
    for name, expect in FIXTURE_CASES:
        try:
            docs = load(FIXTURES, (name,))
        except Undeterminable as exc:
            got = ["job graph cannot be determined: {0}".format(exc)]
        else:
            docs = {"w.yml": docs[name]}
            got = check(docs, sites=FIXTURE_SITES, exempt={}, cf_jobs={})
        if expect is None and got:
            failures.append("fixture {0} should pass: {1}".format(name, got))
        elif expect is not None and not any(expect in p for p in got):
            failures.append("fixture {0} not caught for {1!r}: {2}".format(name, expect, got))
        else:
            print("note: fixture {0}: {1}".format(name, got[0] if got else "passes"))
    base = load(WORKFLOWS, COVERED_WORKFLOWS + CREDENTIAL_FREE_WORKFLOWS)
    shipped = check(base)
    if shipped:
        failures += ["the shipped workflows already fail: " + p for p in shipped]
    for label, mutate, expect in _mutations():
        docs = copy.deepcopy(base)
        exempt = mutate(docs)
        got = check(docs, exempt=EXEMPT_GATE_SUITE_SITES if exempt is None else exempt)
        if any(expect in p for p in got):
            print("note: mutation caught ({0}): {1}".format(
                label, next(p for p in got if expect in p)))
        else:
            failures.append("mutation {0!r} not caught for {1!r}: {2}".format(label, expect, got))
    for line in ("python3 .github/scripts/run-local-gates.py", "if ! python3 x/run-local-gates.py",
                 "if !python3 run-local-gates.py", 'cd "$d" && python3 run-local-gates.py',
                 "timeout 600 python3 run-local-gates.py", "( exec python3 -u run-local-gates.py",
                 "if ! timeout 5 python3 run-local-gates.py"):
        if not SUITE_INVOCATION_RE.search(line):
            failures.append("`{0}` not recognised as a suite invocation".format(line))
    for line in ("echo python3 run-local-gates.py", "# python3 run-local-gates.py"):
        if SUITE_INVOCATION_RE.search(line):
            failures.append("`{0}` misread as a suite invocation".format(line))
    for label, line in (("if", "if" + "  if" * 40), ("cd", "cd " + "!&&timeout && cd " * 40)):
        if not finishes(SUITE_INVOCATION_RE, line):
            failures.append("SUITE_INVOCATION_RE takes unbounded time on a long run of "
                            "`{0}` prefixes".format(label))
    for text in ("no secrets here", "${{ inputs.has-secrets }}", "${{ inputs.secrets_dir }}",
                 "${{ github.token_url }}", "${{ inputs.host == 'github' }}",
                 "${{ github.event_name }}", "${{ inputs.github }}", "${{ format('{{}}', x) }}"):
        if names_credential(text):
            failures.append("`{0}` misread as naming a credential".format(text))
    for label, pattern, line in (
            ("literal", STRING_LITERAL_RE, "'" + "''" * 2000),
            ("context", WHOLE_CONTEXT_RE, "secrets" * 2000),
            ("credential", CREDENTIAL_RE, "github [ " * 2000)):
        if not finishes(pattern, line):
            failures.append("{0} regex takes unbounded time on a long input".format(label))
    failures += guard_self_test(base)
    failures += candidate_self_test()
    for f in failures:
        print("::error::Gate 152 self-test: " + f)
    if failures:
        return 1
    print("Gate 152 self-test: {0} fixture(s) and {1} mutation(s), each caught for its own "
          "reason; {2} candidate-code mutation(s), each caught for its own reason.".format(
              len(FIXTURE_CASES), len(_mutations()), len(_candidate_mutations())))
    return 0


if __name__ == "__main__":
    sys.exit(self_test() if "--self-test" in sys.argv[1:] else run())
