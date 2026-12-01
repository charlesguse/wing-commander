#!/usr/bin/env bash
# install-zizmor.sh -- the one home of the zizmor install (Gate 194).
# wing-commander-install-zizmor calls it with the pin beside the composite
# (the caller's trusted copy); lint-workflows.yml's Gate 179 install step
# calls it with the pull request's own pin, since Gate 178 allows that job
# no `uses: ./` from the pull request's tree.
#
# Usage: bash install-zizmor.sh <path to zizmor-pin.txt>
#
# Downloads the release the pin names, verifies its checksum before
# extracting it, extracts only `zizmor`, checks that it reports the pinned
# version, and only then appends $RUNNER_TEMP/zizmor-bin to $GITHUB_PATH.
# A missing pin line, a failed download, a wrong checksum, a failed
# extraction or a binary that cannot run (another architecture, another
# libc) exits non-zero with nothing on PATH. contained-gate-suite.sh reads
# the same $RUNNER_TEMP/zizmor-bin directory.
#
# Needs curl, sha256sum and tar with gzip.
set -euo pipefail
pin="${1:?usage: install-zizmor.sh <path to zizmor-pin.txt>}"
version="$(sed -n 's/^version=//p' "$pin" 2>/dev/null | head -n 1 || true)"
sha256="$(sed -n 's/^sha256=//p' "$pin" 2>/dev/null | head -n 1 || true)"
if [ -z "$version" ] || [ -z "$sha256" ]; then
  echo "::error::install-zizmor: $pin needs version= and sha256= lines; zizmor is not installed."
  exit 1
fi
archive="$RUNNER_TEMP/zizmor.tar.gz"
stage="$RUNNER_TEMP/zizmor-stage"
bindir="$RUNNER_TEMP/zizmor-bin"
rm -rf "$archive" "$stage" "$bindir"
curl -fsSL --retry 3 -o "$archive" \
  "https://github.com/zizmorcore/zizmor/releases/download/v${version}/zizmor-x86_64-unknown-linux-gnu.tar.gz"
# Checksum first: nothing is extracted from an archive that fails it.
printf '%s  %s\n' "$sha256" "$archive" > "$RUNNER_TEMP/zizmor.sha256"
sha256sum -c "$RUNNER_TEMP/zizmor.sha256"
mkdir -p "$stage"
tar -xzf "$archive" -C "$stage" zizmor
got="$("$stage/zizmor" --version)"
if [ "$got" != "zizmor $version" ]; then
  echo "::error::install-zizmor: the extracted analyser reports '$got', not 'zizmor $version'; zizmor is not installed."
  exit 1
fi
mv "$stage" "$bindir"
# Last, and only after every check above passed.
echo "$bindir" >> "$GITHUB_PATH"
echo "install-zizmor: installed $got at $bindir."
