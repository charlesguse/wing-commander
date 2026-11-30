#!/usr/bin/env python3
"""Regenerate if-expression-corpus.json: GitHub's published expression
evaluator's verdicts on a few thousand `if:` conditions.

WHY THIS EXISTS
---------------
wc_gha_expr.py (`evaluate_if`) and Gate 104 rule (h)'s `_PrEval`
(verify-board-loop-composite-provenance.py) each re-implement GitHub's
`if:` expression semantics in Python. Until this corpus, they were checked
only against hand-written cases and hand-written reference models, so they
could drift from GitHub silently (Maintenance backlog line bl-e378c8ff,
found by the code review of #1307). The corpus is the comparison: every
entry is a condition, a context it is evaluated in, and the verdict of
GitHub's own published evaluator. Gate 104's --self-test loads it and runs
both Python evaluators on every entry.

WHAT THE GROUND TRUTH IS, AND IS NOT
------------------------------------
The verdicts come from `@actions/expressions` (npm), the expressions
package of github.com/actions/languageservices, at the exact version and
integrity hash pinned below, run locally with Node. It is GitHub's
published evaluator, maintained to agree with the Actions runner, but it is
not the runner's own code. The corpus therefore claims "matches GitHub's
published evaluator", never "matches the runner". Where the runner's own
source (actions/runner, src/Sdk/DTExpressions2) reads an entry differently,
the Python evaluators follow the runner and Gate 104's KNOWN_DIFFERENCES
lists the entry with the runner file that settles it. It also covers only the
expression itself: how GitHub turns a YAML `if:` value into an expression
(trimming, templates, the implicit `success() &&`) is not in the package.
This script strips one whole `${{ }}` wrap and, for the hand cases, adds
the implicit `success() && (...)` itself, by GitHub's documented rule. That
layer was compared with GitHub's real service by #1307's review pass 5.

Status functions are not in the package. They are declared to it as
functions returning the values each named status context holds, so the
corpus checks how they combine, never which value GitHub would give them.

A `'...'` literal with two or more `''` escapes is never generated: the
package unescapes only the first one (String.replace with a string), which
the runner does not do.

USAGE
-----
Install the pinned package into an empty directory outside the
repository, then point this script at it:

    mkdir /tmp/gh-expr && cd /tmp/gh-expr
    echo '{"private": true}' > package.json
    npm install --ignore-scripts --save-exact @actions/expressions@0.3.62
    python3 .github/scripts/regenerate-if-expression-corpus.py --node-dir /tmp/gh-expr

It refuses to run if that directory's package-lock.json records another
version or integrity than the pin below, runs Node there, and writes the
corpus sorted, so a rerun with the same pin is byte-identical. The gate
that reads the corpus needs neither Node nor the network. When the pin
moves, update VERSION and INTEGRITY together and rerun.
"""
import json
import re
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS = os.path.join(HERE, "if-expression-corpus.json")

PACKAGE = "@actions/expressions"
VERSION = "0.3.62"
INTEGRITY = ("sha512-z3cIOc3phey4kAUZeVQaAlphewdR3UGp68wyC9KKypMGS4RYTi+jr/"
             "qxTzKGV+CI5HIb7WwJn/8yuORNyOuV2w==")

CONTEXT_NAMES = ["github", "inputs", "needs", "vars", "env"]

# The values the generated conditions read. Nested as GitHub holds them;
# Python's evaluators read the flattened leaves ("inputs.word").
VALUES = {
    "github": {"event_name": "pull_request"},
    "inputs": {
        "empty": "", "t": "true", "f": "false", "up": "TRUE",
        "bt": True, "bf": False, "zero": "0", "one": "1", "two": "2",
        "ten": "10", "half": "1.5", "pad": " 3 ", "word": "abc",
        "caps": "ABC", "under": "_", "hex": "0x10", "exp": "1e2",
        "nul": None, "num": 3, "json": "[1,\"a\"]",
    },
    "needs": {
        "a": {"result": "success", "outputs": {"ok": "true"}},
        "b": {"result": "skipped", "outputs": {}},
    },
    "vars": {"PAUSED": "false"},
    "env": {},
}
STATUS = {
    "running": {"success": True, "always": True, "failure": False, "cancelled": False},
    "failed": {"success": False, "always": True, "failure": True, "cancelled": False},
    "cancelled": {"success": False, "always": True, "failure": False, "cancelled": True},
}


