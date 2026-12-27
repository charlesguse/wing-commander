#!/usr/bin/env python3
"""Gate 205 -- every repository variable a workflow or composite action
reads (`vars.NAME`) has a row in docs/setup.md section 3, "Repository
variables".

docs/reference.md's "Keeping this current" list makes a new variable's
meaning go in setup.md section 3, but nothing checked it, and six
variables the shared PR reviewer reads had no row (#1472). A variable with
no row fails silently: an adopter or the owner cannot find what it does,
its default or that it is a kill switch.

A row is a markdown table line in section 3 whose first cell is the
variable name in backticks. A templated row such as
`WING_COMMANDER_<STAGE>_FINDINGS_FILING_ENABLED` covers every name it
matches, an upper-case word standing in for each `<...>`.

Run: python3 .github/scripts/verify-setup-variable-rows.py [--self-test]
"""
import os
import re
import sys
import tempfile

SETUP = "docs/setup.md"
SCAN_DIRS = (".github/workflows", ".github/actions")
VARS_RE = re.compile(r"\bvars\.([A-Za-z_][A-Za-z0-9_]*)")
SECTION_RE = re.compile(r"(?ms)^## 3\. Repository variables\n(.*?)(?=^## |\Z)")
ROW_RE = re.compile(r"(?m)^\|\s*`([A-Za-z_<>][A-Za-z0-9_<>]*)`\s*\|")


def read_vars(dirs=SCAN_DIRS):
    """{name: first file that reads it} for every `vars.NAME` in a YAML file."""
    found = {}
    for top in dirs:
        for root, _dirs, files in os.walk(top):
            for name in sorted(files):
                if not name.endswith((".yml", ".yaml")):
                    continue
                path = os.path.join(root, name)
                with open(path, encoding="utf-8") as fh:
                    for var in VARS_RE.findall(fh.read()):
                        found.setdefault(var, path)
    return found


def setup_rows(text):
    """The variable names with a row in section 3, or None with no section."""
    section = SECTION_RE.search(text)
    if section is None:
        return None
    return set(ROW_RE.findall(section.group(1)))


def has_row(var, rows):
    if var in rows:
        return True
    return any("<" in row and re.fullmatch(re.sub(r"<[^>]*>", "[A-Z0-9]+", row), var) for row in rows)


def check(setup_path=SETUP, dirs=SCAN_DIRS):
    with open(setup_path, encoding="utf-8") as fh:
        rows = setup_rows(fh.read())
    if rows is None:
        return ["{0}: no '## 3. Repository variables' section".format(setup_path)]
    return ["{0}: reads `vars.{1}`, which has no row in {2} section 3 (#1472)".format(path, var, setup_path)
            for var, path in sorted(read_vars(dirs).items()) if not has_row(var, rows)]


def self_test():
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        wf = os.path.join(tmp, "wf")
        os.makedirs(wf)
        with open(os.path.join(wf, "a.yml"), "w", encoding="utf-8") as fh:
            fh.write("env:\n  X: ${{ vars.WC_DOCUMENTED || '' }}\n  Y: ${{ vars.WC_MISSING }}\n"
                     "  Z: ${{ vars.WC_PLAN_FLAG }}\n")
        setup = os.path.join(tmp, "setup.md")
        base = ("# Setup\n\n## 2. Repository secrets\n\n| `WC_MISSING` | x |\n\n"
                "## 3. Repository variables\n\n| Variable | Default | Meaning |\n|---|---|---|\n"
                "| `WC_DOCUMENTED` | unset | d |\n| `WC_<STAGE>_FLAG` | unset | t |\n\nProse naming `WC_MISSING` is not a row.\n\n## 4. Labels\n")
        with open(setup, "w", encoding="utf-8") as fh:
            fh.write(base)
        got = check(setup, (wf,))
        if len(got) != 1 or "WC_MISSING" not in got[0]:
            failures.append("a variable with no row in section 3 (only a row in section 2, and prose) "
                            "was not the one failure: {0!r}".format(got))
        with open(setup, "w", encoding="utf-8") as fh:
            fh.write(base.replace("| `WC_DOCUMENTED` | unset | d |\n",
                                  "| `WC_DOCUMENTED` | unset | d |\n| `WC_MISSING` | unset | m |\n"))
        if check(setup, (wf,)):
            failures.append("a fully documented fixture failed")
        with open(setup, "w", encoding="utf-8") as fh:
            fh.write("# Setup\n")
        if not check(setup, (wf,)):
            failures.append("a setup.md with no section 3 passed")
    if check():
        failures.append("the real repository fails (run the gate without --self-test)")
    for failure in failures:
        print("::error::verify-setup-variable-rows --self-test: {0}".format(failure))
    if not failures:
        print("verify-setup-variable-rows --self-test: every fixture behaved.")
    return 1 if failures else 0


def main(argv):
    if argv[1:] == ["--self-test"]:
        return self_test()
    problems = check()
    for problem in problems:
        print("::error::verify-setup-variable-rows: {0}".format(problem))
    if not problems:
        print("verify-setup-variable-rows: every repository variable a workflow or action reads has a "
              "row in {0} section 3.".format(SETUP))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
