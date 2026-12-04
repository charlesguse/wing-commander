#!/usr/bin/env python3
"""Self-test for check_version_bump_paths.py (spec 136, T007)."""
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "check_version_bump_paths", os.path.join(HERE, "check_version_bump_paths.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

DATA = json.load(open(os.path.join(HERE, "fixtures", "candidate-isolation",
                                   "allowlist-cases.json"), encoding="utf-8"))


def main():
    failures = []
    for case in DATA["cases"]:
        entries = [{"status": s, "old_mode": om, "new_mode": nm, "path": p, "old_path": op}
                   for s, om, nm, p, op in case["entries"]]
        got = mod.check_entries(entries, case["preflight_diff"])
        if len(got) != case["expect_violations"]:
            failures.append(f"{case['name']}: got {got}")
    raw = ":100644 100644 a b R100\0old.md\0new.md\0:000000 100644 a b A\0z\0"
    parsed = mod.parse_raw(raw)
    if [e["path"] for e in parsed] != ["new.md", "z"] or parsed[0]["old_path"] != "old.md":
        failures.append(f"parse_raw: {parsed}")
    if failures:
        print("FAIL\n" + "\n".join(failures))
        return 1
    print(f"OK: {len(DATA['cases'])} allowlist cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
