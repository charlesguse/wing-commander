#!/usr/bin/env bash
# Scenarios 5, 6, 8, 10: the act job's three branches, executed against a real
# git repo + bare origin and the gh stub.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

mkopts() { printf '{\n  "ai": "claude",\n  "here": true,\n  "script": "sh",\n  "speckit_version": "%s"\n}\n' "$1" > .specify/init-options.json; }

build() { # build -> echoes work repo path; history 0.11.0 -> 0.12.4 -> 0.13.0
  local base; base="$(mktemp -d)"
  # Name the branch explicitly rather than inheriting init.defaultBranch —
  # the ambient default is `main` on some machines and `master` on stock git,
  # and the steps under test read refs/remotes/origin/<db> by name.
  git init -q -b main --bare "$base/origin.git"
  git clone -q "$base/origin.git" "$base/repo" 2>/dev/null
  cd "$base/repo"
  git symbolic-ref HEAD refs/heads/main
  git config user.email t@t; git config user.name t
  mkdir -p .specify .github/actions/wing-commander-preflight
  printf 'inputs:\n  x:\n    default: y\nenv:\n  SPECKIT_SUPPORTED_VERSION: "0.11.0"\n' > .github/actions/wing-commander-preflight/action.yml
  mkopts 0.11.0; git add -A; git commit -qm "init 0.11.0"
  mkopts 0.12.4; sed -i 's/0\.11\.0/0.12.4/' .github/actions/wing-commander-preflight/action.yml
  git add -A; git commit -qm "chore: bump Spec Kit to v0.12.4"
  echo x > R.md; git add -A; git commit -qm "docs: unrelated"
  mkopts 0.13.0; sed -i 's/0\.12\.4/0.13.0/' .github/actions/wing-commander-preflight/action.yml
  git add -A; git commit -qm "chore: bump Spec Kit to v0.13.0"
  git push -q origin main
  git fetch -q --no-tags origin main:refs/remotes/origin/main 2>/dev/null || true
  # Production fidelity. Every checkout in the workflow sets
  # `persist-credentials: false`, so in the runner `origin` is a plain https
  # URL with nothing behind it. Cloning from a path gave this fixture an
  # origin that accepted any push, so `git push origin` passed here for as
  # long as the suite has existed and died with exit 128 the first time act
  # ever reached a push in production (run 31910291963).
  #
  # Rewrite both URLs so the distinction is real and stays offline: the
  # App-token URL the steps must use reaches the bare repo; the credential-
  # less one they must NOT use reaches a path that does not exist. git cannot
  # be made to prompt for a password here, so an unreachable target stands in
  # for the prompt — what is under test is which URL carries the push, not
  # which fatal git prints.
  local repo="${GITHUB_REPOSITORY:-charlesguse/wing-commander}"   # as new_step_env sets it
  git remote set-url origin "https://github.com/$repo.git"
  git config "url.$base/origin.git.insteadOf" \
    "https://x-access-token:stub@github.com/$repo.git"            # every scenario exports GH_TOKEN=stub
  git config "url.$base/no-credentials-here.git.insteadOf" \
    "https://github.com/$repo.git"
  # A third rewrite, so a scenario can make an authenticated remote read FAIL
  # without leaving the machine: the preflight step builds its URL from
  # GITHUB_REPOSITORY, so exporting `o/unreachable` sends it here — to a path
  # that does not exist — instead of out to the real github.com, where a
  # public repository would answer and the assertion would test nothing.
  git config "url.$base/unreachable.git.insteadOf" \
    "https://x-access-token:stub@github.com/o/unreachable.git"

  # The same production fidelity, for the same reason, one directory over:
  # act checks the pipeline repository out to `.wing-commander-pipeline` inside
  # this working tree, and that checkout carries its own .git, so the rollback
  # commit's `git add -A` records a gitlink unless it excludes the path. This
  # fixture had no such directory, so t5 stayed green with that exclusion
  # reverted — the rollback half of the PR #201 defect was untestable here. See
  # t9_prepare.sh, which covers the version-bump half.
  git init -q -b main .wing-commander-pipeline
  (
    cd .wing-commander-pipeline
    git config user.email t@t; git config user.name t
    echo 'name: ctx' > action.yml
    # The version-bump step records its verification with the pipeline's own
    # board_item_marker.py (specs/115-board-loop-self-merge FR-013).
    mkdir -p .github/scripts
    cp "$REPO/.github/scripts/board_item_marker.py" .github/scripts/
    git add -A; git commit -qm "pipeline checkout"
  )
  cd - >/dev/null
  echo "$base/repo"
}

