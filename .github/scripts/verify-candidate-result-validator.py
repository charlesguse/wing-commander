#!/usr/bin/env python3
"""Self-test for validate_candidate_result.py (spec 136, T005).

Materialises each case in fixtures/candidate-isolation/validator-cases.json
into a temp directory and checks the Validation outcome.
"""
import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "validate_candidate_result", os.path.join(HERE, "validate_candidate_result.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

DATA = json.load(open(os.path.join(HERE, "fixtures", "candidate-isolation",
                                   "validator-cases.json"), encoding="utf-8"))
D = DATA["defaults"]


def run_case(case):
    get = lambda k: case.get(k, D.get(k))
    payload = (get("payload")).encode()
    name = case.get("payload_name", mod.PAYLOAD_NAME[get("kind")])
    env = copy.deepcopy(D["envelope"])
    env["kind"] = get("kind")
    env.update(case.get("set", {}))
    env["payload"] = {
        "name": name,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": case.get("payload_bytes_claim", len(payload)),
    }
    with tempfile.TemporaryDirectory() as tmp:
        safe_name = os.path.basename(name)
        if not case.get("drop_payload"):
            with open(os.path.join(tmp, safe_name), "wb") as fh:
                fh.write(case.get("payload_override", "").encode()
                         if "payload_override" in case else payload)
        if not case.get("drop_envelope"):
            text = case.get("raw_envelope", json.dumps(env))
            if "pad_envelope" in case:
                text = json.dumps(dict(env, diagnostics="x" * case["pad_envelope"]))
            with open(os.path.join(tmp, mod.ENVELOPE_NAME), "w", encoding="utf-8") as fh:
                fh.write(text)
        return mod.validate(get("kind"), tmp, get("claim"), get("want_attempt"),
                            get("run_id"), get("want_version") or "")


def _valid_dir(tmp, diagnostics="ok", pad=0):
    """Write a valid pass envelope and payload into tmp; return the envelope text."""
    payload = D["payload"].encode()
    env = dict(copy.deepcopy(D["envelope"]), diagnostics=diagnostics)
    name = mod.PAYLOAD_NAME[D["kind"]]
    env["payload"] = {"name": name,
                      "sha256": hashlib.sha256(payload).hexdigest(),
                      "bytes": len(payload)}
    with open(os.path.join(tmp, name), "wb") as fh:
        fh.write(payload)
    return json.dumps(env) + " " * pad


def _validate_with_lstat(tmp, fake_lstat):
    """validate() with os.lstat replaced for the envelope path only.

    Simulates the envelope being swapped between the lstat and the open,
    which no file layout alone can reproduce.
    """
    real = mod.os.lstat
    envelope = os.path.join(tmp, mod.ENVELOPE_NAME)
    mod.os.lstat = lambda p, *a, **k: fake_lstat(p) if p == envelope else real(p, *a, **k)
    try:
        return mod.validate(D["kind"], tmp, D["claim"], D["want_attempt"], D["run_id"])
    finally:
        mod.os.lstat = real


def race_cases():
    """Envelope read races (finding 5 of PR #1514's round-3 review)."""
    out = []
    # 1. A symlink swapped in after a regular-file lstat: O_NOFOLLOW refuses it.
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other:
        target = os.path.join(other, "real.json")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(_valid_dir(tmp))
        os.symlink(target, os.path.join(tmp, mod.ENVELOPE_NAME))
        got = _validate_with_lstat(tmp, lambda p: os.stat(target))
        out.append(("envelope-symlink-swapped-after-lstat", got, "path-violation"))
    # 2. A different regular file swapped in: fstat's dev/ino disagree.
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, mod.ENVELOPE_NAME), "w", encoding="utf-8") as fh:
            fh.write(_valid_dir(tmp))
        decoy = os.path.join(tmp, "decoy.json")
        with open(decoy, "w", encoding="utf-8") as fh:
            fh.write("{}")
        got = _validate_with_lstat(tmp, lambda p: os.stat(decoy))
        out.append(("envelope-replaced-after-lstat", got, "path-violation"))
    # 3. A file that grew past the bound after a small lstat: the read stops
    #    at the bound and the envelope is refused, not read whole.
    with tempfile.TemporaryDirectory() as tmp:
        envelope = os.path.join(tmp, mod.ENVELOPE_NAME)
        with open(envelope, "w", encoding="utf-8") as fh:
            fh.write(_valid_dir(tmp, pad=mod.ENVELOPE_MAX + 10))
        real_st = os.lstat(envelope)

        def small(p, real_st=real_st):
            fields = list(real_st)
            fields[6] = 10  # st_size
            return os.stat_result(fields)
        got = _validate_with_lstat(tmp, small)
        out.append(("envelope-grew-after-lstat", got, "oversized"))
    return out


