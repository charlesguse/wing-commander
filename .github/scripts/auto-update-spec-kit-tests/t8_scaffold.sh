#!/usr/bin/env bash
# e2e-stage's scaffold, run repeatedly against one scratch repository.
#
# The defect this reproduces (run 31905247552) only appears on the SECOND run.
# The first scaffold pushes "$BRANCH" into a scratch repository that has no
# commits yet, and GitHub adopts the first branch pushed to an empty repository
# as that repository's default. From then on `git clone` checks that branch
# out, and `git checkout --orphan "$BRANCH"` aborts with "a branch named ...
# already exists" — exit 128 under `set -e`, before the scaffold writes
# anything. So the step worked exactly once per scratch repository, and every
# later run failed at step 10 with the agent stage skipped behind it.
#
# Since the owner's decision of 2026-12-01 the scaffold is two jobs: the
# credential-free e2e-scaffold runs `specify init` and hands a bundle on, and
# e2e-stage commits that bundle's tree onto the reset branch as data and
# pushes it. Each run below drives both, the way the job graph does, and the
# agent's output the same way (e2e-agent bundles it, e2e-stage pushes it).
#
# Everything here is local: the remote is a bare repo on disk, reached by
# rewriting the https URL the reset composite builds and, for e2e-stage's
# hardened push (global config switched off), through PUSH_SERVER_URL; `uvx`
# is a stub that just lays down files the way `specify init` would.
set -uo pipefail
. "$(dirname "$0")/lib.sh"

SCAFFOLD_STEP='auto-update-spec-kit__e2e-scaffold__*-scaffold-the-candidate*'
PUSH_STEP='auto-update-spec-kit__e2e-stage__*-push-the-scaffolded-candidate*'
AGENT_BUNDLE_STEP='auto-update-spec-kit__e2e-agent__*-bundle-the-agent-s-output*'
AGENT_PUSH_STEP='auto-update-spec-kit__e2e-stage__*-push-agent-produced-spec-md*'
# specs/049-single-home-release-idioms: the detach-through-push portion the
# scaffold step used to do inline is now the shared orphan-branch-reset
# composite, run as its own extracted step immediately before $PUSH_STEP
# in the SAME working directory -- see scaffold_run() below.
RESET_STEP='actions__orphan-branch-reset__*'

# Stand up a scratch "remote" plus the environment the steps expect. Each
# call to scaffold_run below is one pipeline run against the same remote.
setup_scratch() {
  new_step_env
  GHA_SUBST=()

  export GH_TOKEN="ghs_testtoken"
  export FULL_NAME="charlesguse/wing-commander-auto-update-scratch"
  export BRANCH="auto-update-spec-kit/e2e-162"
  export CANDIDATE="0.16.4"
  export BOT_SLUG="wing-commander-bot"

  # wc_push_from_shim pushes to $PUSH_SERVER_URL/$FULL_NAME.git with global
  # config switched off, so the bare repo sits at exactly that path.
  export PUSH_SERVER_URL="file://$WORK/srv"
  export SCRATCH_BARE="$WORK/srv/$FULL_NAME.git"
  mkdir -p "$(dirname "$SCRATCH_BARE")"
  git init -q --bare "$SCRATCH_BARE"

  # The reset composite's tokenised clone/push URL and the sanitised origin
  # it resets to both reach the same bare repo.
  export HOME="$WORK/home"; mkdir -p "$HOME"
  export GIT_CONFIG_GLOBAL="$HOME/.gitconfig"
  git config --file "$GIT_CONFIG_GLOBAL" \
    "url.$SCRATCH_BARE.insteadOf" "https://x-access-token:$GH_TOKEN@github.com/$FULL_NAME.git"
  git config --file "$GIT_CONFIG_GLOBAL" --add \
    "url.$SCRATCH_BARE.insteadOf" "https://github.com/$FULL_NAME.git"

  # `uvx --from ... specify init ...` stands in for the real CLI: it writes the
  # marker file named by UVX_MARKER into the current directory, so a later run
  # can prove the previous run's tree was cleared rather than added to.
  mkdir -p "$WORK/bin"
  cat > "$WORK/bin/uvx" <<'STUB'
#!/usr/bin/env bash
mkdir -p .specify/scripts/bash
printf 'scaffolded\n' > ".specify/scripts/bash/create-new-feature.sh"
printf '%s\n' "${UVX_MARKER:-marker}" > "${UVX_MARKER:-marker}"
echo "stub specify init ok"
STUB
  chmod +x "$WORK/bin/uvx"
  PATH="$WORK/bin:$PATH"; export PATH

  RUNDIR="$WORK/runs"; mkdir -p "$RUNDIR"
}