# Assertions read the bare repo by path: `origin` now deliberately reaches
# nothing (see build()). build() runs in a command substitution, so the path
# is derived from the working directory rather than exported out of it.
remote_refs() { # remote_refs <ref-pattern> -> match count
  git ls-remote "$PWD/../origin.git" "$1" 2>/dev/null | wc -l | tr -d ' '
}

ROLLBACK_STEP='auto-update-spec-kit__act__*rollback-health-check*.sh'
FAILURE_ISSUE_STEP='actions__wing-commander-durable-failure-issue__*'

# specs/049-single-home-release-idioms: the rollback step now only decides
# WHETHER to file/update the auto-update:failed issue (writing action/title
# outputs + the body file); the label/lookup/create-or-comment mechanics
# that used to be inline are now the shared durable-failure-issue composite,
# run as its own extracted step immediately after, in the same working
# directory, exactly as the real workflow's two `uses:` steps do. Callers
# set GHA_SUBST for the rollback step's own inputs before calling this.
run_rollback_and_file() { # run_rollback_and_file <log-suffix> -> echoes the rollback step's exit code
  run_step "$ROLLBACK_STEP" >"$WORK/act-rollback-$1.log" 2>&1
  local rc=$?
  if [ "$rc" -eq 0 ] && [ "$(out action)" = "report" ]; then
    # The composite's own `env:` block (GH_TOKEN/OPERATION/LABEL/
    # LABEL_COLOR/LABEL_DESCRIPTION/TITLE/BODY_FILE/CLOSE_COMMENT) is
    # never part of the extracted run: text -- plain exports, matching
    # every other extracted step here, not GHA_SUBST (see t8_scaffold.sh's
    # own note on this).
    export OPERATION=report LABEL=auto-update:failed LABEL_COLOR=E99695 \
      LABEL_DESCRIPTION="Spec Kit upgrade blocked or rolled back; needs maintainer attention" \
      TITLE="$(out title)" BODY_FILE="$RUNNER_TEMP/rollback-issue-body.md" \
      COMMENT_BODY_FILE="" MARKER="" STATE_SCOPE=open
    GHA_SUBST=()
    run_step "$FAILURE_ISSUE_STEP" >>"$WORK/act-rollback-$1.log" 2>&1
  fi
  echo "$rc"
}

echo "=== Scenario 8: health-check failed WITH a recoverable rollback target ==="
R="$(build)"; new_step_env; cd "$R"
printf '{"issues":{},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
# rollback-target as the FIXED lookup would produce it (the shipped one yields "")
GHA_SUBST=("steps.ctx.outputs.token=stub" "steps.defbranch.outputs.name=main")
export GH_TOKEN=stub DB=main ROLLBACK_TARGET=0.12.4 PINNED_VERSION=0.13.0 BOT_SLUG=wing-commander
export FAILURE_DETAIL="create-new-feature.sh --json exited non-zero: boom: unsupported runtime"
RB_RC="$(run_rollback_and_file s8)"
sed 's/^/      /' "$WORK/act-rollback-s8.log" | head -5
# Attribute a push failure to the push, not merely to the PR that never
# appeared: an unauthenticated push aborts the step under `bash -e` long
# before gh is reached, and every assertion below would fail without saying why.
check "S8 rollback step exit code" "$RB_RC" "0"
ST="$(cat "$GH_STATE")"
check "S8 a revert PR was opened" "$("$PY" -c "import json,os;print(len(json.load(open(os.environ['GH_STATE']))['prs']))")" "1"
PRBODY="$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(list(s['prs'].values())[0]['body'])")"
PRTITLE="$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(list(s['prs'].values())[0]['title'])")"
check_contains "S8 revert PR carries the revert self-marker" "$PRBODY" "auto-update-spec-kit: revert"
check_contains "S8 revert PR states what the health check found" "$PRBODY" "boom: unsupported runtime"
check_not_contains "S8 revert PR has NO Closes keyword (rollback must stay visible)" "$PRBODY" "Closes #"
check_contains "S8 title names both versions" "$PRTITLE" "restore v0.12.4"
check "S8 branch was pushed, via the authenticated URL" "$(remote_refs 'refs/heads/auto-update-spec-kit/revert-v0.12.4')" "1"
echo "    pushed revert branch diff:"
git --no-pager diff main auto-update-spec-kit/revert-v0.12.4 -- .specify/init-options.json | grep -E '^[-+] ' | sed 's/^/      /'
check "S8 revert restores the pin to 0.12.4" "$(MSYS_NO_PATHCONV=1 git show auto-update-spec-kit/revert-v0.12.4:.specify/init-options.json | jq -r .speckit_version)" "0.12.4"
check "S8 revert also restores the preflight constant" "$(MSYS_NO_PATHCONV=1 git show auto-update-spec-kit/revert-v0.12.4:.github/actions/wing-commander-preflight/action.yml | grep -c '0.12.4')" "1"
# The rollback half of the PR #201 defect: a bare `git add -A` sweeps act's own
# `.wing-commander-pipeline` checkout in as a gitlink, because that directory
# has its own .git and so is recorded rather than recursed into.
check "S8 the pipeline checkout is NOT in the revert commit" \
  "$(git ls-tree --name-only auto-update-spec-kit/revert-v0.12.4 -- .wing-commander-pipeline | wc -l | tr -d ' ')" "0"