def ctx(values, status):
    return {"values": values, "status": STATUS[status]}


CONTEXTS = {name: ctx(VALUES, name) for name in STATUS}
CONTEXTS["env-set"] = ctx(dict(VALUES, env={"WORD": "abc"}), "running")

# Gate 104 rule (h)'s hand cases (PR_CONDITION_CASES), each made concrete
# in one pull_request world: no inputs, a skipped need's result is
# 'skipped' with empty outputs, and success() is false when a need was
# skipped. Each `if:` gets the implicit `success() && (...)` when it names
# no status function, as GitHub documents.
PR_VALUES = {
    "github": {"event_name": "pull_request",
               "event": {"pull_request": {"labels": []}}},
    "inputs": {}, "needs": {}, "vars": {}, "env": {},
}
CONTEXTS["pr"] = ctx(PR_VALUES, "running")
CONTEXTS["pr-a-ran"] = ctx(dict(PR_VALUES, needs={
    "a": {"result": "success", "outputs": {}}}), "running")
CONTEXTS["pr-a-skipped"] = {
    "values": dict(PR_VALUES, needs={"a": {"result": "skipped", "outputs": {}}}),
    "status": {"success": False, "always": True, "failure": False, "cancelled": False},
}


def hand_cases():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "gate104", os.path.join(HERE, "verify-board-loop-composite-provenance.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = []
    for job_if, skipped, needs, _want in mod.PR_CONDITION_CASES:
        if job_if in mod.HAND_CASES_OUTSIDE_PACKAGE:
            continue
        text = "" if job_if is None else job_if.strip()
        wrapped = text.startswith("${{") and text.endswith("}}")
        inner = text[3:-2].strip() if wrapped else text
        if not inner:
            inner = "success()"
        elif not mod.STATUS_FN_RE.search(inner):
            inner = "success() && (" + inner + ")"
        expr = "${{ " + inner + " }}" if wrapped else inner
        if "a" in needs:
            name = "pr-a-skipped" if "a" in skipped else "pr-a-ran"
        else:
            name = "pr"
        out.append({"expr": expr, "ctx": name, "note": "hand case",
                    "hand_case": [job_if, sorted(skipped), list(needs)]})
    return out


# Atoms crossed below: literals of every kind, and references to every
# value kind above (a missing key and an explicit null included).
LITERALS = ["''", "'true'", "'false'", "'TRUE'", "'abc'", "'ABC'", "'0'",
            "'1'", "'10'", "'2'", "'1.5'", "' 3 '", "'_'", "'0x10'",
            "'1e2'", "'Infinity'", "'nan'", "'inf'", "'1_000'", "'+1'",
            "'é'", "'É'",
            "true", "false", "null", "0", "1", "2", "1.5", "-1", "10"]
REFS = ["inputs.empty", "inputs.t", "inputs.f", "inputs.up", "inputs.bt",
        "inputs.bf", "inputs.zero", "inputs.one", "inputs.two", "inputs.ten",
        "inputs.half", "inputs.pad", "inputs.word", "inputs.caps",
        "inputs.under", "inputs.hex", "inputs.exp", "inputs.nul",
        "inputs.num", "inputs.missing", "github.event_name",
        "needs.a.result", "needs.b.result", "needs.a.outputs.ok",
        "needs.b.outputs.ok", "needs.c.result", "vars.PAUSED",
        "vars.MISSING", "env.MISSING", "needs.a.outputs", "needs.a",
        "needs.a.result.x"]
CMP_ATOMS = ["''", "'true'", "'TRUE'", "'abc'", "'_'", "'1'", "'10'",
             "' 3 '", "'0x10'", "true", "false", "null", "0", "1", "3",
             "inputs.missing", "inputs.num", "inputs.bt"]
LOGIC_ATOMS = ["''", "'x'", "'false'", "null", "true", "false", "0", "1",
               "inputs.missing", "inputs.word"]
OPS = ["==", "!=", "<", "<=", ">", ">="]


def generated():
    out = []
    def add(expr, note, c="running"):
        out.append({"expr": expr, "ctx": c, "note": note})

    for a in LITERALS + REFS:
        add(a, "truthiness")
        add("!" + a, "negation")
        add("${{ " + a + " }}", "truthiness, wrapped")
    for a in CMP_ATOMS:
        for b in CMP_ATOMS:
            for op in OPS:
                add(f"{a} {op} {b}", "comparison")
    for a in REFS:
        for b in ["''", "'true'", "'abc'", "'ABC'", "'0'", "null", "0",
                  "true", "false"]:
            add(f"{a} == {b}", "reference equality")
    for a in LOGIC_ATOMS:
        for b in LOGIC_ATOMS:
            add(f"{a} && {b}", "and")
            add(f"{a} || {b}", "or")
            add(f"({a} || {b}) == 'x'", "or returns an operand")
            add(f"({a} && {b}) == 'x'", "and returns an operand")
            add(f"({a} || {b}) == 1", "or returns an operand, numeric")
    for e in [
        "!inputs.word == 'abc'", "!inputs.empty == true", "!null == true",
        "!'' == 1", "!!inputs.word", "'a' == 'a' && 'b'",
        "inputs.word == 'abc' == true", "1 < 2 == true", "2 < 1 == false",
        "1 < 2 < 3", "'a' == 'b' || 'c' == 'c'", "true || false && false",
        "(true || false) && false", "false && true || true",
        "false && (true || true)", "!(1 == 1) || 1", "!true || !false",
        "inputs.t == 'true' && inputs.f == 'false'",
        "inputs.t && inputs.f", "inputs.f && inputs.t",
        "!(inputs.missing) && inputs.word", "1 == 1.0", "'1' == 1.0",
        "'1.0' == 1", "' 1 ' == 1", "'' == 0", "' ' == 0", "'' == null",
        "' ' == null", "null == false", "'false' == false", "'0' == false",
        "'1' == true", "'true' == true", "'TRUE' == 'true'",
        "-1 < 0", "'-1' < 0", "'a' < 'b'", "'B' < 'a'", "'_' < 'a'",
        "'a' < '_'", "'_' > 'A'", "'[' < 'a'", "'é' == 'É'", "'ß' == 'SS'",
        "'abc' < 'abd'", "'10' < '9'", "10 < 9", "'10' < 9", "true > false",
        "true >= 1", "null < 1", "null >= 0", "'abc' > 1", "'abc' < 1",
        "inputs.hex == 16", "inputs.exp == 100", "'Infinity' == 'infinity'",
        "inputs.missing == inputs.nul", "inputs.missing == ''",
        "needs.c.result == null", "needs.a.result == 'SUCCESS'",
        "needs.a.outputs == ''", "needs.a.outputs != ''",
        "needs.a == needs.a", "needs.a.result.x == null",
        "INPUTS.word == 'abc'", "inputs.WORD == 'abc'",
        "Inputs.Word == 'ABC'", "NEEDS.A.RESULT == 'success'",
        "GitHub.Event_Name == 'pull_request'",
        "github.event_name == 'pull_request'",
        "github.event_name != 'pull_request'",
        "needs.*.result", "inputs.missing.*", "env.*", "needs.a.outputs.*",
        "contains(needs.*.result, 'skipped')",
        "contains(needs.*.result, 'failure')",
        "contains(needs.*.outputs.ok, 'TRUE')",
        "contains(needs.*.outputs.*, 'true')",
        "contains(github.*, 'pull_request')", "contains(inputs.*, 'abc')",
        "contains(inputs.missing.*, '')", "needs.*.result == ''",
        "needs.* == needs.*",
    ]:
        add(e, "precedence and coercion")
    for e in [
        "contains('abc', 'b')", "contains('abc', 'B')", "contains('ABC', 'b')",
        "contains('abc', '')", "contains('', '')", "contains('', 'a')",
        "contains(inputs.word, 'b')", "contains(inputs.missing, '')",
        "contains(null, '')", "contains(true, 'ru')", "contains(1, 1)",
        "contains(12, 2)", "contains(1.5, '.')", "contains('true', true)",
        "contains(fromJSON('[\"ab\"]'), 'a')",
        "contains(fromJSON('[\"ab\"]'), 'AB')",
        "contains(fromJSON('[1, 2]'), 1)", "contains(fromJSON('[1, 2]'), '1')",
        "contains(fromJSON('[true]'), 'true')", "contains(fromJSON('[]'), '')",
        "contains(fromJSON('[null]'), null)", "contains(fromJSON('[null]'), '')",
        "contains(fromJSON('{\"a\": 1}'), 'a')",
        "contains(fromJSON(inputs.json), 'A')", "contains(needs.a, 'result')",
        "contains(needs.a.outputs, 'ok')",
        "CONTAINS('abc', 'b')", "Contains('abc', 'z')",
        "startsWith('abc', 'a')", "startsWith('abc', 'A')",
        "startsWith('abc', '')", "startsWith('', '')", "startsWith('', 'a')",
        "startsWith(inputs.missing, '')", "startsWith(null, 'n')",
        "startsWith(true, 't')", "startsWith(12, 1)", "startsWith(1.5, '1.')",
        "startsWith(fromJSON('[\"a\"]'), 'a')", "startsWith('abc', null)",
        "startsWith(needs.a, 'O')", "STARTSWITH('Abc', 'aB')",
        "endsWith('abc', 'c')", "endsWith('abc', 'C')", "endsWith('abc', '')",
        "endsWith('', 'a')", "endsWith(inputs.missing, '')",
        "endsWith(false, 'se')", "endsWith(10, 0)", "endsWith('abc', null)",
        "endswith('ABC', 'bc')",
        "format('{0}', 'a') == 'a'", "format('{0}{1}', 'a', 'b') == 'ab'",
        "format('{0}', null) == ''", "format('{0}', true) == 'true'",
        "format('{0}', 1) == '1'", "format('{0}', 1.5) == '1.5'",
        "format('{{0}}', 'a') == '{0}'", "format('{{', 'a') == '{'",
        "format('}}', 'a') == '}'", "format('x') == 'x'", "format('')",
        "format('{1}', 'a')", "format('{0', 'a')", "format('0}', 'a')",
        "format('{a}', 'a')", "format('{0}', inputs.missing) == ''",
        "format('{0}', needs.a) == 'Object'",
        "format('{0}', fromJSON('[1]')) == 'Array'",
        "format('{0} {0}', 'a') == 'a a'", "FORMAT('{0}', 'A') == 'a'",
        "fromJSON('true')", "fromJSON('false')", "fromJSON('1')", "fromJSON('0')",
        "fromJSON('null')", "fromJSON('\"x\"')", "fromJSON('\"\"')",
        "fromJSON('[]')", "fromJSON('{}')", "fromJSON(' 1 ')", "fromJSON('')",
        "fromJSON(' ')", "fromJSON('[')", "fromJSON('x')", "fromJSON(null)",
        "fromJSON(inputs.missing)", "fromJSON(inputs.json)",
        "fromJSON('1') == 1", "fromJSON('1') == '1'", "fromJSON('\"1\"') == 1",
        "fromJSON('1.0') == 1", "fromJSON('1e2') == 100",
        "fromJSON('[1]') == fromJSON('[1]')", "fromJSON('[1]') == '[1]'",
        "fromJSON('{}') == ''", "fromJSON('[]') == 0",
        "fromJSON(inputs.ten) > fromJSON(inputs.two)",
        "fromJSON(inputs.ten) > inputs.two", "inputs.ten > inputs.two",
        "fromJSON('true') == true", "fromJSON('true') == 'true'",
        "fromjson('TRUE')", "FromJson('1') >= 1",
        "inputs.t == 'true' || fromJSON(inputs.missing)",
        "inputs.f == 'true' && fromJSON(inputs.missing)",
        "inputs.f == 'true' || fromJSON(inputs.missing)",
        "startsWith(inputs.word, '[') && fromJSON(inputs.word) || inputs.word",
        "false && format('{9}')", "true || format('{9}')",
        "false && fromJSON('[')", "true && fromJSON('[')",
    ]:
        add(e, "function")
    # Code review of #1419, pass 1: objects under `<=`/`>=` and in another
    # case, numbers as strings, non-ASCII digits and white space, UTF-16
    # order, case folding that changes length, radix strings, format
    # specifiers, and `env`, which a Linux runner holds case-sensitively.
    for e in [
        "needs.a <= needs.a", "needs.a >= needs.a", "needs.a < needs.a",
        "needs.a.outputs <= needs.a.outputs", "needs.* <= needs.*",
        "fromJSON('[1]') <= fromJSON('[1]')",
        "needs.b.outputs == needs.B.outputs",
        "needs.a.outputs == NEEDS.A.OUTPUTS",
        "format('{0}', Infinity) == 'Infinity'",
        "format('{0}', -Infinity) == '-Infinity'",
        "format('{0}', NaN) == 'NaN'",
        "format('{0}', fromJSON('0.30000000000000004')) == '0.3'",
        "format('{0}', 123456789) == '123456789'",
        "format('{0}', 1e21) == '1e+21'", "format('{0}', 1e-7) == '1e-7'",
        "format('{0}', 1e15) == '1000000000000000'",
        "-Infinity < 0", "-Infinity == '-Infinity'",
        "'\u0663' == 3", "\u0663 == 3",
        "format('{\u0663}', 'a', 'b', 'c', 'd') == 'd'",
        "'\x1f3' == 3", "'\x853' == 3", "'\ufeff3' == 3", "'\xa03' == 3",
        "'\U0001F600' < '\uff21'",
        "'\u00df' == '\u00df'", "'\u00df' == 'SS'", "startsWith('\u00df', 'S')",
        "'\ufb00' == 'FF'", "contains('\u0130', 'i')", "contains('ABC', 'b')",
        "'0o17' == 15", "0o17 == 15", "'0X10' == 16", "0X10 == 16",
        "'0O17' == 15", "'0b11' == 3", "0b11 == 3", "'0xffffffff' == -1",
        "'0x100000000' == 4294967296",
        "format('{0x}', 'a') == 'a'", "format('{0:x}', 'a') == 'a'",
        "format('{0:}', 'a') == 'a'", "format('{0:}}}', 'a') == 'a}'",
        "'infinity' == Infinity", "'+INFINITY' > 5",
        "'-infinity' == -Infinity", "+Infinity == Infinity",
        "-infinity < 0", "fromJSON('Infinity') > 1",
        "fromJSON('-Infinity') < 0", "!fromJSON('NaN')",
        "fromJSON('[NaN]')",
    ]:
        add(e, "number, string and object edges")
    for e in ["env.WORD == 'abc'", "env.word == 'abc'", "ENV.WORD == 'abc'",
              "contains(env.*, 'abc')", "env.Word"]:
        add(e, "env is case-sensitive on a Linux runner", "env-set")
    for c in STATUS:
        for e in ["success()", "always()", "failure()", "cancelled()",
                  "!success()", "!cancelled()", "!failure()",
                  "Success()", "ALWAYS()", "!Cancelled()",
                  "success() || failure()", "always() && !cancelled()",
                  "!cancelled() && inputs.word == 'abc'",
                  "failure() || inputs.t == 'true'",
                  "success() && inputs.f == 'true'",
                  "(success() || failure()) && !cancelled()",
                  "cancelled() || needs.b.result == 'skipped'",
                  "success() == true", "failure() == 'false'",
                  "always() && needs.a.result != 'failure'",
                  "${{ success() }}", "${{ !cancelled() }}",
                  "${{ always() && inputs.word }}"]:
            add(e, "status function", c)
    for e in ["TRUE", "False", "NULL", "Null == null", "true == TRUE",
              "inputs.word ==", "== 'a'", "(inputs.word", "inputs.word)",
              "'abc", "inputs.word = 'abc'", "inputs.word & true",
              "inputs.word | true", "nope()", "contains('a')",
              "contains('a', 'b', 'c')", "startsWith()", "format()",
              "fromJSON()", "fromJSON('1', '2')", "1 2", "'a' 'b'",
              "notacontext.x", "!", "", "()", "0x10 == 16", "1e2 == 100",
              ".5 == 0.5", "+1 == 1", "NaN == NaN", "Infinity > 1"]:
        add(e, "malformed or edge syntax")
    # White space between tokens: the runner's lexer skips .NET's
    # (Char.IsWhiteSpace), which U+001F is not and U+0085 is.
    for e in ["1 ==\x1f1", "true &&\x1ftrue", "1 ==\x851", "1 ==\ufeff1",
              "1 ==\u00a01", "1 ==\u20281"]:
        add(e, "white space between tokens")
    out.extend(hand_cases())
    return out


NODE_HARNESS = r"""
import { Lexer, Parser, Evaluator, data } from '@actions/expressions';
import { falsy } from '@actions/expressions/result';
import { readFileSync } from 'node:fs';

const req = JSON.parse(readFileSync(0, 'utf8'));
function conv(v) {
  if (v === null) return new data.Null();
  if (typeof v === 'boolean') return new data.BooleanData(v);
  if (typeof v === 'number') return new data.NumberData(v);
  if (typeof v === 'string') return new data.StringData(v);
  if (Array.isArray(v)) return new data.Array(...v.map(conv));
  return new data.Dictionary(...Object.entries(v).map(([k, x]) => ({key: k, value: conv(x)})));
}
const out = [];
for (const c of req.cases) {
  const cx = req.contexts[c.ctx];
  const dict = new data.Dictionary(...req.context_names.map(n => ({key: n, value: conv(cx.values[n] || {})})));
  const fns = Object.entries(cx.status).map(([name, val]) => ({
    name, minArgs: 0, maxArgs: 0, call: () => new data.BooleanData(val)}));
  let verdict;
  try {
    const lr = new Lexer(c.text).lex();
    const expr = new Parser(lr.tokens, req.context_names, fns).parse();
    const r = new Evaluator(expr, dict, new Map(fns.map(f => [f.name, f]))).evaluate();
    verdict = !falsy(r);
  } catch (e) {
    verdict = 'error';
  }
  out.push(verdict);
}
process.stdout.write(JSON.stringify(out));
"""


def flatten(values, prefix=""):
    """Nested values -> the dotted leaves Python's evaluators read."""
    out = {}
    for k, v in values.items():
        if isinstance(v, dict) and v:
            out.update(flatten(v, prefix + k + "."))
        else:
            out[prefix + k] = v
    return out


def unwrap(expr):
    s = expr.strip()
    if s.startswith("${{") and s.endswith("}}"):
        return s[3:-2]
    return s


def node_dir_arg():
    args = sys.argv[1:]
    if len(args) != 2 or args[0] != "--node-dir":
        sys.exit(__doc__)
    return os.path.abspath(args[1])


def main():
    cases = generated()
    seen, unique = set(), []
    for case in cases:
        expr, c = case["expr"], case["ctx"]
        # Inside a literal, `''` is an escape; the package unescapes only
        # the first (see the module docstring), so never generate two.
        assert all(lit.count("''") <= 1
                   for lit in re.findall(r"'((?:[^']|'')*)'", expr)), expr
        if (expr, c) in seen:
            continue
        seen.add((expr, c))
        unique.append(case)
    node_dir = node_dir_arg()
    with open(os.path.join(node_dir, "package-lock.json")) as f:
        lock = json.load(f)
    got = lock.get("packages", {}).get("node_modules/" + PACKAGE, {})
    if got.get("version") != VERSION or got.get("integrity") != INTEGRITY:
        sys.exit(f"{node_dir} holds {PACKAGE} {got.get('version')} "
                 f"({got.get('integrity')}), not the pinned {VERSION} "
                 f"({INTEGRITY})")
    harness = os.path.join(node_dir, "wc-if-corpus-harness.mjs")
    with open(harness, "w") as f:
        f.write(NODE_HARNESS)
    req = {"context_names": CONTEXT_NAMES, "contexts": CONTEXTS,
           "cases": [{"text": unwrap(u["expr"]), "ctx": u["ctx"]}
                     for u in unique]}
    try:
        res = subprocess.run(["node", harness], cwd=node_dir, check=True,
                             input=json.dumps(req), capture_output=True,
                             text=True)
    finally:
        os.remove(harness)
    verdicts = json.loads(res.stdout)
    if len(verdicts) != len(unique):
        sys.exit("the harness returned {0} verdicts for {1} cases".format(
            len(verdicts), len(unique)))
    entries = sorted(
        (dict(u, github=v) for u, v in zip(unique, verdicts)),
        key=lambda d: (d["ctx"], d["expr"]))
    corpus = {
        "source": {
            "package": PACKAGE, "version": VERSION, "integrity": INTEGRITY,
            "repository": "https://github.com/actions/languageservices",
        },
        "claim": ("Each verdict is what GitHub's published expression "
                  "evaluator (the package above) gives for expr in ctx: "
                  "true (the step or job runs), false, or \"error\". It is "
                  "not the Actions runner's own code. One whole ${{ }} "
                  "wrap is removed before evaluation, by this repository's "
                  "regenerate script, not by the package."),
        "regenerate": ("python3 .github/scripts/regenerate-if-expression-"
                       "corpus.py --node-dir DIR (see its docstring)"),
        "contexts": {name: {"values": flatten(c["values"]),
                            "status": c["status"]}
                     for name, c in sorted(CONTEXTS.items())},
        "entries": entries,
    }
    with open(CORPUS, "w", encoding="utf-8", newline="\n") as f:
        json.dump(corpus, f, indent=1, sort_keys=True, ensure_ascii=True)
        f.write("\n")
    print(f"wrote {len(entries)} entries to {os.path.relpath(CORPUS)}")


if __name__ == "__main__":
    main()
