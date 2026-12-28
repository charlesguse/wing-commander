#!/usr/bin/env bash
# Run the local gate suite against an untrusted head and write a verdict
# (spec 095; contracts/workspace-bundle.md, gate-verdict.schema.json).
#
# Usage: contained-gate-suite.sh SITE BUNDLE_DIR TRUSTED_SHA VERDICT_OUT [HEAD_REF]
#
# Runs in a credential-free job whose working directory is the trusted
# checkout of github.sha. The head to gate comes from one of two places:
#   - a workspace bundle in BUNDLE_DIR (the board loop's fixer and
#     review-fixup: commits this run's agent made and nobody pushed yet);
#   - HEAD_REF, a branch the trusted checkout already fetched from origin
#     (implement's cycle-start suite: the spec branch, which this run did
#     not write), when it is non-empty. BUNDLE_DIR is ignored then.
# Every byte of that head is hostile: it is checked out into a separate
# worktree directory, and the verdict writer and the suite's existence
# check come from a read-only copy and the trusted checkout, taken and read
# BEFORE it is. A missing, unverifiable or
# oversized bundle, or an unresolvable HEAD_REF, writes outcome=fail -- it
# never skips.
#
# WC_GATE_SUITE_TIMEOUT_MINUTES (whole minutes, default 50) bounds the
# suite run; a suite still running then is stopped and the verdict is fail,
# naming the budget. WC_GATE_SUITE_TIMEOUT_SECONDS, when set, overrides it
# (Gate 155 drives the timeout path in seconds).
#
# The verdict is the head's own gate suite reporting on itself: a head
# that edits run-local-gates.py can make it say anything, as it always
# could. What this job contains is the credential, not the verdict's
# honesty.
set -u

site="$1"
bundle_dir="$2"
trusted_sha="$3"
verdict_out="$4"
head_ref="${5:-}"
max_bundle_bytes=$((200 * 1024 * 1024))
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
trusted_root="$(pwd -P)"

# Copy of the pipeline's scripts, taken before the hostile head is checked
# out anywhere, and write-protected. Read-only deters but does not stop code
# running as the same user (it can chmod it back): like the verdict itself,
# what this protects is the credential-free job's own bookkeeping, not
# anything the publisher trusts -- the publisher binds the verdict to the
# head it restores.
trusted_copy="$(mktemp -d)"
mkdir "$trusted_copy/scripts"
cp "$here/../../scripts/wc_gate_verdict.py" "$here/../../scripts/wc_step_output.py" \
  "$trusted_copy/scripts/"
chmod -R a-w "$trusted_copy"
verdict_py="$trusted_copy/scripts/wc_gate_verdict.py"
# Principle VI: whether this repository has a gate suite at all is read
# from the trusted checkout (an adopter repository has none, #935), never
# from the head, which could delete it to dodge the gate.
trusted_has_suite=false
[ -f "$trusted_root/.github/scripts/run-local-gates.py" ] && trusted_has_suite=true

write_verdict() { # outcome exit_code head_sha first_failure
  python3 -I "$verdict_py" write --site "$site" --trusted-sha "$trusted_sha" \
    --head-sha "$3" --outcome "$1" --exit-code "$2" \
    --first-failure="$4" --out "$verdict_out"
}

zero_sha="0000000000000000000000000000000000000000"
# shellcheck source=gate-bundle-import.sh
. "$here/gate-bundle-import.sh"
is_sha() { wc_is_sha "$1"; }

if [ -n "$head_ref" ]; then
  head_sha="$(git rev-parse --verify --quiet "refs/remotes/origin/${head_ref}^{commit}" 2>/dev/null)"
  if ! is_sha "${head_sha:-}"; then
    write_verdict fail 1 "$zero_sha" "head ref origin/$head_ref not found in the trusted checkout"
    exit 0
  fi
else
  meta="$bundle_dir/meta.json"
  bundle="$bundle_dir/bundle.git"
  if [ ! -f "$meta" ] || [ ! -f "$bundle" ]; then
    write_verdict fail 1 "$zero_sha" "workspace bundle missing"
    exit 0
  fi
  head_sha="$(jq -r '.head_sha // empty' "$meta" 2>/dev/null)"
  base_sha="$(jq -r '.base_sha // empty' "$meta" 2>/dev/null)"
  if ! is_sha "${head_sha:-}"; then
    write_verdict fail 1 "$zero_sha" "workspace bundle metadata unreadable"
    exit 0
  fi
  size="$(wc -c < "$bundle")"
  if [ "$size" -gt "$max_bundle_bytes" ]; then
    write_verdict fail 1 "$head_sha" "workspace bundle oversized"
    exit 0
  fi
  # A thin bundle needs its prerequisite commit. The trusted checkout is
  # a full-history fetch, so it normally holds it; when it does not, try
  # the origin without credentials (a public repository is readable).
  if is_sha "${base_sha:-}" && ! git cat-file -e "${base_sha}^{commit}" 2>/dev/null; then
    git fetch --quiet --no-tags origin "$base_sha" 2>/dev/null || true
  fi
  rc=0
  fetched="$(wc_import_bundle "$bundle")" || rc=$?
  if [ "$rc" -eq 2 ]; then
    write_verdict fail 1 "$head_sha" "workspace bundle failed verification"
    exit 0
  elif [ "$rc" -ne 0 ]; then
    write_verdict fail 1 "$head_sha" "workspace bundle could not be fetched"
    exit 0
  fi
  if [ "$fetched" != "$head_sha" ]; then
    write_verdict fail 1 "$head_sha" "bundle head does not match its metadata's head_sha"
    exit 0
  fi
fi