check "S8 no gitlink of any kind in the revert commit" \
  "$(git ls-tree -r auto-update-spec-kit/revert-v0.12.4 | awk '$2 == "commit"' | wc -l | tr -d ' ')" "0"
ISSBODY="$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(list(s['issues'].values())[0]['body'])")"
ISSLABELS="$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(list(s['issues'].values())[0]['labels'])")"
check_contains "S8/SC-004 issue alone states which version failed" "$ISSBODY" "v0.13.0"
check_contains "S8/SC-004 issue alone states what was detected" "$ISSBODY" "boom: unsupported runtime"
check_contains "S8/SC-004 issue alone states what is proposed" "$ISSBODY" "restore v0.12.4"
check_contains "S10 issue is flagged" "$ISSLABELS" "auto-update:failed"
cd - >/dev/null

echo
echo "=== Scenario 8b: health-check failed with NO determinable rollback target ==="
R2="$(build)"; new_step_env; cd "$R2"
printf '{"issues":{},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
GHA_SUBST=("steps.ctx.outputs.token=stub" "steps.defbranch.outputs.name=main")
export GH_TOKEN=stub DB=main ROLLBACK_TARGET="" PINNED_VERSION=0.13.0 BOT_SLUG=wing-commander FAILURE_DETAIL="boom"
run_rollback_and_file s8b >/dev/null
check "S8b no PR is opened without a target" "$("$PY" -c "import json,os;print(len(json.load(open(os.environ['GH_STATE']))['prs']))")" "0"
check "S8b a flagged issue is still filed" "$("$PY" -c "import json,os;print(len(json.load(open(os.environ['GH_STATE']))['issues']))")" "1"
check "S8b nothing pushed" "$(remote_refs 'refs/heads/auto-update-spec-kit/*')" "0"
check "S8b pin left untouched on main" "$(git show main:.specify/init-options.json | jq -r .speckit_version)" "0.13.0"
cd - >/dev/null

echo
echo "=== Scenario 8c: the SAME failure twice reuses the open issue (no duplicates) ==="
R3="$(build)"; new_step_env; cd "$R3"
printf '{"issues":{},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
GHA_SUBST=("steps.ctx.outputs.token=stub" "steps.defbranch.outputs.name=main")
export GH_TOKEN=stub DB=main ROLLBACK_TARGET="" PINNED_VERSION=0.13.0 BOT_SLUG=wing-commander FAILURE_DETAIL="boom"
run_rollback_and_file s8c-1 >/dev/null
run_rollback_and_file s8c-2 >/dev/null
check "S8c still exactly one flagged issue" "$("$PY" -c "import json,os;print(len(json.load(open(os.environ['GH_STATE']))['issues']))")" "1"
check "S8c second run commented instead" "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(len(list(s['issues'].values())[0]['comments']))")" "1"
cd - >/dev/null

