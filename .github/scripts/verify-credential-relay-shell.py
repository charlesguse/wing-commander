#!/usr/bin/env python3
"""Gate 69 - behavioral proof for the credential relay's two shell mechanisms.

WHY THIS EXISTS
---------------
spec 052 (User Story 1's own "STOP and VALIDATE" step, quickstart.md
section 4): the credential relay (research.md D1) and the post-agent
remote refresh (research.md D2) are both plain shell, so their correctness
is a runtime fact, not a structural one -- exactly the class of thing
Gate 68 (verify-post-agent-credential-refresh.py, a static structural
check) deliberately does not exercise. This drives the SHIPPED `run:` text
of both mechanisms directly, the same way `verify-plan-tasks-cost-line.py`
and `verify-finalize-refresh.py` already do for their own subjects.

This gate exists because the mechanism it drives was WRONG the first time
it shipped, and a purely structural check would not have caught it: an
earlier version of the post-agent remote-refresh step only rewrote the
remote URL, and this feature's own T046 code review found that
`actions/checkout@v5` (default `persist-credentials: true`, unchanged by
this feature) authenticates via a local `http.https://github.com/
.extraheader` git config entry, not via any credential embedded in the
remote URL -- so a bare `git remote set-url` left every subsequent `git
fetch`/`push` authenticating with the OLD, possibly-expired extraheader,
silently reproducing the exact 401 this feature exists to eliminate. This
gate's second check reproduces that exact scenario (a stale extraheader
already configured, mirroring what actions/checkout leaves behind) and
asserts the shipped step clears it. actions/checkout v6 moved that header
out of .git/config into a $RUNNER_TEMP/git-credentials-<uuid>.config file
that .git/config includes through `includeIf.gitdir:` entries (host,
container and worktree paths), so the check plants both layouts and asks
git for the EFFECTIVE value, includes followed (code review of #1397: the
v5-only clear went green here while the v7 header survived).

WHAT THIS CHECKS
----------------
1. The relay step inside `wing-commander-context` (`.github/actions/
   wing-commander-context/action.yml`), run twice with different TOKEN
   values against the same simulated $GITHUB_ENV file: the file's LAST
   WC_BOT_TOKEN= line must carry the SECOND value (research.md D1 -- later
   $GITHUB_ENV writes win for every subsequent step in the job).
2. `wing-commander-refresh-remote`'s own "Refresh authenticated spec-branch
   remote (post-agent)" step, run inside a real git repository whose
   `origin` remote already carries BOTH a stale credential embedded in its
   URL AND a stale `http.https://github.com/.extraheader` config entry
   (research.md D2's corrected mechanism) AND, as actions/checkout v6+
   writes it, a stale extraheader in an includeIf'd credentials file:
   afterward, the remote URL carries the fresh token, no extraheader is
   in effect (not merely shadowed), no includeIf of any gitdir (host,
   worktree, container) still points at a credentials file, the
   $RUNNER_TEMP credentials file is deleted (checkout's post step finds it
   only through those includes) while one outside $RUNNER_TEMP is kept,
   an unrelated includeIf survives, and
   an untracked file present before the step ran is
   untouched (research.md D2's "cannot discard a commit or a staged
   change" claim, proven rather than merely asserted).

Every one of the 11 post-agent call sites across the 8 sweep-stage
workflows now calls the ONE shared composite below (CLAUDE.md's
single-home rule; Gate 68 check 5 enforces the call exists at every site)
-- driving the composite's own copy of the step exercises all of them, by
construction rather than by an unenforced claim of byte-identity
(maintainer review of PR #407: an earlier version of this docstring
claimed Gate 68 already enforced byte-identity across 8 pasted copies; it
did not).

Self-test (--self-test): runs both checks clean against the real shipped
scripts, then reintroduces the two regressions this gate exists to catch
and asserts each one fails its check -- check 1 against a relay script
where an already-set WC_BOT_TOKEN short-circuits the write (the FIRST
mint sticks instead of the LAST), and check 2 against the pre-T046
remote-refresh form (`git remote set-url` alone, the extraheader-clearing
line removed) that this feature's own T046 code review found shipped as
a no-op (FR-023, tasks.md T048) -- and against the v5-only form (the
local extraheader cleared, the v6+ includeIf entries left in place), the
sweep narrowed to wildcard-free keys (worktree includes left), and the
$RUNNER_TEMP credentials file kept.

Usage: python3 .github/scripts/verify-credential-relay-shell.py [--self-test]
Requires: bash, git (both present on ubuntu-latest runners).
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_shell_harness import (find_step, resolve_bash, run_step,  # noqa: E402
                              step_shell, use_utf8_stdout)

COMPOSITE = ".github/actions/wing-commander-context/action.yml"
RELAY_STEP = "Relay bot token to the job environment"

REFRESH_COMPOSITE = ".github/actions/wing-commander-refresh-remote/action.yml"
REFRESH_STEP = "Refresh authenticated spec-branch remote (post-agent)"

REPO = "acme/widgets"
EXTRAHEADER_KEY = "http.https://github.com/.extraheader"

BASH = None


def relay_script():
    return str(find_step(COMPOSITE, RELAY_STEP)["run"])


def refresh_script():
    return str(find_step(REFRESH_COMPOSITE, REFRESH_STEP)["run"])


def check_relay_env_precedence(root, script=None):
    """Check 1: two mints into the same $GITHUB_ENV, the second wins."""
    if script is None:
        script = relay_script()
    workdir = tempfile.mkdtemp(dir=root)
    env_file = os.path.join(workdir, "github_env")
    open(env_file, "w").close()
    runner_temp = os.path.join(workdir, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)

    failures = []
    for token in ("first-token", "second-token"):
        rc, out, _, _ = run_step(
            BASH, script, workdir,
            {"TOKEN": token, "GITHUB_ENV": env_file}, runner_temp,
            # the self-test's drifted copies are too short to trace back
            shell=step_shell(COMPOSITE, RELAY_STEP))
        if rc != 0:
            failures.append(
                f"the relay step exited {rc} minting {token!r}:\n{out}")

    if failures:
        return failures

    with open(env_file, encoding="utf-8") as f:
        wc_lines = [l for l in f.read().splitlines()
                    if l.startswith("WC_BOT_TOKEN=")]
    if not wc_lines or wc_lines[-1] != "WC_BOT_TOKEN=second-token":
        failures.append(
            f"$GITHUB_ENV's WC_BOT_TOKEN lines after two mints: "
            f"{wc_lines!r} -- expected the LAST one to read "
            f"'WC_BOT_TOKEN=second-token' (research.md D1: later "
            f"$GITHUB_ENV writes win for every subsequent step in the job)")
    return failures


def _run_git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True,
                    capture_output=True, text=True)


def check_remote_refresh_clears_stale_extraheader(root, script=None):
    """Check 2: the refresh step beats a stale actions/checkout extraheader
    without touching the working tree."""
    if script is None:
        script = refresh_script()
    script = script.replace("${{ github.repository }}", REPO)

    workdir = tempfile.mkdtemp(dir=root)
    repo = os.path.join(workdir, "repo")
    os.makedirs(repo)
    _run_git(repo, "init", "-q")
    _run_git(repo, "config", "user.email", "harness@example.invalid")
    _run_git(repo, "config", "user.name", "harness")
    _run_git(repo, "remote", "add", "origin",
              f"https://x-access-token:STALE-TOKEN@github.com/{REPO}.git")
    # Mirrors what actions/checkout@v5 actually leaves behind (default
    # persist-credentials: true) -- a local extraheader, not a URL-embedded
    # credential, is what git's http transport authenticates with.
    _run_git(repo, "config", "--local", EXTRAHEADER_KEY,
              "AUTHORIZATION: basic U1RBTEUtQkFTRTY0Cg==")
    # And what actions/checkout v6+ leaves behind instead: the header in a
    # $RUNNER_TEMP/git-credentials-<uuid>.config file, pulled in by
    # includeIf.gitdir entries for the host gitdir, its worktrees and the
    # container's /github/workspace path (src/git-auth-helper.ts).
    runner_temp = os.path.join(workdir, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    creds = os.path.join(runner_temp,
                         "git-credentials-0b5e1f3c-harness.config")
    subprocess.run(["git", "config", "--file", creds, EXTRAHEADER_KEY,
                    "AUTHORIZATION: basic U1RBTEUtVjctSU5DTFVERQ=="],
                   check=True, capture_output=True, text=True)
    gitdir = os.path.join(os.path.realpath(repo), ".git").replace("\\", "/")
    for key, value in (
            (f"includeIf.gitdir:{gitdir}.path", creds),
            (f"includeIf.gitdir:{gitdir}/worktrees/*.path", creds),
            ("includeIf.gitdir:/github/workspace/repo/.git.path",
             "/github/runner_temp/" + os.path.basename(creds))):
        _run_git(repo, "config", "--local", key, value)
    # A credentials file outside $RUNNER_TEMP: its include goes, the file
    # stays (checkout's own post step deletes only under $RUNNER_TEMP).
    outside_dir = os.path.join(workdir, "outside")
    os.makedirs(outside_dir, exist_ok=True)
    outside = os.path.join(outside_dir,
                           "git-credentials-1c2d3e4f-harness.config")
    subprocess.run(["git", "config", "--file", outside, "harness.outside",
                    "yes"], check=True, capture_output=True, text=True)
    _run_git(repo, "config", "--local",
             "includeIf.gitdir:/elsewhere/repo/.git.path", outside)
    unrelated = os.path.join(workdir, "unrelated.config")
    subprocess.run(["git", "config", "--file", unrelated, "harness.kept",
                    "yes"], check=True, capture_output=True, text=True)
    _run_git(repo, "config", "--local",
             f"includeIf.gitdir:{os.path.dirname(gitdir)}/.path", unrelated)
    untracked = os.path.join(repo, "untracked.txt")
    with open(untracked, "w", encoding="utf-8") as f:
        f.write("uncommitted work the refresh step must not touch\n")

    # TOKEN, not WC_BOT_TOKEN -- the composite receives the token as its own
    # `inputs.token`, relayed to this step's env as TOKEN (action.yml), not
    # as the job-scoped env var the workflow-level call site reads from.
    rc, out, _, _ = run_step(
        BASH, script, repo, {"TOKEN": "fresh-token"}, runner_temp,
        shell=step_shell(REFRESH_COMPOSITE, REFRESH_STEP))

    failures = []
    if rc != 0:
        failures.append(f"the refresh step exited {rc}:\n{out}")

    url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo,
                         capture_output=True, text=True).stdout.strip()
    if "fresh-token" not in url:
        failures.append(
            f"origin's remote URL after the refresh step does not carry "
            f"the fresh token: {url!r}")

    # The EFFECTIVE value, includes followed (no --local), with the
    # machine's own global/system config kept out of the reading.
    probe_env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1",
                     GIT_CONFIG_GLOBAL=os.devnull)
    header_check = subprocess.run(
        ["git", "config", "--get-all", EXTRAHEADER_KEY], cwd=repo,
        capture_output=True, text=True, env=probe_env)
    if header_check.returncode == 0:
        failures.append(
            f"the stale {EXTRAHEADER_KEY} survived the refresh step "
            f"({header_check.stdout.strip()!r}) -- actions/checkout's "
            f"extraheader takes precedence over a URL-embedded credential "
            f"for git's http auth, so this stale header would still "
            f"authenticate every subsequent git operation with the OLD "
            f"token regardless of the remote URL refresh (research.md D2's "
            f"correction)")

    # Every credentials include is gone, not only the one this harness's
    # gitdir happens to match: the container (/github/workspace) and
    # worktree keys never apply here, so the effective read above cannot
    # see them (code review of #1397, pass 2).
    left = subprocess.run(
        ["git", "config", "--local", "-z", "--get-regexp",
         r"^includeif\..*\.path$"], cwd=repo, capture_output=True,
        text=True).stdout
    stale = [e.split("\n", 1)[0] for e in left.split("\0")
             if "\n" in e and "/git-credentials-" in e.split("\n", 1)[1]]
    if stale:
        failures.append(
            "the refresh step left includeIf entries pointing at an "
            "actions/checkout git-credentials-*.config file: "
            + ", ".join(stale))

    if os.path.exists(creds):
        failures.append(
            "the refresh step removed the includes but left the "
            "$RUNNER_TEMP git-credentials-*.config file behind -- "
            "actions/checkout's post step finds that file only through "
            "those includes, so nothing else deletes it")
    if not os.path.isfile(outside):
        failures.append(
            "the refresh step deleted a git-credentials-*.config file "
            "outside $RUNNER_TEMP")

    kept = subprocess.run(
        ["git", "config", "--get", "harness.kept"], cwd=repo,
        capture_output=True, text=True, env=probe_env)
    if kept.stdout.strip() != "yes":
        failures.append(
            "the refresh step removed an includeIf that does not point at "
            "an actions/checkout git-credentials-*.config file")

    if not os.path.isfile(untracked):
        failures.append(
            "the refresh step touched the working tree -- the untracked "
            "file placed before it ran is gone")
    else:
        with open(untracked, encoding="utf-8") as f:
            if "uncommitted work" not in f.read():
                failures.append(
                    "the refresh step modified the untracked file's "
                    "contents")

    return failures


def mut_relay_first_write_wins():
    """Regression: skip the $GITHUB_ENV write once WC_BOT_TOKEN is already
    set, so the FIRST mint sticks for the rest of the job instead of the
    LAST (the exact inversion of research.md D1)."""
    script = relay_script()
    mutated = script.replace(
        'echo "WC_BOT_TOKEN=$TOKEN" >> "$GITHUB_ENV"',
        'grep -q "^WC_BOT_TOKEN=" "$GITHUB_ENV" || '
        'echo "WC_BOT_TOKEN=$TOKEN" >> "$GITHUB_ENV"')
    if mutated == script:
        sys.exit("::error::Gate 69 self-test: mut_relay_first_write_wins "
                 "changed nothing -- the relay step's shipped text was "
                 "rewritten; update the mutation to match.")
    return mutated


def mut_refresh_remote_no_extraheader_clear():
    """Regression: the pre-T046 form -- `git remote set-url` alone, with
    the extraheader-clearing line removed. This is the exact bug this
    feature's own T046 code review found shipping as a silent no-op. Only
    that line goes: the includeIf loop's own unset stays, so this proves
    the check's .git/config (checkout v5) plant still matters."""
    script = refresh_script()
    mutated_lines = [line for line in script.splitlines()
                      if f'unset-all "{EXTRAHEADER_KEY}"' not in line]
    mutated = "\n".join(mutated_lines)
    if script.endswith("\n"):
        mutated += "\n"
    if mutated == script:
        sys.exit("::error::Gate 69 self-test: "
                 "mut_refresh_remote_no_extraheader_clear changed nothing "
                 "-- the refresh step's shipped text was rewritten; update "
                 "the mutation to match.")
    return mutated


