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
    name = case.get("payload_name", "candidate.diff")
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


def main():
    failures = []
    for case in DATA["cases"]:
        got = run_case(case)
        if (got["refusal-reason"] != case["expect_reason"]
                or got["action"] != case["expect_action"]):
            failures.append(f"{case['name']}: got {got}, want "
                            f"{case['expect_reason']!r}/{case['expect_action']}")
    if failures:
        print("FAIL\n" + "\n".join(failures))
        return 1
    print(f"OK: {len(DATA['cases'])} validator cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
