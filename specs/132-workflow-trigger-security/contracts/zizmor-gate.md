# Contract: `verify-zizmor.py`

**Layer**: consuming instrument (a repo-internal gate); no published-contract change.

## Invocation
`python3 .github/scripts/verify-zizmor.py [--self-test] [--root DIR]`

Registered in the gate registry; invoked by lint-workflows.yml and by `run-local-gates.py` with identical arguments (only lint's step sets the opt-in in its `env:`). Triggered by changes to `.github/workflows/**`, `.github/actions/**`, `.github/zizmor.yml`, `zizmor-pin.txt`, `zizmor-findings-waivers.json` and the script.

## Behaviour
1. Verify `zizmor --version` equals the pin; otherwise exit 1 ("analyser missing or wrong version"). A zizmor that is not installed at all fails only where `WING_COMMANDER_REQUIRE_ZIZMOR=true`, which lint-workflows.yml's Gate 179 step sets; elsewhere (a local sweep, or a contained gate suite whose install failed) the scan is skipped with a note and steps 2 and 6 still run. A wrong version or a scan that fails midway exits 1 everywhere. Every run fails if lint-workflows.yml's Gate 179 step stops setting the opt-in.
2. Discover the file set by glob (`.github/workflows/*.y*ml`, `.github/actions/**/action.y*ml`). Empty set: exit 1.
3. Run `zizmor --offline --format json --config .github/zizmor.yml <paths>`. Unparsable output: exit 1.
4. Map each finding to `(file, audit, location)`; subtract register records.
5. Exit 1 listing `file:line audit` for each unwaived finding, and each stale record by key.
6. Check `.github/zizmor.yml` carries a non-empty reason for the disabled `self-repository` audit.
7. Exit 0 only when 4–6 are clean.

## Where the analyser is installed
`wing-commander-install-zizmor` is the one home of the install: it reads the pin beside itself (the caller's trusted copy, never the workspace), verifies the release checksum before extracting, checks the extracted binary's version, and only then adds `$RUNNER_TEMP/zizmor-bin` to `$GITHUB_PATH`. Every credential-free gate-suite job uses it, so the scan runs there too, not only in lint: board-loop.yml's `gate-suite-fix` and `gate-suite-review-fixup`, implement.yml's `gate-suite-implement-cycle` and `gate-suite-implement-post`. In those four jobs the install is `continue-on-error` and the opt-in is unset, so a failed install (no `curl` in a caller's container image, a download that fails) leaves no analyser on PATH and the scan is skipped with its note. implement's retry-leg suite, which still runs inside the token-holding implement job, installs no analyser and skips. lint-workflows.yml's Gate 179 step keeps its own copy of the install, because Gate 178 allows that job no `uses: ./` from a pull request's own tree. Gate 194 (`verify-install-zizmor.py`) holds this shape and both copies' order.

## Fixtures (one per failure branch)
unwaived finding; stale record; analyser missing (opt-in set: fail; unset: skip with a note); scan failed midway; lint step losing the opt-in; wrong version; empty file set; unparsable output; self-repository reason removed; tag-pinned action outside the trusted set; second trusted-publisher copy; analyser `unpinned-uses` policy differing from the home.

## Register schema
See [findings-register.schema.json](findings-register.schema.json).