def mut_refresh_remote_v5_only_clear():
    """Regression: the form that shipped while actions/checkout was @v5 --
    the local extraheader cleared, the v6+ includeIf'd credentials file
    left in effect (code review of #1397)."""
    script = refresh_script()
    lines = script.splitlines()
    try:
        start = next(i for i, l in enumerate(lines)
                     if l.lstrip().startswith("while ") and "read" in l)
        end = next(i for i in range(start, len(lines))
                   if "--get-regexp" in lines[i] and "includeif" in lines[i])
    except StopIteration:
        sys.exit("::error::Gate 69 self-test: "
                 "mut_refresh_remote_v5_only_clear found no includeIf loop "
                 "-- the refresh step's shipped text was rewritten; update "
                 "the mutation to match.")
    mutated = "\n".join(lines[:start] + lines[end + 1:])
    if script.endswith("\n"):
        mutated += "\n"
    return mutated


def mut_refresh_remote_host_gitdir_only():
    """Regression: the includeIf sweep narrowed to keys with no wildcard,
    so the worktree (`<gitdir>/worktrees/*`) includes survive -- invisible
    to an effective read from the main gitdir (code review of #1397,
    pass 2)."""
    script = refresh_script()
    mutated = script.replace("'^includeif\\..*\\.path$'",
                             "'^includeif\\.gitdir:[^*]*\\.path$'")
    if mutated == script:
        sys.exit("::error::Gate 69 self-test: "
                 "mut_refresh_remote_host_gitdir_only changed nothing -- "
                 "the refresh step's shipped text was rewritten; update "
                 "the mutation to match.")
    return mutated