echo
echo "=== Scenario 5: verification passed -> version-bump PR, never merged ==="
R4="$(build)"; new_step_env; cd "$R4"
git checkout -q -B auto-update-spec-kit/v0.15.1 main
mkopts 0.15.1; git add -A; git commit -qm "chore: bump Spec Kit to v0.15.1"
git checkout -q main
printf '{"issues":{"42":{"number":42,"state":"open","body":"watching","labels":[],"comments":[]}},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
GHA_SUBST=("steps.ctx.outputs.token=stub")
# DETAIL is verify's failure detail (#736: loaded from the verify-diagnostics
# artifact, not a job output), which on the PASS path carries
# the SC-012 scratch-repository pointer the combine step appends for every
# lightweight+end-to-end run — so the PR body is where a maintainer actually
# reads it.
export GH_TOKEN=stub BRANCH="auto-update-spec-kit/v0.15.1" CANDIDATE=0.15.1 ISSUE=42 TIER="lightweight+end-to-end" DB=main \
  DETAIL="The e2e-stage scratch repository charlesguse/wing-commander-e2e-42 is retained while this issue stays open, and deleted when it closes."
run_step 'auto-update-spec-kit__act__*version-bump-pr*.sh' >"$WORK/act4.log" 2>&1
VB_RC=$?
sed 's/^/      /' "$WORK/act4.log" | head -3
# The exit code is the assertion, not the fatal's wording: the fixture makes an
# unauthenticated push fail by pointing it at nothing, so it cannot print the
# runner's "could not read Username". A check_not_contains on that text stayed
# green under the mutant and was removed rather than kept for looks.
check "S5 version-bump step exit code" "$VB_RC" "0"
PRBODY="$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(list(s['prs'].values())[0]['body'])")"
check_contains "S5 PR body has Closes #42 (US3 auto-close)" "$PRBODY" "Closes #42"
check_contains "S5 PR body carries the version-bump self-marker" "$PRBODY" "auto-update-spec-kit: version-bump"
check_contains "S5 PR body records what was verified" "$PRBODY" "lightweight+end-to-end"
check_contains "S5/SC-012 PR body names the scratch repository" "$PRBODY" "wing-commander-e2e-42"
check "S5 PR is NOT merged by the workflow" "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(list(s['prs'].values())[0]['mergedAt'])")" "None"
check "S5 no merge call was ever made" "$(grep -c 'pr merge' "$GH_CALLS")" "0"
# Bound to the commit that was verified and pushed, never to a re-read of the
# PR's head (the stub serves a different headRefOid, so a re-read fails this).
check_contains "S5/115 the PR carries a wc-bump-verification record bound to the verified commit" \
  "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(list(s['prs'].values())[0]['comments'][0]['body'])")" \
  "wc-bump-verification: {\"head_sha\": \"$(git rev-parse auto-update-spec-kit/v0.15.1)\", \"result\": \"passed\""
check "S5 issue got a comment linking the PR" "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(len(s['issues']['42']['comments']))")" "1"
check "S5 branch pushed, via the authenticated URL" "$(remote_refs 'refs/heads/auto-update-spec-kit/v0.15.1')" "1"
check "S5 default branch pin untouched (PR not merged)" "$(git show main:.specify/init-options.json | jq -r .speckit_version)" "0.13.0"
cd - >/dev/null

echo
echo "=== Scenario 5b (115): a transient failure posting the verification record is retried ==="
R4B="$(build)"; new_step_env; cd "$R4B"
git checkout -q -B auto-update-spec-kit/v0.15.1 main
mkopts 0.15.1; git add -A; git commit -qm "chore: bump Spec Kit to v0.15.1"
git checkout -q main
printf '{"issues":{"42":{"number":42,"state":"open","body":"watching","labels":[],"comments":[]}},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
GHA_SUBST=("steps.ctx.outputs.token=stub")
export GH_TOKEN=stub BRANCH="auto-update-spec-kit/v0.15.1" CANDIDATE=0.15.1 ISSUE=42 TIER="lightweight" DB=main DETAIL=""
GH_STUB_FAIL_ONCE="pr comment" run_step 'auto-update-spec-kit__act__*version-bump-pr*.sh' >"$WORK/act4b.log" 2>&1
check "S5b version-bump step exit code after one failed record post" "$?" "0"
check "S5b the PR still carries exactly one wc-bump-verification record" \
  "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(sum('wc-bump-verification' in c['body'] for c in list(s['prs'].values())[0].get('comments',[])))")" "1"
cd - >/dev/null