if [ "$trusted_has_suite" != "true" ]; then
  write_verdict pass 0 "$head_sha" ""
  exit 0
fi
work="$(mktemp -d)/work"
if ! git worktree add --quiet --detach "$work" "$head_sha" 2>/dev/null; then
  write_verdict fail 1 "$head_sha" "head $head_sha could not be checked out"
  exit 0
fi
if [ ! -f "$work/.github/scripts/run-local-gates.py" ]; then
  # Removed by the head, or never there: a head cut before the trusted
  # commit gained the suite (rebase it) is not one that deleted it.
  fork="$(git merge-base "$head_sha" HEAD 2>/dev/null)"
  if [ -n "$fork" ] && ! git cat-file -e "${fork}:.github/scripts/run-local-gates.py" 2>/dev/null; then
    write_verdict fail 1 "$head_sha" "head predates the gate suite on the trusted commit -- rebase it to run the suite"
  else
    write_verdict fail 1 "$head_sha" "head removed run-local-gates.py"
  fi
  exit 0
fi
# Gate 179's analyser. wing-commander-install-zizmor puts the version the
# trusted copy pins in $RUNNER_TEMP/zizmor-bin, but the head's own Gate 179
# holds the analyser to the head's pin and fails any other version
# everywhere: a head that bumps the pin, or lags a bump on the trusted
# commit, would fail on a version it did not choose. Such a head's suite
# runs without that directory on PATH, so Gate 179 skips its scan with its
# not-installed note. The pin is read from the head's commit, never its
# worktree, where a symlink could point anywhere.
suite_path="$PATH"
zizmor_bin="${RUNNER_TEMP:-}/zizmor-bin"
if [ -n "${RUNNER_TEMP:-}" ] && [ -x "$zizmor_bin/zizmor" ]; then
  head_pin="$(git cat-file blob "${head_sha}:.github/scripts/zizmor-pin.txt" 2>/dev/null \
    | sed -n 's/^version=//p' | head -n 1 | tr -cd '0-9A-Za-z.+-')"
  installed="$("$zizmor_bin/zizmor" --version 2>/dev/null | head -n 1 | tr -cd '0-9A-Za-z.+ -')"
  if [ -z "$head_pin" ] || [ "$installed" != "zizmor $head_pin" ]; then
    suite_path=""
    IFS=: read -r -a path_dirs <<<"$PATH"
    for d in "${path_dirs[@]}"; do
      [ "$d" = "$zizmor_bin" ] || suite_path="${suite_path:+$suite_path:}$d"
    done
    echo "::notice::contained-gate-suite: the head pins zizmor '${head_pin:-nothing}', not the installed '${installed:-unrunnable}'; its suite runs without $zizmor_bin on PATH, so Gate 179 skips its scan."
  fi
fi
# 10#: a leading zero ("08") is decimal, never an octal error or "00" = off.
suite_minutes="${WC_GATE_SUITE_TIMEOUT_MINUTES:-50}"
case "$suite_minutes" in ''|*[!0-9]*) suite_minutes=50 ;; esac
suite_minutes=$((10#$suite_minutes)); [ "$suite_minutes" -gt 0 ] || suite_minutes=50
suite_seconds="${WC_GATE_SUITE_TIMEOUT_SECONDS:-$((suite_minutes * 60))}"
case "$suite_seconds" in ''|*[!0-9]*) suite_seconds=$((suite_minutes * 60)) ;; esac
suite_seconds=$((10#$suite_seconds)); [ "$suite_seconds" -gt 0 ] || suite_seconds=$((suite_minutes * 60))
# -u: a stopped suite's output is not lost in python's buffer, so the log
# and the verdict's first failure hold what ran before the stop.
# -k, not --kill-after: BusyBox's timeout takes no long options. A timeout
# that refuses even this (an old BusyBox) leaves the suite unbounded rather
# than failing every run before it starts.
bound=()
timeout -k 1 5 true >/dev/null 2>&1 && bound=(timeout -k 60 "$suite_seconds")
[ "${#bound[@]}" -gt 0 ] || echo "::warning::contained-gate-suite: timeout is missing or refuses -k; the suite runs with no time budget of its own"
log="$(mktemp)"
started=$SECONDS
(cd "$work" && PATH="$suite_path" ${bound[@]+"${bound[@]}"} python3 -u .github/scripts/run-local-gates.py) >"$log" 2>&1
rc=$?
elapsed=$((SECONDS - started))
cat "$log"
if [ "$rc" -eq 0 ]; then
  write_verdict pass 0 "$head_sha" ""
elif [ "${#bound[@]}" -gt 0 ] && [ "$elapsed" -ge "$suite_seconds" ] \
     && { [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ] || [ "$rc" -eq 143 ]; }; then
  # 143: BusyBox's timeout reports the TERM it sent, not 124.
  first="$(grep -m1 -E '^(FAIL|ERROR)\b' "$log" | cut -c1-400)"
  # The retry leg's budget is its own (spec 145 FR-008): its reason names
  # the leg, the minutes and the timeout, so it never reads as a skip.
  if [ "$site" = "implement-retry" ]; then
    stop_reason="retry-leg suite exceeded its ${suite_minutes}-minute budget (timeout)"
  else
    stop_reason="gate suite did not finish within its time budget (${suite_seconds}s)"
  fi
  write_verdict fail "$rc" "$head_sha" "${stop_reason}; stopped${first:+; first failure before the stop: $first}"
else
  first="$(grep -m1 -E '^(FAIL|ERROR)\b' "$log" | cut -c1-500)"
  write_verdict fail "$rc" "$head_sha" "${first:-gate suite exited $rc}"
fi
exit 0
