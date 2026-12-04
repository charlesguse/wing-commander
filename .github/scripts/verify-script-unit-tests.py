#!/usr/bin/env python3
"""Run the unittest modules under .github/scripts/tests (test_*.py).

Nothing ran them before #1531, so a regression in the code they cover
stayed green. lint-workflows.yml's harness-tests job calls this script, and
run-local-gates.py picks it up from there like any other gate.

Run: python3 .github/scripts/verify-script-unit-tests.py
"""
import os
import sys
import unittest

TESTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests")


def main():
    suite = unittest.defaultTestLoader.discover(TESTS, pattern="test_*.py", top_level_dir=TESTS)
    count = suite.countTestCases()
    if count == 0:
        print("::error::verify-script-unit-tests: no test_*.py tests found under {0}".format(TESTS))
        return 1
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    if not result.wasSuccessful():
        print("::error::verify-script-unit-tests: {0} failure(s), {1} error(s) in {2} test(s) under "
              ".github/scripts/tests".format(len(result.failures), len(result.errors), count))
        return 1
    print("verify-script-unit-tests: {0} test(s) under .github/scripts/tests passed.".format(count))
    return 0


if __name__ == "__main__":
    sys.exit(main())