echo
echo "=== Scenario 5c (115): a lasting failure posting the record leaves the PR open, so the next run does not repeat it ==="
# contracts/board-merge.md "Auto-update stage change": a lasting failure fails
# the step and says the PR awaits a human merge. Closing the PR and deleting
# its branch instead made every scheduled run re-propose the candidate and hit
# the same lasting cause (a missing permission) again: open, fail, close.
R4C="$(build)"; new_step_env; cd "$R4C"
git checkout -q -B auto-update-spec-kit/v0.15.1 main
mkopts 0.15.1; git add -A; git commit -qm "chore: bump Spec Kit to v0.15.1"
git checkout -q main
printf '{"issues":{"42":{"number":42,"state":"open","body":"watching","labels":[],"comments":[]}},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
GHA_SUBST=("steps.ctx.outputs.token=stub")
export GH_TOKEN=stub BRANCH="auto-update-spec-kit/v0.15.1" CANDIDATE=0.15.1 ISSUE=42 TIER="lightweight" DB=main DETAIL=""
GH_STUB_FAIL="pr comment" run_step 'auto-update-spec-kit__act__*version-bump-pr*.sh' >"$WORK/act4c.log" 2>&1
check "S5c version-bump step fails loudly when the record never posts" "$?" "1"
check "S5c the PR is not closed" "$(grep -c 'pr close' "$GH_CALLS")" "0"
check "S5c the PR's branch is not deleted" "$(remote_refs 'refs/heads/auto-update-spec-kit/v0.15.1')" "1"
check_contains "S5c the issue says the PR awaits a human merge" \
  "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(s['issues']['42']['comments'][-1]['body'])")" \
  "awaiting a human review and merge"
: > "$GITHUB_OUTPUT"
run_step 'auto-update-spec-kit__*guard-against-an-already-open-version-bump-pr*.sh' >/dev/null 2>&1
check "S5c the next run's guard declines the candidate as already open" "$(out reason)" "already-open"
cd - >/dev/null

echo
echo "=== Scenarios 6/10: verification failed -> no PR, flagged issue stays open ==="
R5="$(build)"; new_step_env; cd "$R5"
printf '{"issues":{"42":{"number":42,"state":"open","body":"watching","labels":[],"comments":[]}},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
GHA_SUBST=("steps.ctx.outputs.token=stub" "needs.prepare.outputs.issue-number=42")
export GH_TOKEN=stub ISSUE=42
# Globs must exclude the prepare-failed twins, whose names extend these.
run_step 'auto-update-spec-kit__act__*-label-the-issue-as-failed.sh' >/dev/null 2>&1
run_step 'auto-update-spec-kit__act__*-apply-the-failed-label.sh' >/dev/null 2>&1
S="$(cat "$GH_STATE")"
check "S6 label exists" "$("$PY" -c "import json,os;print('auto-update:failed' in json.load(open(os.environ['GH_STATE']))['labels'])")" "True"
check "S10 issue carries auto-update:failed" "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print('auto-update:failed' in s['issues']['42']['labels'])")" "True"
check "S10 issue stays OPEN" "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(s['issues']['42']['state'])")" "open"
check "S6 no PR opened" "$("$PY" -c "import json,os;print(len(json.load(open(os.environ['GH_STATE']))['prs']))")" "0"
check "S6 nothing pushed to origin" "$(remote_refs 'refs/heads/auto-update-spec-kit/*')" "0"
check "S6 pin unchanged" "$(git show main:.specify/init-options.json | jq -r .speckit_version)" "0.13.0"
check "S6/S10 issue never closed" "$(grep -c 'issue close' "$GH_CALLS")" "0"
cd - >/dev/null

echo
echo "=== #157: prepare FAILED -> issue flagged and left open, nothing adopted ==="
# The silent-death path. prepare failing skipped verify, which skipped act,
# which left the lifecycle issue reading "waiting for the patch stream to
# settle" forever (SC-004/FR-010). The remediation must match the
# verification-failure arm: flag, stay open, touch nothing.
R6="$(build)"; new_step_env; cd "$R6"
printf '{"issues":{"42":{"number":42,"state":"open","body":"Waiting for the patch stream to settle","labels":[],"comments":[]}},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
GHA_SUBST=("steps.ctx.outputs.token=stub" "needs.evaluate-path.outputs.issue-number=42")
export GH_TOKEN=stub ISSUE=42 CANDIDATE=0.15.1
run_step 'auto-update-spec-kit__act__*-label-the-issue-as-failed-prepare-failed.sh' >/dev/null 2>&1
run_step 'auto-update-spec-kit__act__*-apply-the-failed-label-prepare-failed.sh' >"$WORK/act6.log" 2>&1 || echo "    (exit $?)"
check "P1 label exists" "$("$PY" -c "import json,os;print('auto-update:failed' in json.load(open(os.environ['GH_STATE']))['labels'])")" "True"
check "P1 issue carries auto-update:failed" "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print('auto-update:failed' in s['issues']['42']['labels'])")" "True"
check "P1 issue stays OPEN for the maintainer" "$("$PY" -c "import json,os;s=json.load(open(os.environ['GH_STATE']));print(s['issues']['42']['state'])")" "open"
check "P1 issue never closed" "$(grep -c 'issue close' "$GH_CALLS")" "0"
check "P1 no PR opened" "$("$PY" -c "import json,os;print(len(json.load(open(os.environ['GH_STATE']))['prs']))")" "0"
check "P1 nothing pushed to origin" "$(remote_refs 'refs/heads/auto-update-spec-kit/*')" "0"
check "P1 pin left untouched" "$(git show main:.specify/init-options.json | jq -r .speckit_version)" "0.13.0"
cd - >/dev/null