# A job's workspace, with the pipeline's shared scripts where steps source them.
workspace() { # workspace <dir>
  rm -rf "$1"; mkdir -p "$1/.wing-commander-pipeline/.github/actions"
  cp -r "$REPO/.github/actions/_shared" "$1/.wing-commander-pipeline/.github/actions/_shared"
}

# e2e-scaffold, then e2e-stage's reset and push. HOOK_MARKER, when set,
# plants hooks in e2e-stage's scratch clone that would touch it;
# PUSH_MUTATION=<old-file>:<new-file> runs the push step mutated.
scaffold_run() { # scaffold_run <marker-file-name>  -> echoes the push step's exit code
  export UVX_MARKER="$1"
  (
    # e2e-scaffold holds no token at all.
    unset GH_TOKEN
    workspace "$RUNDIR/s"; cd "$RUNDIR/s"
    GHA_SUBST=()
    run_step "$SCAFFOLD_STEP"
  ) > "$WORK/scaffold-job-$1.log" 2>&1 || { echo "scaffold-job-failed"; return; }
  workspace "$RUNDIR/w"
  (
    cd "$RUNDIR/w"
    # specs/074-serialized-fold-dispatch: the orphan-reset idiom's own reset-
    # to-empty-orphan-branch fragment now lives one level up in
    # orphan-branch-empty-tree.sh (Gate 60), resolved via $GITHUB_ACTION_PATH
    # the same way production does -- matching wing-commander-fold-queue-
    # admit/tests/run.sh's own GITHUB_ACTION_PATH convention. Captured under
    # its own name, and BEFORE the `export REPO=` below, because the
    # composite's own `env: REPO` input (the scratch full_name) reuses the
    # bare name `REPO` that lib.sh's checkout-root variable also uses.
    export GITHUB_ACTION_PATH="$REPO/.github/actions/_shared/orphan-branch-reset"
    # The composite's own `env:` block (TOKEN/REPO/BRANCH/BOT_NAME/
    # BOT_EMAIL/WORKDIR/COMMIT_MESSAGE) is never part of the extracted
    # run: text -- it is a separate step key extract.py does not pull in
    # (the same reason every other extracted step here gets its `env:`
    # values via plain `export`, not GHA_SUBST, which only renders `${{ }}`
    # literally embedded in the run: script body).
    export TOKEN="$GH_TOKEN" REPO="$FULL_NAME" BRANCH="$BRANCH" \
      BOT_NAME="${BOT_SLUG}[bot]" BOT_EMAIL="${BOT_SLUG}[bot]@users.noreply.github.com" \
      WORKDIR="e2e-scratch" COMMIT_MESSAGE="chore: reset for a fresh end-to-end scaffold attempt"
    GHA_SUBST=()
    run_step "$RESET_STEP" || exit "$?"
    RESET_OK="$(out ok)"
    RESET_FAILURE_STAGE="$(out failure-stage)"
    export RESET_OK RESET_FAILURE_STAGE
    # What "Download the scaffold" does: e2e-scaffold's bundle, in a
    # directory of its own.
    mkdir -p "$RUNNER_TEMP/e2e-scaffold"
    cp "$RUNNER_TEMP/e2e-scaffold.bundle" "$RUNNER_TEMP/e2e-scaffold/e2e-scaffold.bundle"
    if [ -n "${HOOK_MARKER:-}" ]; then
      for t in reference-transaction pre-push post-checkout; do
        printf '#!/bin/sh\ntouch %q\n' "$HOOK_MARKER" > "e2e-scratch/.git/hooks/$t"
        chmod +x "e2e-scratch/.git/hooks/$t"
      done
    fi
    GHA_SUBST=()
    if [ -n "${PUSH_MUTATION:-}" ]; then
      run_step_mutated "$PUSH_STEP" "${PUSH_MUTATION%%:*}" "${PUSH_MUTATION#*:}"
    else
      run_step "$PUSH_STEP"
    fi
  ) > "$WORK/scaffold-$1.log" 2>&1
  echo "$?"
}

