# shellcheck shell=bash
# The one home of how auto-update-spec-kit.yml's credentialed jobs take in
# what the upstream Spec Kit candidate produced (owner decision,
# 2026-12-01). The candidate's CLI and scripts run only in jobs that hold
# no App token, App key, scratch-repository token or id-token
# (prepare-candidate, e2e-scaffold, e2e-agent); each hands its result on
# as a git bundle whose HEAD carries the tree it produced. A credentialed
# job reads that bundle as data: it fetches objects, reads the HEAD
# commit's tree, and writes a commit of its own around that tree. It never
# checks the tree out, never runs anything from it, and never reads a
# commit message, author or ref name the bundle carries. Sourced, never
# executed:
#
#   . "$GITHUB_WORKSPACE/.wing-commander-pipeline/.github/actions/_shared/candidate-output.sh"
#   wc_harden_git_env
#   head="$(wc_candidate_import "$bundle")"
#   commit="$(wc_candidate_commit "$head" "$parent" "message")"
#
# Every git call runs under git-push-hardening.sh's environment (no hooks,
# no fsmonitor, no global or system config, no replace refs), the same one
# wing-commander-publish-stranded-commits uses, so neither the bundle nor
# anything the runner's own config would add can run code here.
_wc_candidate_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=git-push-hardening.sh
. "$_wc_candidate_here/git-push-hardening.sh"
# shellcheck source=gate-bundle-import.sh
. "$_wc_candidate_here/gate-bundle-import.sh"

# wc_candidate_import BUNDLE -- verify BUNDLE, fetch its HEAD into the
# current repository's object store, and print that commit's SHA. Prints
# an ::error:: and returns 1 when the bundle is missing, fails
# verification, or cannot be fetched.
wc_candidate_import() {
  local bundle="$1" rc=0 head
  if [ ! -f "$bundle" ]; then
    echo "::error::candidate output: no bundle at $bundle" >&2
    return 1
  fi
  head="$(wc_import_bundle "$bundle")" || rc=$?
  case "$rc" in
    0) ;;
    2) echo "::error::candidate output: the bundle failed verification -- a corrupt bundle, or a prerequisite commit this checkout does not hold" >&2
       return 1 ;;
    *) echo "::error::candidate output: fetching the bundle failed" >&2
       return 1 ;;
  esac
  if ! wc_is_sha "$head"; then
    echo "::error::candidate output: the bundle's HEAD is not a commit" >&2
    return 1
  fi
  printf '%s\n' "$head"
}

# wc_candidate_commit HEAD PARENT MESSAGE -- print a new commit whose tree
# is HEAD's tree, whose one parent is PARENT, and whose message is MESSAGE,
# authored with the identity the caller set (git config user.name/email in
# this repository, or GIT_AUTHOR_*/GIT_COMMITTER_*). Nothing is checked out
# and no hook can run: commit-tree is plumbing.
wc_candidate_commit() {
  local head="$1" parent="$2" message="$3" tree
  tree="$(git rev-parse --verify --quiet "${head}^{tree}")" || {
    echo "::error::candidate output: $head has no tree" >&2
    return 1
  }
  printf '%s\n' "$message" | git commit-tree "$tree" -p "$parent"
}

# wc_fetch_release_source VERSION DIR -- clone upstream Spec Kit's source at
# the tag vVERSION into DIR (removed first), for check_version_bump_paths.py's
# --release-dir: the release's own bytes that every changed `.specify/scripts/`
# file must match (owner decision, 2026-12-04 -- see that script's
# docstring). The credentialed job fetches it itself, never from the
# candidate's output; cloning runs nothing from it (no hooks are cloned,
# and git-push-hardening.sh's environment keeps the runner's own config
# out), and symlinks check out as plain files, which the comparison then
# refuses to match. A failed clone is retried once, after a short pause, so
# one transient github.com failure does not fail an otherwise valid bump
# (finding 2 of PR #1514's round-4 review). Prints an ::error:: and returns
# 1 when the tag cannot be fetched on either try.
wc_fetch_release_source() {
  local version="$1" dir="$2" try
  for try in 1 2; do
    rm -rf "$dir"
    if git -c core.symlinks=false clone --quiet --depth 1 --no-tags --branch "v$version" \
      https://github.com/github/spec-kit.git "$dir"; then
      return 0
    fi
    if [ "$try" = 1 ]; then
      echo "::warning::candidate output: fetching Spec Kit v$version's source failed; retrying once" >&2
      sleep 5
    fi
  done
  rm -rf "$dir"
  echo "::error::candidate output: could not fetch Spec Kit v$version's source to pin the installed Spec Kit scripts against" >&2
  return 1
}