echo
echo "=== 035-auto-update-pr-guard Scenario 10: preflight meets a pre-existing branch, no open PR ==="
R7="$(build)"; new_step_env; cd "$R7"
git checkout -q -B auto-update-spec-kit/v0.15.1 main
mkopts 0.15.1; git add -A; git commit -qm "chore: bump Spec Kit to v0.15.1"
# Pushed here (fixture setup, via the authenticated URL build() wires up) so
# the branch is already on the remote BEFORE the preflight step under test
# ever runs — that step only reads, it never pushes.
git push -q "https://x-access-token:stub@github.com/${GITHUB_REPOSITORY}.git" \
  "refs/heads/auto-update-spec-kit/v0.15.1:refs/heads/auto-update-spec-kit/v0.15.1"
git checkout -q main
printf '{"issues":{},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
export GH_TOKEN=stub BRANCH="auto-update-spec-kit/v0.15.1"
run_step 'auto-update-spec-kit__act__*check-for-a-pre-existing-branch-or-pull-request*.sh' >"$WORK/preflight1.log" 2>&1
PF_RC=$?
sed 's/^/      /' "$WORK/preflight1.log" | head -5
check "S10p preflight step exit code" "$PF_RC" "0"
check "S10p blocked=true" "$(out blocked)" "true"
check_contains "S10p reason names the branch" "$(out reason)" "auto-update-spec-kit/v0.15.1"
check_contains "S10p reason states the remedy" "$(out reason)" "delete it and re-dispatch"
REASON="$(out reason)"; export REASON
run_step 'auto-update-spec-kit__act__*decline*pre-existing-branch-or-pull-request*.sh' >/dev/null 2>&1
check_contains "S10p summary names the branch and remedy" "$(summary)" "delete it and re-dispatch"
check "S10p branch not overwritten (still exactly one ref)" "$(remote_refs 'refs/heads/auto-update-spec-kit/v0.15.1')" "1"
check "S10p no PR created" "$("$PY" -c "import json,os;print(len(json.load(open(os.environ['GH_STATE']))['prs']))")" "0"
cd - >/dev/null

echo
echo "=== 035-auto-update-pr-guard Scenario 11: preflight meets a pre-existing open PR (defense-in-depth backstop) ==="
R8="$(build)"; new_step_env; cd "$R8"
git checkout -q -B auto-update-spec-kit/v0.15.1 main
mkopts 0.15.1; git add -A; git commit -qm "chore: bump Spec Kit to v0.15.1"
git push -q "https://x-access-token:stub@github.com/${GITHUB_REPOSITORY}.git" \
  "refs/heads/auto-update-spec-kit/v0.15.1:refs/heads/auto-update-spec-kit/v0.15.1"
git checkout -q main
printf '{"issues":{},"prs":{"77":{"number":77,"title":"chore: bump Spec Kit to v0.15.1","body":"<!-- wing-commander-auto-update-spec-kit: version-bump -->","url":"https://github.com/o/r/pull/77","base":"main","head":"auto-update-spec-kit/v0.15.1","mergedAt":null}},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
export GH_TOKEN=stub BRANCH="auto-update-spec-kit/v0.15.1"
run_step 'auto-update-spec-kit__act__*check-for-a-pre-existing-branch-or-pull-request*.sh' >"$WORK/preflight2.log" 2>&1
PF_RC2=$?
sed 's/^/      /' "$WORK/preflight2.log" | head -5
check "S11p preflight step exit code" "$PF_RC2" "0"
check "S11p blocked=true" "$(out blocked)" "true"
check_contains "S11p reason names the PR, not just the branch" "$(out reason)" "pr #77"
REASON="$(out reason)"; export REASON
run_step 'auto-update-spec-kit__act__*decline*pre-existing-branch-or-pull-request*.sh' >/dev/null 2>&1
check_contains "S11p summary names the PR" "$(summary)" "pr #77"
check "S11p branch not overwritten (still exactly one ref)" "$(remote_refs 'refs/heads/auto-update-spec-kit/v0.15.1')" "1"
check "S11p no new PR created (still exactly 1)" "$("$PY" -c "import json,os;print(len(json.load(open(os.environ['GH_STATE']))['prs']))")" "1"
cd - >/dev/null