# e2e-agent's clone of the scaffold, a spec.md written into it the way the
# agent writes one (or nothing), its "Bundle the agent's output" step, then
# e2e-stage's best-effort push from the workspace scaffold_run left.
agent_run() { # agent_run <write|nothing|commitfail> -> echoes the push step's exit code
  (
    unset GH_TOKEN
    workspace "$RUNDIR/a"; cd "$RUNDIR/a"
    git clone -q "$RUNNER_TEMP/e2e-scaffold/e2e-scaffold.bundle" e2e-scratch
    if [ "$1" != nothing ]; then
      mkdir -p e2e-scratch/specs/001-smoke
      echo "A disposable smoke-test feature." > e2e-scratch/specs/001-smoke/spec.md
    fi
    if [ "$1" = commitfail ]; then
      # A commit that fails for a reason other than "nothing to commit":
      # signing demanded through a signer that always fails.
      git -C e2e-scratch config commit.gpgsign true
      git -C e2e-scratch config gpg.program false
    fi
    GHA_SUBST=()
    # The step stamps its result envelope with these (spec 136).
    export CANDIDATE=0.16.4 GITHUB_RUN_ID=1001 GITHUB_RUN_ATTEMPT=1
    run_step "$AGENT_BUNDLE_STEP"
  ) > "$WORK/agent-$1.log" 2>&1 || { echo "agent-bundle-failed"; return; }
  (
    cd "$RUNDIR/w"
    mkdir -p "$RUNNER_TEMP/e2e-agent-output"
    cp "$RUNNER_TEMP/e2e-agent-output.bundle" "$RUNNER_TEMP/e2e-agent-output/e2e-agent-output.bundle"
    GHA_SUBST=()
    run_step "$AGENT_PUSH_STEP"
  ) > "$WORK/agent-push-$1.log" 2>&1
  echo "$?"
}

remote() { git --git-dir="$SCRATCH_BARE" "$@"; }

echo "--- first scaffold into an empty scratch repository ---"
setup_scratch
rc="$(scaffold_run first)"
check "run 1 exit code" "$rc" "0"
# 2, not 1: specs/049-single-home-release-idioms split this into the
# shared orphan-branch-reset composite's own placeholder commit, then this
# step's real-content commit on top -- two commits, two pushes, per the
# composite's own contract.
check "run 1 branch commit count" "$(remote rev-list --count "$BRANCH" 2>/dev/null || echo missing)" "2"
check_contains "run 1 pushed the scaffold" \
  "$(remote ls-tree -r --name-only "$BRANCH" 2>/dev/null)" ".specify/scripts/bash/create-new-feature.sh"
check_contains "run 1 pushed its marker" \
  "$(remote ls-tree -r --name-only "$BRANCH" 2>/dev/null)" "first"
check "run 1 scaffold commit message" \
  "$(remote log -1 --format=%s "$BRANCH" 2>/dev/null)" "chore: scaffold Spec Kit v0.16.4 for e2e verification"