def mut_refresh_remote_keeps_credentials_file():
    """Regression: the includes removed but the $RUNNER_TEMP credentials
    file left for a post step that can no longer find it (code review of
    #1397, pass 2)."""
    script = refresh_script()
    lines = script.splitlines()
    mutated_lines = [l for l in lines if "rm -f" not in l]
    if len(mutated_lines) == len(lines):
        sys.exit("::error::Gate 69 self-test: "
                 "mut_refresh_remote_keeps_credentials_file changed nothing "
                 "-- the refresh step's shipped text was rewritten; update "
                 "the mutation to match.")
    mutated = "\n".join(mutated_lines)
    if script.endswith("\n"):
        mutated += "\n"
    return mutated


def self_test():
    problems = []
    tmproot = tempfile.mkdtemp(prefix="verify_credential_relay_shell_selftest_")
    try:
        clean = (check_relay_env_precedence(tmproot)
                 + check_remote_refresh_clears_stale_extraheader(tmproot))
        if clean:
            problems.append(
                "the clean shipped scripts FAILED their own checks: "
                + "; ".join(clean))

        broke = check_relay_env_precedence(tmproot, mut_relay_first_write_wins())
        if not broke:
            problems.append(
                "MUTATION SURVIVED -- reintroducing 'first $GITHUB_ENV "
                "write wins instead of last' broke nothing in check 1.")
        else:
            print(f"Mutation OK -- relay first-write-wins: "
                  f"{len(broke)} assertion(s) fail.")

        broke = check_remote_refresh_clears_stale_extraheader(
            tmproot, mut_refresh_remote_no_extraheader_clear())
        if not broke:
            problems.append(
                "MUTATION SURVIVED -- reintroducing the pre-T046 "
                "remote-refresh form (no extraheader clear) broke nothing "
                "in check 2.")
        else:
            print(f"Mutation OK -- pre-T046 remote refresh (no extraheader "
                  f"clear): {len(broke)} assertion(s) fail.")

        broke = check_remote_refresh_clears_stale_extraheader(
            tmproot, mut_refresh_remote_v5_only_clear())
        if not broke:
            problems.append(
                "MUTATION SURVIVED -- the v5-only remote-refresh form (the "
                "checkout v6+ includeIf credentials left in place) broke "
                "nothing in check 2.")
        else:
            print(f"Mutation OK -- v5-only remote refresh (includeIf "
                  f"credentials kept): {len(broke)} assertion(s) fail.")

        for label, mutated in (
                ("worktree includes left (host gitdir only)",
                 mut_refresh_remote_host_gitdir_only()),
                ("$RUNNER_TEMP credentials file kept",
                 mut_refresh_remote_keeps_credentials_file())):
            broke = check_remote_refresh_clears_stale_extraheader(
                tmproot, mutated)
            if not broke:
                problems.append(f"MUTATION SURVIVED -- {label}: broke "
                                f"nothing in check 2.")
            else:
                print(f"Mutation OK -- {label}: "
                      f"{len(broke)} assertion(s) fail.")
    finally:
        import shutil
        shutil.rmtree(tmproot, ignore_errors=True)

    for p in problems:
        print(f"::error::Gate 69 self-test: {p}")
    if problems:
        return 1
    print("Gate 69 self-test: clean shipped scripts pass; each mutation fails.")
    return 0


def main():
    global BASH
    use_utf8_stdout()
    BASH = resolve_bash()

    if "--self-test" in sys.argv[1:]:
        return self_test()

    tmproot = tempfile.mkdtemp(prefix="verify_credential_relay_shell_")
    try:
        failures = (check_relay_env_precedence(tmproot)
                    + check_remote_refresh_clears_stale_extraheader(tmproot))
    finally:
        import shutil
        shutil.rmtree(tmproot, ignore_errors=True)

    for f in failures:
        print(f"::error::Gate 69: {f}")
    print(f"Gate 69: credential relay shell behavior; {len(failures)} failure(s).")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