echo
echo "=== 035-auto-update-pr-guard: preflight on a clear remote lets the push proceed ==="
# Without this, a step that answered "blocked" unconditionally would satisfy
# every assertion above. Nothing is pushed here, so the branch is absent and
# `git ls-remote --exit-code` exits 2 — the one code that may proceed.
R9="$(build)"; new_step_env; cd "$R9"
printf '{"issues":{},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
export GH_TOKEN=stub BRANCH="auto-update-spec-kit/v0.15.1"
run_step 'auto-update-spec-kit__act__*check-for-a-pre-existing-branch-or-pull-request*.sh' >"$WORK/preflight3.log" 2>&1
PF_RC3=$?
sed 's/^/      /' "$WORK/preflight3.log" | head -5
check "S12p preflight step exit code" "$PF_RC3" "0"
check "S12p blocked=false — nothing on the remote blocks this candidate" "$(out blocked)" "false"
cd - >/dev/null

echo
echo "=== 035-auto-update-pr-guard: the preflight lookup itself fails — decline, never fall through ==="
# The failure mode the `origin` read had: with the error discarded, "could not
# reach the remote" is indistinguishable from "no such branch", so the step
# waves the push through and overwrites the branch it exists to protect
# (FR-015). git exits 128 here, not 2, and only 2 may proceed.
R10="$(build)"; new_step_env; cd "$R10"
printf '{"issues":{},"prs":{},"labels":[],"next_issue":50,"next_pr":70,"default_branch":"main"}' > "$GH_STATE"
REAL_REPO="$GITHUB_REPOSITORY"   # build() reads this, so put it back below
export GH_TOKEN=stub BRANCH="auto-update-spec-kit/v0.15.1" GITHUB_REPOSITORY="o/unreachable"
run_step 'auto-update-spec-kit__act__*check-for-a-pre-existing-branch-or-pull-request*.sh' >"$WORK/preflight4.log" 2>&1
PF_RC4=$?
sed 's/^/      /' "$WORK/preflight4.log" | head -5
export GITHUB_REPOSITORY="$REAL_REPO"
check "S13p preflight step exit code" "$PF_RC4" "0"
check "S13p an unreadable remote blocks, it does not fall through" "$(out blocked)" "true"
check_contains "S13p reason says the lookup failed, not that a branch exists" "$(out reason)" "could not read"
check_contains "S13p reason names the branch it declined to risk" "$(out reason)" "auto-update-spec-kit/v0.15.1"
cd - >/dev/null