check "run 1 scaffold commit is the bot's, not the scaffold job's placeholder" \
  "$(remote log -1 --format='%an' "$BRANCH" 2>/dev/null)" "${BOT_SLUG}[bot]"

echo
echo "--- the agent's output reaches the scratch branch on top of the scaffold ---"
rc="$(agent_run write)"
check "agent-output push exit code" "$rc" "0"
check "agent-output push adds one commit" "$(remote rev-list --count "$BRANCH" 2>/dev/null || echo missing)" "3"
check_contains "agent-output push carries the spec.md" \
  "$(remote ls-tree -r --name-only "$BRANCH" 2>/dev/null)" "specs/001-smoke/spec.md"
check "agent-output commit message" \
  "$(remote log -1 --format=%s "$BRANCH" 2>/dev/null)" "chore: e2e-stage agent output"
check_not_contains "the best-effort push reported no failure" \
  "$(cat "$WORK/agent-push-write.log")" "best-effort push of the agent-produced spec.md failed"

echo
echo "--- GitHub adopts that branch as the empty repository's default ---"
remote symbolic-ref HEAD "refs/heads/$BRANCH"
check "scratch default branch" "$(remote symbolic-ref --short HEAD)" "$BRANCH"

echo
echo "--- second scaffold: same steps, same repository, now clones onto \$BRANCH ---"
rc="$(scaffold_run second)"
check "run 2 exit code" "$rc" "0"
check_not_contains "run 2 did not hit the branch-exists fatal" \
  "$(cat "$WORK/scaffold-second.log")" "already exists"
# Orphan, not a child of run 1: the branch is reset, never appended to.
check "run 2 branch commit count" "$(remote rev-list --count "$BRANCH" 2>/dev/null || echo missing)" "2"
check_contains "run 2 pushed its own marker" \
  "$(remote ls-tree -r --name-only "$BRANCH" 2>/dev/null)" "second"
check_not_contains "run 2 cleared run 1's tree" \
  "$(remote ls-tree -r --name-only "$BRANCH" 2>/dev/null)" "first"

echo
echo "--- an agent that wrote nothing pushes nothing ---"
rc="$(agent_run nothing)"
check "empty agent-output push exit code" "$rc" "0"
check "empty agent output adds no commit" "$(remote rev-list --count "$BRANCH" 2>/dev/null || echo missing)" "2"

echo
echo "--- an agent output whose commit fails is not bundled as the scaffold alone ---"
rc="$(agent_run commitfail)"
check "a failed agent-output commit fails the bundle step" "$rc" "agent-bundle-failed"
check "and nothing reaches the scratch branch" \
  "$(remote rev-list --count "$BRANCH" 2>/dev/null || echo missing)" "2"

echo
echo "--- third scaffold: the failure was not a one-off, so neither is the check ---"
rc="$(scaffold_run third)"
check "run 3 exit code" "$rc" "0"
check "run 3 branch commit count" "$(remote rev-list --count "$BRANCH" 2>/dev/null || echo missing)" "2"
check_contains "run 3 pushed its own marker" \
  "$(remote ls-tree -r --name-only "$BRANCH" 2>/dev/null)" "third"

echo
echo "--- e2e-stage's git runs with hooks switched off (owner decision, 2026-12-01) ---"
rc="$(HOOK_MARKER="$WORK/hook-ran" scaffold_run hardened)"
check "hardened run exit code" "$rc" "0"
check "no hook planted in the scratch clone ran" \
  "$([ -e "$WORK/hook-ran" ] && echo ran || echo none)" "none"
# The same push step with the hardening line removed: the planted hooks fire,
# so the check above is watching the thing it claims to.
MUT_OLD="$(mktemp)"; MUT_NEW="$(mktemp)"
printf '%s\n' 'wc_harden_git_env' > "$MUT_OLD"
printf '%s\n' 'true' > "$MUT_NEW"
rc="$(HOOK_MARKER="$WORK/hook-ran-mutant" PUSH_MUTATION="$MUT_OLD:$MUT_NEW" scaffold_run mutant)"
check "MUTATION: without wc_harden_git_env a planted hook runs" \
  "$([ -e "$WORK/hook-ran-mutant" ] && echo ran || echo none)" "ran"

