#!/usr/bin/env bash
# Write every key of a flat JSON object as a step output, so one job can hand
# another a set of values in an artifact and the reader's steps can use them
# as `steps.<id>.outputs.<key>`. Text a model or a person wrote travels this
# way, never as a job output -- see pr-conversation.yml's
# classify-and-announce outputs: block.
#
# Usage: load-json-outputs.sh FILE >> "$GITHUB_OUTPUT"
#
# Each value gets its own random heredoc delimiter, so a value that spans
# lines cannot close its block and write other outputs. A null reads as "".
# A key that is not a plain output name is refused, and so is a FILE that is
# missing or not one object: nothing is written then.
set -euo pipefail

file="$1"
if ! keys="$(jq -er 'if type == "object" then keys_unsorted | join("\n") else error("not an object") end' "$file")"; then
  echo "::error::load-json-outputs: $file is missing or is not a JSON object." >&2
  exit 1
fi
if ! jq -e 'keys | length > 0 and all(.[]; test("\\A[A-Za-z_][A-Za-z0-9_-]*\\z"))' "$file" > /dev/null; then
  echo "::error::load-json-outputs: $file holds a key that is not an output name." >&2
  exit 1
fi
while IFS= read -r key; do
  delim="wc-json-eof-$RANDOM$RANDOM$RANDOM$RANDOM"
  value="$(jq -r --arg k "$key" '.[$k] | if . == null then "" elif type == "string" then . else tojson end' "$file")"
  printf '%s<<%s\n%s\n%s\n' "$key" "$delim" "$value" "$delim"
done <<< "$keys"