echo
echo "=== #736: act loads verify's detail from the verify-diagnostics artifact ==="
load_verify() { # load_verify <verify-passed> [detail [file-attempt]] -- no detail: the artifact is missing
  new_step_env
  GHA_SUBST=()
  export VERIFY_PASSED="$1" CANDIDATE_CLAIM="$1" WANT_ATTEMPT=2 WANT_VERSION=0.15.1 RUN_URL="https://github.com/charlesguse/wing-commander/actions/runs/424242"
  # verify's own report that this attempt wrote and uploaded its result,
  # and this job's download of it; LV_HANDOFF / LV_DOWNLOAD override.
  export VERIFY_HANDOFF="${LV_HANDOFF:-true}" DOWNLOAD_OUTCOME="${LV_DOWNLOAD:-success}"
  if [ "$#" -gt 1 ]; then
    local d="$RUNNER_TEMP/verify-diagnostics" oc=fail
    [ "$1" = "true" ] && oc=pass
    mkdir -p "$d"
    jq -n --arg d "$2" --arg a "${3:-2}" '{"failure-detail": $d, attempt: $a}' > "$d/verify-diagnostics.json"
    # The result envelope verify uploads beside the detail (spec 136).
    jq -n --arg run "$GITHUB_RUN_ID" --arg a "${3:-2}" --arg oc "$oc" \
      --arg sha "$(sha256sum "$d/verify-diagnostics.json" | cut -d' ' -f1)" \
      --argjson bytes "$(wc -c < "$d/verify-diagnostics.json" | tr -d ' ')" \
      '{schema: 1, kind: "verify", "run-id": $run, "run-attempt": $a, version: "0.15.1", outcome: $oc, payload: {name: "verify-diagnostics.json", sha256: $sha, bytes: $bytes}, diagnostics: ""}' \
      > "$d/candidate-result.json"
  fi
  # The step reads the validator from the pipeline checkout inside the workspace.
  mkdir -p "$WORK/ws/.wing-commander-pipeline/.github/scripts"
  cp "$REPO/.github/scripts/validate_candidate_result.py" "$WORK/ws/.wing-commander-pipeline/.github/scripts/"
  (cd "$WORK/ws" && run_step 'auto-update-spec-kit__act__*load-verify-diagnostics*.sh') >"$WORK/load-verify.log" 2>&1
  LV_RC=$?
}
load_verify false "$(printf 'e2e: spec.md never landed\nsecond line')"
check "act load: step exits 0" "$LV_RC" "0"
check_contains "act load: failure detail is carried" "$(out failure-detail)" "spec.md never landed"
check_contains "act load: multi-line detail survives" "$(out failure-detail)" "second line"
load_verify true "The e2e-stage ran in charlesguse/wing-commander-e2e-42"
check_contains "act load: the pass path keeps the scratch pointer" "$(out failure-detail)" "wing-commander-e2e-42"
load_verify false
check "act load: missing artifact still exits 0" "$LV_RC" "0"
check_contains "act load: missing artifact on a failure is never a bodyless callout" "$(out failure-detail)" "could not be loaded"
check_contains "act load: and points at the run" "$(out failure-detail)" "/actions/runs/424242"
check_contains "act load: missing artifact warns" "$(cat "$WORK/load-verify.log")" "no verify-diagnostics artifact"
load_verify true
# Spec 136, FR-003: a pass claim with no artifact is refused, so the
# candidate is not adopted and the failure arm names the reason.
check "act load: a pass claim with no artifact is not verified" "$(out verified)" "false"
check_contains "act load: a pass claim with no artifact names the refusal" "$(out failure-detail)" "reason: missing"
check_not_contains "act load: a refusal is not worded as a hand-off failure" "$(out failure-detail)" "hand-off"
# A pass whose result never reached act (verify's envelope write or upload,
# or act's download, failed) is the runner's problem, not a refusal of the
# candidate: still not verified, but worded apart (PR #1514 review).
LV_HANDOFF=false load_verify true
check "act load: a pass with a failed hand-off is not verified" "$(out verified)" "false"
check_contains "act load: a failed hand-off is worded as infrastructure" "$(out failure-detail)" "stage/infrastructure problem"
check_not_contains "act load: a failed hand-off is not called a refusal" "$(out failure-detail)" "was refused"
check_contains "act load: a failed hand-off warns" "$(cat "$WORK/load-verify.log")" "not a refusal of the candidate"
LV_DOWNLOAD=failure load_verify true
check_contains "act load: a failed download is worded as infrastructure" "$(out failure-detail)" "stage/infrastructure problem"
load_verify true "The e2e-stage ran in charlesguse/wing-commander-e2e-42"
check "act load: a pass claim with a valid envelope is verified" "$(out verified)" "true"
load_verify false "e2e: spec.md never landed"
check "act load: a failure claim is never verified" "$(out verified)" "false"
# Re-run all jobs: attempt 1 passed and uploaded the pass-path pointer,
# attempt 2 failed and its upload failed too. The stale pass text must not
# become the failure callout's body.
load_verify false "The e2e-stage ran in charlesguse/wing-commander-e2e-42 (attempt 1's pass)" 1
check "act load: a stale attempt's artifact still exits 0" "$LV_RC" "0"
check_not_contains "act load: a stale attempt's pass text is not the failure body" "$(out failure-detail)" "attempt 1's pass"
check_contains "act load: a stale attempt's artifact gets the synthesized body" "$(out failure-detail)" "could not be loaded"
check_contains "act load: a stale attempt's artifact warns" "$(cat "$WORK/load-verify.log")" "run attempt '1', not '2'"

report "T5 act"