echo
echo "--- a scratch repository whose default branch is NOT the scaffold branch ---"
# The other shape a scratch repository can have: real history on `main`, with
# the scaffold branch present but not checked out by `git clone`.
setup_scratch
seed="$WORK/seed"; git init -q "$seed"
( cd "$seed" && git config user.email t@t && git config user.name t \
  && echo pre-existing > README.md && git add -A && git commit -qm seed \
  && git branch -m main && git push -q "$SCRATCH_BARE" main \
  && git push -q "$SCRATCH_BARE" "HEAD:refs/heads/$BRANCH" ) >/dev/null 2>&1
remote symbolic-ref HEAD refs/heads/main
rc="$(scaffold_run onmain)"
check "default-main exit code" "$rc" "0"
check "default-main branch commit count" "$(remote rev-list --count "$BRANCH" 2>/dev/null || echo missing)" "2"
check_not_contains "default-main dropped the seeded tree" \
  "$(remote ls-tree -r --name-only "$BRANCH" 2>/dev/null)" "README.md"
check "default-main left main alone" "$(remote rev-list --count main 2>/dev/null || echo missing)" "1"

echo
echo "--- the agent stage's project root (run 31906592089) ---"
# `create-new-feature.sh` picks its project root with `get_repo_root`, which
# walks up from $(pwd) looking for a `.specify/` — NOT up from the script's own
# location. The e2e agent runs from the workspace root, and the consumer
# checkout there is itself a Spec Kit project, so the walk matched on its first
# step: the script wrote its spec.md into the CONSUMER checkout and switched
# that checkout's branch, while e2e-scratch/ stayed empty. The stage was
# verifying the wrong repository and could only ever fail the read-back.
#
# This runs the real pinned scripts, so it doubles as a contract check exactly
# like t3's: a future Spec Kit bump that drops SPECIFY_INIT_DIR fails here, on
# the PR that bumps it, rather than silently re-targeting the consumer.
new_step_env
NEST="$WORK/nest"
mkdir -p "$NEST"
# The outer directory is a Spec Kit project AND a git repo — the consumer.
cp -r "$REPO/.specify" "$NEST/.specify"
( cd "$NEST" && git init -q . && git add -A \
  && git -c user.email=t@t -c user.name=t commit -qm outer ) >/dev/null 2>&1
# The inner one is the scaffolded scratch clone.
mkdir -p "$NEST/e2e-scratch"
cp -r "$REPO/.specify" "$NEST/e2e-scratch/.specify"
( cd "$NEST/e2e-scratch" && git init -q . && git add -A \
  && git -c user.email=t@t -c user.name=t commit -qm inner ) >/dev/null 2>&1
# This repository tracks the .specify scripts as 100644, so a copy of them is
# not executable on Linux — whereas the scratch clone's copies come from
# `specify init`, which writes them executable, and the agent invokes the
# script directly. Restore the production mode rather than invoking through
# `bash`, so the fixture matches how the step is actually run. (Git Bash on
# Windows reports every file as executable, so this only ever bit on CI.)
chmod +x "$NEST/e2e-scratch/.specify/scripts/bash/"*.sh

# Without the override — the production failure, asserted so the fix cannot be
# dropped without this flipping.
( cd "$NEST" && env -u SPECIFY_INIT_DIR \
    e2e-scratch/.specify/scripts/bash/create-new-feature.sh --json "smoke" ) \
  >"$WORK/root-nofix.log" 2>&1
check "unset SPECIFY_INIT_DIR resolves to the CONSUMER checkout (the defect)" \
  "$([ -d "$NEST/specs" ] && echo consumer || echo scratch)" "consumer"