VALIDATOR = os.path.join(HERE, "validate_candidate_result.py")


def writer_cases():
    """The envelope's one writer (validate_candidate_result.py --write, run
    the way the candidate jobs run it: `python3 -I`, with the run and attempt
    in the environment) round-trips through the validator, and refuses, writing
    nothing, what it must refuse."""
    out = []
    vd, e2e, pd = (mod.PAYLOAD_NAME[k] for k in ("verify", "e2e-agent", "prepare-diff"))
    for kind, outcome, payload_rel, claim, want_action in (
            ("verify", "pass", "h/" + vd, "true", "proceed"),
            ("e2e-agent", "pass", "h/" + e2e, "true", "proceed"),
            ("prepare-diff", "fail", "h/" + pd, "false", "failure-arm"),
            ("bogus", "pass", "h/" + vd, "true", None),
            ("verify", "maybe", "h/" + vd, "true", None),
            ("verify", "pass", "h/absent.bin", "true", None),
            ("verify", "pass", "h/link/" + vd, "true", None),
            ("verify", "pass", "h/" + mod.ENVELOPE_NAME, "true", None),
            # A payload under any other name than the one the kind's consumer
            # reads (finding 1 of PR #1514's round-4 review).
            ("verify", "pass", "h/" + e2e, "true", None)):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "h", "link"))
            for fname in (vd, e2e, pd):
                with open(os.path.join(tmp, "h", fname), "wb") as fh:
                    fh.write(b"payload bytes\n")
            os.symlink(os.path.join("..", vd), os.path.join(tmp, "h", "link", vd))
            env = dict(os.environ, GITHUB_RUN_ID="1001", GITHUB_RUN_ATTEMPT="1")
            env.pop("GITHUB_OUTPUT", None)
            rc = subprocess.run(
                [sys.executable, "-I", VALIDATOR, "--write", "--kind", kind,
                 "--version", "v1.2.3", "--outcome", outcome,
                 "--payload", os.path.join(tmp, payload_rel)],
                env=env, capture_output=True).returncode
            name = f"writer {kind}/{outcome}/{payload_rel}"
            envelope = os.path.join(tmp, "h", mod.ENVELOPE_NAME)
            if want_action is None:
                if rc == 0 or os.path.exists(envelope):
                    out.append(f"{name}: accepted a call it must refuse (exit {rc})")
                continue
            if rc != 0:
                out.append(f"{name}: exit {rc}")
                continue
            got = mod.validate(kind, os.path.join(tmp, "h"), claim, "1", "1001", "v1.2.3")
            if got["action"] != want_action or got["refusal-reason"]:
                out.append(f"{name}: validator says {got}, want {want_action}")
    return out


def main():
    failures = writer_cases()
    for case in DATA["cases"]:
        got = run_case(case)
        if (got["refusal-reason"] != case["expect_reason"]
                or got["action"] != case["expect_action"]):
            failures.append(f"{case['name']}: got {got}, want "
                            f"{case['expect_reason']!r}/{case['expect_action']}")
    for name, got, want in race_cases():
        if got["refusal-reason"] != want or got["action"] != "failure-arm":
            failures.append(f"{name}: got {got}, want {want!r}/failure-arm")
    if failures:
        print("FAIL\n" + "\n".join(failures))
        return 1
    print(f"OK: {len(DATA['cases'])} validator cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
