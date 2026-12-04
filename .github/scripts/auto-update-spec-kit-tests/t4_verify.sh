#!/usr/bin/env bash
# Scenarios 1, 3, 4, 5, 6, 7: the verify job's per-script assertion chain,
# the e2e-stage read-back, and the verify job's tiering/result combination.
#
# Determinism (US4/T029, SC-010, FR-020): every scenario below exercises
# real, unmodified `.specify/scripts/bash/*.sh` scripts against fixture
# worktrees, or the e2e-stage read-back's own deterministic logic driven
# by a plain DECIDE_OUTCOME env var — never a live claude-code-action
# call (that step itself is untestable here, exactly like evaluate-path's
# own `decide` step; only its deterministic read-back is exercised).
# Every `gh repo create`/`delete`/`list` call in this suite goes through
# `gh_stub.py`'s JSON state file (`$GH_STATE`), never a real GitHub API
# call — running this suite twice against the same inputs produces
# identical pass/fail verdicts.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

# A fixture worktree carrying real, unmodified Spec Kit scripts/templates
# (this repository's own — the harness's stand-in for "a candidate"), so
# setup-plan.sh/setup-tasks.sh run for real rather than being desk-read.
seed_worktree() { # seed_worktree <dir>
  local wt="$1"
  mkdir -p "$wt/.specify/scripts/bash" "$wt/.specify/templates"
  cp "$REPO"/.specify/scripts/bash/*.sh "$wt/.specify/scripts/bash/"
  cp "$REPO"/.specify/templates/*.md "$wt/.specify/templates/"
}

# #736: the e2e-stage read-back and the combine step write their failure
# detail to a $RUNNER_TEMP file for an artifact, never to a job output.
diag() { # diag <file> -> that file's failure-detail field ("" when absent)
  jq -r '."failure-detail" // ""' "$RUNNER_TEMP/$1" 2>/dev/null
}

echo "--- Scenario 7: tier selection (patch = lightweight only; minor/major adds e2e) ---"
# LW_OUTCOME is the lightweight STEP's own outcome, distinct from the
# verdict it published: `success` means the tier ran and reached a verdict
# (pass or fail), anything else means a step before it failed and no tier
# ever looked at the candidate. Defaulted here so every pre-existing
# scenario keeps describing a tier that actually ran.
combine() { # combine <release-type> <lw-passed> <lw-detail> <e2e-outcome> <e2e-passed> <e2e-detail> [stage-result] [stage-passed] [stage-detail] [scratch-repo] [scratch-branch] [lw-outcome]
  new_step_env
  GHA_SUBST=()
  export RELEASE_TYPE="$1" LW_PASSED="$2" LW_DETAIL="$3" E2E_OUTCOME="$4" E2E_PASSED="$5" E2E_DETAIL="$6"
  export STAGE_RESULT="${7:-success}" STAGE_PASSED="${8:-true}" STAGE_DETAIL="${9:-}" SCRATCH_REPO="${10:-}"
  export SCRATCH_BRANCH="${11:-auto-update-spec-kit/e2e-42}" LW_OUTCOME="${12:-success}"
  export STAGE_AGENT_RESULT="${STAGE_AGENT_RESULT:-}"
  export RUN_URL="https://github.com/charlesguse/wing-commander/actions/runs/424242" CANDIDATE=0.15.1
  run_step 'auto-update-spec-kit__verify__*combine*.sh' >/dev/null 2>&1
  C_TIER="$(out tier)"; C_PASSED="$(out passed)"; C_DETAIL="$(diag verify-handoff/verify-diagnostics.json)"; C_SUM="$(summary)"
}

# Scenario 8 (Edge Case, US4/T028): a patch jump never reaches e2e-stage at
# all (t7_gating.py's "e2e-stage does NOT run for a patch bump" asserts the
# job-level `if:` directly) — so no scratch repository is ever created for
# this cycle, and combine still reports the unchanged lightweight-only
# shape below, with no scratch-repo pointer appended (no SCRATCH_REPO arg).
combine patch true "" skipped "" ""
check "S7/S8 patch tier" "$C_TIER" "lightweight"
check "S7/S8 patch passed" "$C_PASSED" "true"
check_not_contains "S7/S8 patch narration names no scratch repository" "$C_DETAIL" "wc-speckit-e2e"

combine minor true "" success true ""
check "S7 minor tier" "$C_TIER" "lightweight+end-to-end"
check "S7 minor passed" "$C_PASSED" "true"

combine major true "" success true ""
check "S7 major tier" "$C_TIER" "lightweight+end-to-end"

echo "--- Scenario 6: verification failure propagates with its reason ---"
combine patch false "create-new-feature.sh --json exited non-zero: boom" skipped "" ""
check "S6 patch lightweight failure -> not passed" "$C_PASSED" "false"
check_contains "S6 reason carried forward" "$C_DETAIL" "boom"
check_contains "S6 summary marks failure" "$C_SUM" "**failed**"

combine minor true "" success false "e2e: spec.md never landed"
check "S6 minor e2e failure -> not passed" "$C_PASSED" "false"
check_contains "S6 e2e reason carried" "$C_DETAIL" "spec.md never landed"

combine minor true "" success true "" failure false "the e2e-stage agent step did not complete"
check "S6 e2e-stage gating failure -> not passed" "$C_PASSED" "false"
check_contains "S6 e2e-stage reason carried" "$C_DETAIL" "did not complete"

# Spec 136: e2e-stage's agent-result output words its failure. A refused
# pass claim is the candidate's; a pass that never reached e2e-stage is the
# runner's (PR #1514 review). Both fail the tier.
STAGE_AGENT_RESULT=refused combine minor true "" success true "" failure true ""
check "S6 refused e2e pass claim -> not passed" "$C_PASSED" "false"
check_contains "S6 refused e2e pass claim is worded as a refusal" "$C_DETAIL" "refused the e2e agent's pass claim"
STAGE_AGENT_RESULT=not-handed-off combine minor true "" success true "" failure true ""
check "S6 un-handed-off e2e pass -> not passed" "$C_PASSED" "false"
check_contains "S6 un-handed-off e2e pass is worded as infrastructure" "$C_DETAIL" "stage/infrastructure problem"
check_not_contains "S6 un-handed-off e2e pass is not called a refusal" "$C_DETAIL" "refused"
unset STAGE_AGENT_RESULT

echo "--- guard: a minor whose e2e step was skipped because lightweight failed ---"
combine minor false "lightweight blew up" skipped "" ""
check "lightweight failure still fails the combined result" "$C_PASSED" "false"
check_contains "and reports the lightweight reason" "$C_DETAIL" "lightweight blew up"

# The combine step is the sole producer of verify's passed/failure-detail
# outputs, and act posts failure-detail verbatim as the body of the
# "Verification failed" callout. Under the default `success()` condition it
# was skipped whenever ANY earlier step of the job failed — the artifact
# download, the bundle fetch, the App-token mint — so verify published
# passed='' and failure-detail='', and the lifecycle issue got a callout with
# an empty body: SC-004/FR-010 says the issue text alone must convey the
# outcome. It is now `if: always()`, and this is the arm that fires then.
echo "--- guard: verify never reached its tier at all (an earlier step failed) ---"
for lw_outcome in skipped failure; do
  combine patch "" "" skipped "" "" success true "" "" "" "$lw_outcome"
  check "LW_OUTCOME=$lw_outcome still reports a verdict" "$C_PASSED" "false"
  check "LW_OUTCOME=$lw_outcome still names the tier" "$C_TIER" "lightweight"
  check_contains "LW_OUTCOME=$lw_outcome blames the stage, not the candidate" \
    "$C_DETAIL" "not a candidate defect"
  check_contains "LW_OUTCOME=$lw_outcome points at the run" "$C_DETAIL" "/actions/runs/"
  check_contains "LW_OUTCOME=$lw_outcome summary records it" "$C_SUM" "never reached"
done

# The same arm on a minor, where the tier name differs — the maintainer is
# told which tier never ran, not just that something did not run.
combine minor "" "" skipped "" "" success true "" "" "" skipped
check "minor: never-reached arm still names the full tier" "$C_TIER" "lightweight+end-to-end"
check_contains "minor: narration names the full tier" "$C_DETAIL" "lightweight+end-to-end"

# No false positive: a tier that ran and genuinely failed must keep its own
# reason, never be overwritten by the never-reached narration.
combine patch false "create-new-feature.sh --json exited non-zero: boom" skipped "" "" success true "" "" "" success
check "a tier that ran and failed is still a candidate verdict" "$C_PASSED" "false"
check_contains "and keeps its own reason" "$C_DETAIL" "boom"
check_not_contains "and is not relabelled a stage problem" "$C_DETAIL" "never reached"

echo
echo "--- Scenario 1: healthy candidate — the per-script chain passes end to end (SC-002, SC-009) ---"
new_step_env
WT="$RUNNER_TEMP/e2e-healthy"
seed_worktree "$WT"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# Scratch spec (wing-commander e2e harness fixture)\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >"$WORK/e2e-healthy.log" 2>&1
check "S1 per-script chain passes for a healthy candidate" "$(out passed)" "true"
check "S1 setup-plan.sh wrote a non-empty plan.md" "$([ -s "$FD/plan.md" ] && echo yes || echo no)" "yes"

echo "--- Scenario 1 (e2e-stage readback): a completed stage with a real spec.md passes ---"
new_step_env
HERE="$PWD"; cd "$RUNNER_TEMP" || exit 1
mkdir -p e2e-scratch/specs/001-throwaway
printf '# Throwaway feature\n' > e2e-scratch/specs/001-throwaway/spec.md
export DECIDE_OUTCOME=healthy GITHUB_RUN_ATTEMPT=3
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-agent__*read-back-stage-result*.sh' >/dev/null 2>&1
cd "$HERE" || exit 1
check "S1 e2e-stage readback passes with a real spec.md" "$(out passed)" "true"
check "S1 a passing readback writes an empty detail" "$(diag e2e-stage-diagnostics.json)" ""
check "S1 the detail file is stamped with the run attempt" "$(jq -r .attempt "$RUNNER_TEMP/e2e-stage-diagnostics.json")" "3"
check "S1 no failure-detail step output (#736)" "$(grep -c '^failure-detail' "$GITHUB_OUTPUT")" "0"

echo
echo "--- Scenario 2: missing expected artifact fails, no fallback, single outcome (US2, FR-004, SC-002) ---"

echo "  plan-template.md missing -> setup-plan.sh writes no usable plan.md -> tier fails"
# Spec Kit <= v1.2.0's setup-plan.sh fell back to a zero-byte plan.md and
# exited 0; v1.2.1 exits non-zero and writes no plan.md. Either way there
# is no substitute content, and the tier must fail naming plan.md.
new_step_env
WT="$RUNNER_TEMP/e2e-missing-plan-template"
seed_worktree "$WT"
rm -f "$WT/.specify/templates/plan-template.md"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
(cd "$WT" && SPECIFY_FEATURE_DIRECTORY="$FD" bash .specify/scripts/bash/setup-plan.sh --json >"$WORK/setup-plan-missing-template.log" 2>&1)
sp_rc=$?
check "S2 setup-plan.sh either falls back to a zero-byte plan.md (exit 0) or refuses with none (non-zero)" \
  "$( { [ "$sp_rc" -eq 0 ] && [ -f "$FD/plan.md" ] && [ ! -s "$FD/plan.md" ]; } || { [ "$sp_rc" -ne 0 ] && [ ! -s "$FD/plan.md" ]; } && echo yes || echo "no (rc=$sp_rc)")" "yes"
rm -f "$FD/plan.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S2 tier fails with no usable plan.md" "$(out passed)" "false"
check_contains "S2 failure-detail names plan.md" "$(out failure-detail)" "plan.md"

echo "  confirm no locally-manufactured substitute exists anywhere in the extracted step's source"
STEP_SRC_FILE="$(ls "$STEPS"/auto-update-spec-kit__verify__*end-to-end*.sh | head -1)"
STEP_SRC="$(cat "$STEP_SRC_FILE")"
check_not_contains "S2 no cp-from-template fallback in source" "$STEP_SRC" "cp \"\$template\""
check_not_contains "S2 no printf-placeholder fallback in source" "$STEP_SRC" "printf '# Scratch spec"

echo "  spec-template.md missing -> create-new-feature.sh's own identical fallback -> zero-byte spec.md -> tier fails"
new_step_env
WT="$RUNNER_TEMP/e2e-missing-spec-template"
seed_worktree "$WT"
rm -f "$WT/.specify/templates/spec-template.md"
(cd "$WT" && bash .specify/scripts/bash/create-new-feature.sh --json "wing commander e2e missing spec template fixture" >"$WORK/create-new-feature-missing-template.log" 2>&1)
check "S2 create-new-feature.sh itself still exits 0 (its own fallback, not a crash)" "$?" "0"
SPEC_FILE2="$(tail -1 "$WORK/create-new-feature-missing-template.log" | jq -r '.SPEC_FILE // empty' 2>/dev/null || true)"
FD2="$(dirname "$SPEC_FILE2" 2>/dev/null || true)"
check "S2 spec.md written as zero-byte, not a substitute" "$([ -n "$SPEC_FILE2" ] && [ -f "$SPEC_FILE2" ] && [ ! -s "$SPEC_FILE2" ] && echo yes || echo no)" "yes"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD2"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S2 tier fails on the empty spec.md" "$(out passed)" "false"
check_contains "S2 failure-detail names spec.md" "$(out failure-detail)" "spec.md"

echo "  a missing-artifact failure reaches the exact same single act branch as every other deeper-tier failure (FR-005/FR-006)"
ACT_FAIL_STEPS="$(grep -c 'name: Comment verification failure on the issue' "$REPO/.github/workflows/auto-update-spec-kit.yml")"
check "only one 'Comment verification failure' step exists (no second outcome path)" "$ACT_FAIL_STEPS" "1"
ACT_LABEL_STEPS="$(grep -c 'name: Apply the failed label$' "$REPO/.github/workflows/auto-update-spec-kit.yml")"
check "only one unconditional 'Apply the failed label' step for verify failures" "$ACT_LABEL_STEPS" "1"

echo
echo "--- Scenario 3: a wrong-shape or non-zero-exit script result fails the tier, in isolation (SC-008) ---"

echo "  mutant: spec.md missing/empty (create-new-feature.sh's own silent-empty behaviour)"
new_step_env
WT="$RUNNER_TEMP/e2e-mut-spec"
seed_worktree "$WT"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
: > "$FD/spec.md"   # zero-byte, exactly what create-new-feature.sh's own fallback writes
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S3 empty spec.md fails" "$(out passed)" "false"
check_contains "S3 empty spec.md names spec.md" "$(out failure-detail)" "spec.md"

echo "  mutant: setup-plan.sh exits non-zero (its own common.sh sourced dependency broken)"
new_step_env
WT="$RUNNER_TEMP/e2e-mut-plan-exit"
seed_worktree "$WT"
printf '\nthis_command_does_not_exist_1234\n' >> "$WT/.specify/scripts/bash/common.sh"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S3 setup-plan.sh non-zero exit fails" "$(out passed)" "false"
check_contains "S3 names setup-plan.sh" "$(out failure-detail)" "setup-plan.sh"

echo "  mutant: setup-tasks.sh's TASKS_TEMPLATE field renamed (wrong JSON shape)"
new_step_env
WT="$RUNNER_TEMP/e2e-mut-tasks-shape"
seed_worktree "$WT"
sed -i 's/TASKS_TEMPLATE:\$tasks_template/TASKS_TMPL:$tasks_template/' "$WT/.specify/scripts/bash/setup-tasks.sh"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S3 setup-tasks.sh wrong-shape fails" "$(out passed)" "false"
check_contains "S3 names setup-tasks.sh" "$(out failure-detail)" "setup-tasks.sh"

echo "  mutant: setup-tasks.sh exits non-zero (tasks-template.md missing)"
new_step_env
WT="$RUNNER_TEMP/e2e-mut-tasks-exit"
seed_worktree "$WT"
rm -f "$WT/.specify/templates/tasks-template.md"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S3 setup-tasks.sh missing-template fails" "$(out passed)" "false"
check_contains "S3 names setup-tasks.sh" "$(out failure-detail)" "setup-tasks.sh"

echo
echo "--- Scenario 4: e2e-stage did not complete -> passed=false, distinct wording (FR-021) ---"
new_step_env
HERE="$PWD"; cd "$RUNNER_TEMP" || exit 1
export DECIDE_OUTCOME=failed
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-agent__*read-back-stage-result*.sh' >/dev/null 2>&1
cd "$HERE" || exit 1
check "S4 incomplete stage -> not passed" "$(out passed)" "false"
S4_DETAIL="$(diag e2e-stage-diagnostics.json)"
check_contains "S4 detail states the stage did not complete" "$S4_DETAIL" "did not complete"

echo "  (or: the agent step never reached a healthy verdict at all, simulating a timeout)"
new_step_env
HERE="$PWD"; cd "$RUNNER_TEMP" || exit 1
export DECIDE_OUTCOME=unclassifiable
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-agent__*read-back-stage-result*.sh' >/dev/null 2>&1
cd "$HERE" || exit 1
check "S4 cancelled stage -> not passed" "$(out passed)" "false"

echo
echo "--- Scenario 5: e2e-stage completes but produces no/wrong-shaped output (FR-018) ---"
new_step_env
HERE="$PWD"; cd "$RUNNER_TEMP" || exit 1
mkdir -p e2e-scratch   # no specs/*/spec.md at all
export DECIDE_OUTCOME=healthy
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-agent__*read-back-stage-result*.sh' >/dev/null 2>&1
cd "$HERE" || exit 1
check "S5 no spec.md -> not passed" "$(out passed)" "false"
S5_DETAIL="$(diag e2e-stage-diagnostics.json)"
check_contains "S5 detail names the expected non-empty spec.md" "$S5_DETAIL" "spec.md"
check "S4 vs S5 wording differ (a maintainer can tell infra from candidate defect)" "$([ "$S4_DETAIL" = "$S5_DETAIL" ] && echo same || echo different)" "different"

echo "  (and with no e2e-scratch/specs directory at all — run 31906592089)"
# The distinction from the case above is the whole point. There, e2e-scratch/
# exists and `find` merely returns nothing; here the directory it is pointed at
# does not exist, so `find` EXITS 1 — and with `pipefail` set and the runner's
# `bash -e`, the assignment aborted the step before it could write either
# output. `verify` then saw empty outputs and could say only "the job failed",
# while the real cause sat unread in the agent log. A step whose job is to
# explain a failure has to survive it, so assert the outputs exist, not just
# their values.
new_step_env
HERE="$PWD"; cd "$RUNNER_TEMP" || exit 1
export DECIDE_OUTCOME=healthy
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-agent__*read-back-stage-result*.sh' >/dev/null 2>&1
RB_RC=$?
cd "$HERE" || exit 1
check "S5 missing e2e-scratch entirely -> step still exits 0" "$RB_RC" "0"
check "S5 missing e2e-scratch -> reports rather than dies" "$(out passed)" "false"
check_contains "S5 missing e2e-scratch -> detail still written" "$(diag e2e-stage-diagnostics.json)" "spec.md"

echo "  (repeat with an empty spec.md — the agent wrote the file but left it blank)"
new_step_env
HERE="$PWD"; cd "$RUNNER_TEMP" || exit 1
mkdir -p e2e-scratch/specs/001-throwaway
: > e2e-scratch/specs/001-throwaway/spec.md
export DECIDE_OUTCOME=healthy
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-agent__*read-back-stage-result*.sh' >/dev/null 2>&1
cd "$HERE" || exit 1
check "S5 empty spec.md -> not passed" "$(out passed)" "false"

echo
echo "--- Scenario 6: missing-artifact narration carries the FR-008 hint; other failures don't (US3, FR-008/FR-009) ---"

echo "  missing-artifact failure (spec.md) carries the hint"
new_step_env
WT="$RUNNER_TEMP/e2e-hint-spec"
seed_worktree "$WT"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
: > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check_contains "S6 missing spec.md carries the FR-008 hint" "$(out failure-detail)" "FR-018"

echo "  missing-artifact failure (plan.md) carries the hint"
# A candidate whose setup-plan.sh succeeds with the documented JSON shape but
# leaves no plan.md (e.g. it reorganized its templates). Stubbed, because
# upstream's own missing-template path now exits non-zero (Spec Kit v1.2.1),
# which is the non-zero-exit branch tested below, not this one.
new_step_env
WT="$RUNNER_TEMP/e2e-hint-plan"
seed_worktree "$WT"
cat > "$WT/.specify/scripts/bash/setup-plan.sh" <<'STUB_EOF'
#!/usr/bin/env bash
d="$SPECIFY_FEATURE_DIRECTORY"
printf '{"FEATURE_SPEC":"%s/spec.md","IMPL_PLAN":"%s/plan.md","FEATURE_DIR":"%s","BRANCH":"029-scratch"}\n' "$d" "$d" "$d"
STUB_EOF
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check_contains "S6 missing plan.md carries the FR-008 hint" "$(out failure-detail)" "FR-018"

echo "  missing plan template, refused (Spec Kit v1.2.1+: non-zero exit, no plan.md) carries the hint"
# The refusal lands in the step's non-zero-exit branch, where a crash
# (below) must NOT carry the hint; the absent template is what tells them apart.
new_step_env
WT="$RUNNER_TEMP/e2e-hint-plan-refused"
seed_worktree "$WT"
rm -f "$WT/.specify/templates/plan-template.md"
cat > "$WT/.specify/scripts/bash/setup-plan.sh" <<'STUB_EOF'
#!/usr/bin/env bash
echo "ERROR: Plan template not found; no new plan.md was created." >&2
exit 1
STUB_EOF
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S6 refused missing plan template fails the tier" "$(out passed)" "false"
check_contains "S6 refused missing plan template carries the FR-008 hint" "$(out failure-detail)" "FR-018"
check_contains "S6 refused missing plan template names plan.md itself" "$(out failure-detail)" "$FD/plan.md"

echo "  missing plan template, this repository's own setup-plan.sh (either upstream shape) carries the hint"
new_step_env
WT="$RUNNER_TEMP/e2e-hint-plan-real"
seed_worktree "$WT"
rm -f "$WT/.specify/templates/plan-template.md"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S6 real missing plan template fails the tier" "$(out passed)" "false"
check_contains "S6 real missing plan template carries the FR-008 hint" "$(out failure-detail)" "FR-018"
check_contains "S6 real missing plan template names plan.md" "$(out failure-detail)" "$FD/plan.md"

echo "  base plan template absent but plan.md written, then a non-zero exit, does NOT carry the hint"
# e.g. the template moved to an override and the script died after writing
# plan.md: nothing expected is missing, so this is an ordinary crash (FR-009).
new_step_env
WT="$RUNNER_TEMP/e2e-hint-plan-written-crash"
seed_worktree "$WT"
rm -f "$WT/.specify/templates/plan-template.md"
cat > "$WT/.specify/scripts/bash/setup-plan.sh" <<'STUB_EOF'
#!/usr/bin/env bash
printf '# plan\n' > "$SPECIFY_FEATURE_DIRECTORY/plan.md"
echo "ERROR: something unrelated failed after plan.md was written" >&2
exit 1
STUB_EOF
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S6 crash after writing plan.md fails the tier" "$(out passed)" "false"
check_not_contains "S6 crash after writing plan.md has no FR-008 hint" "$(out failure-detail)" "FR-018"

echo "  missing tasks template (setup-tasks.sh refuses with a non-zero exit) carries the hint"
new_step_env
WT="$RUNNER_TEMP/e2e-hint-tasks-refused"
seed_worktree "$WT"
rm -f "$WT/.specify/templates/tasks-template.md"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S6 missing tasks template fails the tier" "$(out passed)" "false"
check_contains "S6 missing tasks template names setup-tasks.sh" "$(out failure-detail)" "setup-tasks.sh"
check_contains "S6 missing tasks template carries the FR-008 hint" "$(out failure-detail)" "FR-018"
check_contains "S6 missing tasks template names tasks-template.md" "$(out failure-detail)" "ships no tasks-template.md"

echo "  setup-tasks.sh crashing with its template present does NOT carry the hint"
new_step_env
WT="$RUNNER_TEMP/e2e-hint-tasks-crash"
seed_worktree "$WT"
cat > "$WT/.specify/scripts/bash/setup-tasks.sh" <<'STUB_EOF'
#!/usr/bin/env bash
echo "ERROR: something unrelated failed" >&2
exit 1
STUB_EOF
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check "S6 setup-tasks.sh crash fails the tier" "$(out passed)" "false"
check_contains "S6 setup-tasks.sh crash names setup-tasks.sh" "$(out failure-detail)" "setup-tasks.sh --json exited non-zero"
check_not_contains "S6 setup-tasks.sh crash has no FR-008 hint" "$(out failure-detail)" "FR-018"

echo "  a non-zero-exit failure does NOT carry the hint (FR-009: narration content only)"
new_step_env
WT="$RUNNER_TEMP/e2e-hint-exit"
seed_worktree "$WT"
printf '\nthis_command_does_not_exist_1234\n' >> "$WT/.specify/scripts/bash/common.sh"
FD="$WT/specs/029-scratch"
mkdir -p "$FD"
printf '# spec\n' > "$FD/spec.md"
GHA_SUBST=()
export WORKTREE="$WT" FEATURE_DIR="$FD"
run_step 'auto-update-spec-kit__verify__*end-to-end*.sh' >/dev/null 2>&1
check_not_contains "S6 non-zero-exit failure has no FR-008 hint" "$(out failure-detail)" "FR-018"

echo "  an e2e-stage-incomplete failure does NOT carry the hint either"
check_not_contains "S6 e2e-stage-incomplete failure has no FR-008 hint" "$S4_DETAIL" "FR-018"

echo "  every tier=lightweight+end-to-end run's narration names the scratch repository AND branch, pass or fail (SC-012)"
combine minor true "" success true "" success true "" "wing-commander/wc-speckit-e2e"
check_contains "S6 passing run names the scratch repository" "$C_DETAIL" "wing-commander/wc-speckit-e2e"
check_contains "S6 passing run names the branch that holds the evidence" "$C_DETAIL" "auto-update-spec-kit/e2e-42"
combine minor true "" success false "e2e: spec.md never landed" success true "" "wing-commander/wc-speckit-e2e"
check_contains "S6 failing run also names the scratch repository" "$C_DETAIL" "wing-commander/wc-speckit-e2e"
check_contains "S6 failing run also names the branch" "$C_DETAIL" "auto-update-spec-kit/e2e-42"
check_not_contains "S6 narration never promises a deletion this feature cannot do" "$C_DETAIL" "deleted"

echo
echo "--- Scenario 7: the pre-created scratch repository is resolved, never created or deleted (US3, FR-019/022, SC-011) ---"

echo "  the OWNER/NAME split that feeds the scratch-scoped token mint"
new_step_env
export SCRATCH_REPO="wing-commander/wc-speckit-e2e"
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-stage__*split-the-scratch-repository*.sh' >/dev/null 2>&1
check "S7 split yields the owner the token is minted against" "$(out owner)" "wing-commander"
check "S7 split yields the repository name" "$(out name)" "wc-speckit-e2e"

echo "  unconfigured: the step FAILS the stage rather than skipping the deepest check (FR-004, no second outcome path)"
new_step_env
export SCRATCH_REPO=""
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-stage__*split-the-scratch-repository*.sh' >"$WORK/split-unset.log" 2>&1
check "S7 unconfigured scratch repo fails the step" "$?" "1"
check "S7 unconfigured leaves owner unset" "$(out owner)" ""
check_contains "S7 unconfigured says the candidate is not adopted" "$(cat "$WORK/split-unset.log")" "is not adopted"
check_contains "S7 unconfigured names the variable to set" "$(cat "$WORK/split-unset.log")" "WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_SCRATCH_REPO"

# A malformed value must not reach create-github-app-token, where it fails
# with that action's own generic message against a nonsense owner.
for bad in "wing-commander/wc/extra" "wc-speckit-e2e" "wing-commander/" "/wc-speckit-e2e"; do
  new_step_env
  export SCRATCH_REPO="$bad"
  GHA_SUBST=()
  run_step 'auto-update-spec-kit__e2e-stage__*split-the-scratch-repository*.sh' >"$WORK/split-bad.log" 2>&1
  check "S7 malformed '$bad' fails the step" "$?" "1"
  check_contains "S7 malformed '$bad' says what shape is expected" "$(cat "$WORK/split-bad.log")" "OWNER/NAME"
done

echo "  configured and visible: resolves to the repo and this issue's own branch"
# specs/049-single-home-release-idioms: the mint-then-verify mechanics
# (GH_TOKEN/TOKEN_OUTCOME, and the gh repo view reachability check) moved
# into the shared scoped-app-token composite; this step now only reads
# that composite's OK/FAILURE_REASON outputs.
new_step_env
export OK=true FAILURE_REASON="" SCRATCH_REPO="wing-commander/wc-speckit-e2e" ISSUE=77
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-stage__*resolve-the-scratch-repository*.sh' >/dev/null 2>&1
check "S7 resolves the configured repository" "$(out full-name)" "wing-commander/wc-speckit-e2e"
check "S7 branch is derived from the lifecycle issue" "$(out branch)" "auto-update-spec-kit/e2e-77"

echo "  a re-dispatch for the same issue resolves identically (the branch IS the per-run isolation)"
: > "$GITHUB_OUTPUT"
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-stage__*resolve-the-scratch-repository*.sh' >/dev/null 2>&1
check "S7 re-dispatch resolves the same branch" "$(out branch)" "auto-update-spec-kit/e2e-77"

echo "  NOTHING in this stage creates or deletes a repository (the whole reason it is pre-created)"
check "S7 no repo create call was ever made" "$(grep -c 'repo create' "$GH_CALLS")" "0"
check "S7 no repo delete call was ever made" "$(grep -c 'repo delete' "$GH_CALLS")" "0"

echo
echo "  the shared scoped-app-token composite's own reachability step (specs/049-single-home-release-idioms)"
# The OK/FAILURE_REASON-driven checks above exercise auto-update-spec-kit's
# OWN "Resolve the scratch repository" step, which now trusts the composite
# rather than re-deriving reachability itself. These three cover the
# composite's own logic directly -- the coverage the review of specs/049
# flagged as lost when Scenario 7's inline GH_TOKEN/TOKEN_OUTCOME checks
# were rewritten around the composite's outputs instead of its internals.
new_step_env
export GH_TOKEN="" TOKEN_OUTCOME=failure OWNER=wing-commander REPO_NAME=wc-speckit-e2e CHECK_DEFAULT_BRANCH=false
GHA_SUBST=()
run_step 'actions__scoped-app-token__*' >/dev/null 2>&1
check "composite: failed mint -> ok=false" "$(out ok)" "false"
check "composite: failed mint -> failure-reason" "$(out failure-reason)" "token-mint-failed"
check "composite: failed mint -> empty token" "$(out token)" ""

new_step_env
export GH_TOKEN=stub TOKEN_OUTCOME=success OWNER=wing-commander REPO_NAME=wc-speckit-e2e CHECK_DEFAULT_BRANCH=false GH_STUB_FAIL="repo view"
GHA_SUBST=()
run_step 'actions__scoped-app-token__*' >/dev/null 2>&1
check "composite: mint ok but repo unreachable -> ok=false" "$(out ok)" "false"
check "composite: mint ok but repo unreachable -> failure-reason" "$(out failure-reason)" "unreachable"
unset GH_STUB_FAIL

new_step_env
export GH_TOKEN=stub TOKEN_OUTCOME=success OWNER=wing-commander REPO_NAME=wc-speckit-e2e CHECK_DEFAULT_BRANCH=true
GHA_SUBST=()
run_step 'actions__scoped-app-token__*' >/dev/null 2>&1
check "composite: success with check-default-branch -> ok=true" "$(out ok)" "true"
check "composite: success with check-default-branch -> default-branch" "$(out default-branch)" "main"
check "composite: success -> empty failure-reason" "$(out failure-reason)" ""

# Run 31679204393: the shared wing-commander-context token is scoped to the
# repository the stage runs in, so it 404s on the scratch repository however
# the App is installed. The scratch-scoped mint is continue-on-error so this
# step can name what to fix — which makes "did the mint actually succeed" a
# gate this step now owns, and an unchecked one would let the stage proceed
# with an empty token and fail later with an unrelated message.
echo "  the scratch-scoped token mint failed: fails HERE, naming the fix, not later on a git error"
# The GH_TOKEN/TOKEN_OUTCOME empty-token-despite-success-outcome distinction
# this scenario used to exercise directly now lives inside the shared
# scoped-app-token composite (its own "Confirm the target repository is
# reachable" step) -- this outer step only sees the composite's collapsed
# OK=false, FAILURE_REASON=token-mint-failed result either way.
new_step_env
export OK=false FAILURE_REASON=token-mint-failed SCRATCH_REPO="wing-commander/wc-speckit-e2e" ISSUE=88
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-stage__*resolve-the-scratch-repository*.sh' >"$WORK/resolve-nomint.log" 2>&1
check "S7 failed token mint fails the step" "$?" "1"
check "S7 failed token mint leaves full-name unset" "$(out full-name)" ""
check_contains "S7 failed token mint names the repository" "$(cat "$WORK/resolve-nomint.log")" "wing-commander/wc-speckit-e2e"
check_contains "S7 failed token mint tells the maintainer to install the App" "$(cat "$WORK/resolve-nomint.log")" "Install the App on that repository"

echo "  configured but invisible to the App token: fails, and says which of the two things to fix (T037, FR-021 edge case)"
# The gh repo view reachability check this scenario used to fail via
# GH_STUB_FAIL now runs inside the shared scoped-app-token composite; this
# step only reads its FAILURE_REASON=unreachable result.
new_step_env
export OK=false FAILURE_REASON=unreachable SCRATCH_REPO="wing-commander/wc-speckit-e2e" ISSUE=88
GHA_SUBST=()
run_step 'auto-update-spec-kit__e2e-stage__*resolve-the-scratch-repository*.sh' >"$WORK/resolve-invisible.log" 2>&1
check "S7 invisible scratch repo fails the step" "$?" "1"
check "S7 invisible leaves full-name unset" "$(out full-name)" ""
check_contains "S7 invisible names the repository" "$(cat "$WORK/resolve-invisible.log")" "wing-commander/wc-speckit-e2e"
check_contains "S7 invisible tells the maintainer to install the App" "$(cat "$WORK/resolve-invisible.log")" "install the App on it"

echo "  ...and the verify job's combine step still narrates the incomplete stage, distinguishable from a candidate-artifact failure"
combine minor true "" success true "" failure
check "S7 stage-not-run combined result is not passed" "$C_PASSED" "false"
check_contains "S7 combined detail states the stage did not complete" "$C_DETAIL" "did not complete"
check_not_contains "S7 combined detail is not candidate-artifact wording" "$C_DETAIL" "spec.md"

echo "--- #736: verify loads e2e-stage's detail from its artifact, never a job output ---"
load_stage() { # load_stage [detail [file-attempt]] -- no argument: the artifact is missing
  new_step_env
  GHA_SUBST=()
  export WANT_ATTEMPT=2
  if [ "$#" -gt 0 ]; then
    mkdir -p "$RUNNER_TEMP/e2e-stage-diagnostics"
    jq -n --arg d "$1" --arg a "${2:-2}" '{"failure-detail": $d, attempt: $a}' > "$RUNNER_TEMP/e2e-stage-diagnostics/e2e-stage-diagnostics.json"
  fi
  run_step 'auto-update-spec-kit__verify__*load-e2e-stage-diagnostics*.sh' >"$WORK/load-stage.log" 2>&1
  L_RC=$?
}
load_stage "$(printf 'expected a non-empty specs/*/spec.md\nAUTOUPDATE_EOF\nsecond line')"
check "load: step exits 0" "$L_RC" "0"
check_contains "load: multi-line detail survives, delimiter text included" "$(out failure-detail)" "second line"
check_contains "load: a body naming the old fixed delimiter cannot end the block" "$(out failure-detail)" "AUTOUPDATE_EOF"
load_stage
check "load: missing artifact still exits 0" "$L_RC" "0"
check "load: missing artifact -> empty detail" "$(out failure-detail)" ""
check_contains "load: missing artifact warns" "$(cat "$WORK/load-stage.log")" "no e2e-stage-diagnostics artifact"
load_stage "a stale detail from attempt 1" 1
check "load: a stale attempt's artifact still exits 0" "$L_RC" "0"
check "load: a stale attempt's artifact is treated as missing" "$(out failure-detail)" ""
check_contains "load: a stale attempt's artifact warns" "$(cat "$WORK/load-stage.log")" "run attempt '1', not '2'"
echo "  ...and combine synthesizes the stage message from that empty detail"
combine minor true "" success true "" success false ""
check "combine: missing stage detail still fails" "$C_PASSED" "false"
check_contains "combine: missing stage detail is synthesized" "$C_DETAIL" "did not complete"

echo "--- e2e-stage: a pass that never reached it is a hand-off failure, not a refusal (PR #1514 review) ---"
validate_agent() { # validate_agent <uploaded> <download-outcome> -> V_RC, status output
  new_step_env
  GHA_SUBST=()
  export CANDIDATE_CLAIM=true WANT_ATTEMPT=1 WANT_VERSION=0.15.1 GITHUB_RUN_ID=1001
  export UPLOADED="$1" DOWNLOAD_OUTCOME="$2"
  mkdir -p "$WORK/ws-validate/.wing-commander-pipeline/.github/scripts"
  cp "$REPO/.github/scripts/validate_candidate_result.py" "$WORK/ws-validate/.wing-commander-pipeline/.github/scripts/"
  (cd "$WORK/ws-validate" && run_step "auto-update-spec-kit__e2e-stage__*validate-the-e2e-agent-s-result*.sh") >"$WORK/validate-agent.log" 2>&1
  V_RC=$?
}
validate_agent false skipped
check "e2e-stage: an un-uploaded pass fails the tier" "$V_RC" "1"
check "e2e-stage: an un-uploaded pass is not-handed-off" "$(out status)" "not-handed-off"
check_contains "e2e-stage: and says it is not a refusal" "$(cat "$WORK/validate-agent.log")" "not a refusal of the candidate"
validate_agent true failure
check "e2e-stage: a failed download is not-handed-off" "$(out status)" "not-handed-off"
check "e2e-stage: a failed download fails the tier too (FR-007: the hand-off is not best-effort)" "$V_RC" "1"
validate_agent true success
check "e2e-stage: an uploaded pass with no valid result fails the tier" "$V_RC" "1"
check "e2e-stage: and is a refusal" "$(out status)" "refused"
unset UPLOADED DOWNLOAD_OUTCOME CANDIDATE_CLAIM WANT_ATTEMPT WANT_VERSION

report "T4 verify"