check "unset SPECIFY_INIT_DIR leaves the scratch clone empty" \
  "$([ -d "$NEST/e2e-scratch/specs" ] && echo written || echo empty)" "empty"

# With the override, as the workflow now sets it.
rm -rf "$NEST/specs"
( cd "$NEST" && SPECIFY_INIT_DIR="$NEST/e2e-scratch" \
    e2e-scratch/.specify/scripts/bash/create-new-feature.sh --json "smoke" ) \
  >"$WORK/root-fix.log" 2>&1
fix_rc=$?
check "SPECIFY_INIT_DIR exit code" "$fix_rc" "0"
check "SPECIFY_INIT_DIR writes into the scratch clone" \
  "$([ -d "$NEST/e2e-scratch/specs" ] && echo written || echo empty)" "written"
check "SPECIFY_INIT_DIR leaves the consumer checkout untouched" \
  "$([ -d "$NEST/specs" ] && echo touched || echo clean)" "clean"
check_contains "SPECIFY_INIT_DIR's SPEC_FILE points inside e2e-scratch" \
  "$(cat "$WORK/root-fix.log")" "/e2e-scratch/specs/"
check "the read-back's find pattern matches what the script produced" \
  "$(cd "$NEST" && find e2e-scratch/specs -mindepth 2 -maxdepth 2 -type f -name 'spec.md' | wc -l | tr -d ' ')" "1"

# A candidate that drops the override must fail LOUDLY, not fall back to the
# consumer — that is the whole reason this lever was chosen over a `cd`.
( cd "$NEST" && SPECIFY_INIT_DIR="$NEST/not-a-project" \
    e2e-scratch/.specify/scripts/bash/create-new-feature.sh --json "smoke" ) \
  >"$WORK/root-bad.log" 2>&1
bad_rc=$?
check "a bad SPECIFY_INIT_DIR exits non-zero" "$([ "$bad_rc" -ne 0 ] && echo nonzero || echo zero)" "nonzero"
check_contains "a bad SPECIFY_INIT_DIR says why" "$(cat "$WORK/root-bad.log")" "SPECIFY_INIT_DIR"

# The behaviour above is worthless if the workflow forgets to set it, so assert
# the wiring too — on the agent step specifically, not just anywhere in the file.
DECIDE_ENV="$("$PY" - "$REPO/.github/workflows/auto-update-spec-kit.yml" <<'PY'
import sys, yaml
wf = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
for step in wf["jobs"]["e2e-agent"]["steps"]:
    if step.get("id") == "decide":
        print(step.get("env", {}).get("SPECIFY_INIT_DIR", ""))
        break
PY
)"
check_contains "the agent step declares SPECIFY_INIT_DIR" "$DECIDE_ENV" "e2e-scratch"
check_contains "and it is absolute, not resolved against the agent's cwd" "$DECIDE_ENV" "steps.paths.outputs.workspace"
# The in-job path: in a container job the github.workspace expression is the
# host's path, which does not exist inside the container.
check "and it is the in-job path, not the host's github.workspace" \
  "$(printf '%s' "$DECIDE_ENV" | grep -c 'github\.workspace')" "0"


# The owner's decision (2026-12-01): the agent step runs in e2e-agent with the
# job's read-only token, never the App token, and nothing in its env names one.
AGENT_TOKENS="$("$PY" - "$REPO/.github/workflows/auto-update-spec-kit.yml" <<'PY'
import sys, yaml
wf = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
for step in wf["jobs"]["e2e-agent"]["steps"]:
    if step.get("id") == "decide":
        print(step["with"].get("github_token", ""), "GH_TOKEN" in (step.get("env") or {}))
        break
PY
)"
check "the agent step's github_token is the job's read-only token, and no GH_TOKEN" \
  "$AGENT_TOKENS" '${{ github.token }} False'

report t8_scaffold
