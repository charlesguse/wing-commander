#!/usr/bin/env bash
# Which execution modes an open auto-release:failed issue is still waiting
# on (#966) -- the one reader of the issue's record, called by
# auto-release.yml's detect ("Decide whether this run verifies"), whose
# output report's close decision consumes. Gates 52 and 64 run it against
# the bodies report's own write_failure_body and pass note actually write,
# so the writer and this reader cannot drift apart unnoticed.
#
# Input (stdin): a JSON array of strings, oldest first -- the issue body,
# then every comment the auto-release bot (github-actions[bot]) posted on
# it. Comments by anyone else are filtered out by the caller, never read
# here: only the bot's own entries are evidence.
#
# Each entry is one of:
#   - a failure report: the issue body (always), or a bot comment carrying
#     a `**Classification**:` line (report's write_failure_body, the
#     collision body, the release-failure body -- the composite comments a
#     later failure onto the open issue rather than filing a second one).
#     Its mode is the first word of its `**Mode**:` line when that word is
#     `container`, `default-runner` or `pre-stage`; anything else (no Mode
#     line, an `unknown (...)` or `not mode-specific (...)` value) is
#     `unrecorded`. `pre-stage` is a verify-e2e failure from before the
#     stages ran that fails the same way on either turn (an unset or wrong
#     variable or credential, an unreachable test repository, a failed
#     reset, scaffold or kickoff); auto-release-verdict.sh writes it
#     (bl-5d622748).
#   - a pass note: a bot comment carrying a `**Passed mode**:` line, which
#     report posts when a success clears part of the record but not all of
#     it. Its first word is `container`, `default-runner` or `none` (a
#     success that verified nothing: the quiet day whose latest tag already
#     points at HEAD).
#   - anything else (report's own closing comment, a stray bot comment):
#     ignored.
#
# The rule: a mode's failure stays outstanding until a later pass note in
# that same mode; a pre-stage failure until a later pass note in either
# mode (that pass got past the same steps, so the cause is gone), never a
# `none` one (a day that verified nothing disproves nothing still broken);
# an unrecorded failure until any later pass note, `none` included (it was
# recorded after a pass, or by a job crash or a collision no re-check can
# reproduce). The issue may close only when nothing is outstanding after
# this run's own success is applied -- report applies that last step
# itself.
#
# Output (stdout): the outstanding set, space-separated, sorted, drawn from
# `container default-runner pre-stage unrecorded` -- empty when nothing is
# outstanding. Exits non-zero (and prints nothing) on input that is not a
# JSON array of strings, so the caller can treat the record as unreadable.
#
# Invoke as `bash .github/actions/_shared/auto-release-outstanding-modes.sh
# < entries.json`, from the workspace root (see auto-release-verdict.sh for
# why auto-release.yml resolves _shared paths repo-relative).
#
# `--after-pass MODE` applies that last step instead: stdin is an
# outstanding set (this script's own output, as detect hands it to report)
# and MODE is what this run's success verified (`none` when it verified
# nothing); stdout is what is still outstanding after it. It is the same
# clear_on_pass a pass note gets below, so report's close decision and
# detect's next read of the note report posts cannot disagree. Exits
# non-zero on a word that is not a mode.
#
# `--recheck MODE` is detect's question on a day with nothing unreleased:
# stdin is an outstanding set and MODE this turn's mode; stdout is what a
# pass on this turn would clear that a day verifying nothing cannot --
# MODE's own failure and any pre-stage one -- so detect re-verifies when
# it is non-empty. It is derived from clear_on_pass, never stated twice.
# Unrecorded failures never appear in it: a quiet day already clears
# them, so they cost no end-to-end run (specs/045 FR-003).
set -euo pipefail

# The clearing rule above, in one place for every entry point.
clear_on_pass='
  def clear_on_pass($p):
    del(.unrecorded)
    | if $p == "container" or $p == "default-runner" then del(.[$p], .["pre-stage"]) else . end;
  def outstanding_set:
    [splits("[ \n]+") | select(. != "")]
    | if all(. == "container" or . == "default-runner" or . == "pre-stage" or . == "unrecorded") | not
      then error("not an outstanding set") else . end
    | (map({(.): true}) | add // {});
'

if [ "${1:-}" = "--after-pass" ]; then
  jq -Rsr --arg passed "${2:-none}" "$clear_on_pass"'
    outstanding_set | clear_on_pass($passed) | keys | join(" ")
  '
  exit
fi

if [ "${1:-}" = "--recheck" ]; then
  jq -Rsr --arg mode "${2:-}" "$clear_on_pass"'
    outstanding_set
    | (clear_on_pass("none") | keys) - (clear_on_pass($mode) | keys)
    | join(" ")
  '
  exit
fi

jq -er "$clear_on_pass"'
  def lines: gsub("\r"; "") | split("\n");
  def first_word($prefix):
    [lines[] | select(startswith($prefix)) | ltrimstr($prefix) | split(" ")[0]] | first;
  def failure_mode:
    (first_word("**Mode**: ") // "") as $m
    | if $m == "container" or $m == "default-runner" or $m == "pre-stage" then $m else "unrecorded" end;
  def is_failure_report: [lines[] | select(startswith("**Classification**: "))] | length > 0;

  if type != "array" or (map(type == "string") | all | not) then error("not an array of strings") else . end
  | to_entries
  | reduce .[] as $e ({};
      ($e.value | first_word("**Passed mode**: ")) as $passed
      | if $e.key > 0 and $passed != null then
          clear_on_pass($passed)
        elif $e.key == 0 or ($e.value | is_failure_report) then
          .[$e.value | failure_mode] = true
        else . end)
  | keys | join(" ")
'
