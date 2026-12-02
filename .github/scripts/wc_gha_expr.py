#!/usr/bin/env python3
"""A small GitHub-Actions expression evaluator, shared by the gates that need
to EVALUATE a shipped `if:` rather than pattern-match its text.

WHY THIS EXISTS
---------------
Two kinds of gate in this repository need the same thing: take the real
expression out of a shipped workflow and ask "what would GitHub do with it,
given this run state?". Matching the text instead (`'skipped' in if_text`) is
what these gates exist to catch -- a reordered clause, an `||` where an `&&`
was meant, or a `!` that moved one token left all keep every substring and
invert the answer.

It grew up inside verify-watchdog-self-skip-guard.py (Gate 70). It lives here
because verify-watchdog-clean-path.py (Gate 73) needs the identical semantics
for watchdog.yml's `diagnose` guard and its new collect-side step guards, and
a pasted second copy is invisible until the first divergent fix (CLAUDE.md,
"Shared logic has exactly one home"). verify-write-boundary.py,
verify-act-dedup-guard.py, verify-clarification-gating.py,
verify-plan-tasks-cost-line.py, auto-update-spec-kit-tests/t7_gating.py and
wc_chain_stop_conditions.py each carried such a copy (Python `eval`s and
regex term parsers, all with case-sensitive `==`) until the code review of
#940; verify-single-home-idioms.py (Gate 60) now fails a script that
defines its own evaluator again.

WHAT IT COVERS
--------------
Literals, context references, `!`, `<`, `<=`, `>`, `>=`, `==`, `!=`, `&&`,
`||` with GitHub's precedence and loose-comparison rules, parentheses,
`fromJSON`, and the four string functions these guards can plausibly grow
into (format/startsWith/endsWith/contains). Status functions (`success()`, `cancelled()`, ...) are resolved
from the caller's context under the key `"<name>()"`, so a caller that models
them must say so explicitly.

A context reference reads the caller's flat dotted keys as GitHub reads
nested objects: names ignore case (except under `env`, which a Linux or
macOS runner holds case-sensitively), a path above modelled keys is an
object, and `.*` is an object filter (an array). Numbers, string comparison
and format() follow GitHub's published evaluator, `@actions/expressions`:
if-expression-corpus.json holds its verdicts on a few thousand conditions,
and Gate 104's --self-test fails on any entry this module disagrees with
(regenerate-if-expression-corpus.py says what that source is and is not).
Where that package and the Actions runner's own evaluator (actions/runner,
src/Sdk/DTExpressions2) differ, this module follows the runner, and Gate
104 lists each such corpus entry as a known difference.

Anything else is a hard ValueError. A guessed evaluation is precisely the
failure mode the gates built on this exist for, so an unmodelled construct
must stop the gate rather than quietly resolve to something plausible. A
caller that models only some contexts passes `known`, the reference
prefixes it models (`("steps.", "inputs.")`): a reference outside them is a
ValueError too, and one inside them that the context lacks is null, as an
unset step output is.
"""
import copy
import inspect
import json
import math
import re

# .NET's white space (Char.IsWhiteSpace, which String.Trim() strips and the
# runner's lexer skips between tokens): Python's less U+001C..U+001F.
_NET_SPACE = "".join(chr(c) for c in range(0x3001)
                     if chr(c).isspace() and not 0x1C <= c <= 0x1F)
_SPACE = "[" + "".join("\\u%04x" % ord(c) for c in _NET_SPACE) + "]"

TOKEN = re.compile(_SPACE + r"""*(?:
    (?P<str>'(?:[^']|'')*')
  | (?P<num>0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+
           |[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?
           |[-+](?i:Infinity)(?![A-Za-z0-9_\-]))
  | (?P<op>&&|\|\||==|!=|<=|>=|<|>|!|\(|\)|,)
  | (?P<name>[A-Za-z_][A-Za-z0-9_\-]*(?:\.(?:[A-Za-z_][A-Za-z0-9_\-]*|\*))*)
)""", re.X)


def tokenize(src):
    out, pos = [], 0
    while pos < len(src):
        if src[pos:].strip(_NET_SPACE) == "":
            break
        m = TOKEN.match(src, pos)
        if not m or m.end() == pos:
            raise ValueError(f"cannot tokenize {src[pos:pos + 30]!r}")
        pos = m.end()
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
    return out


def to_str(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return "Array"
    if isinstance(v, dict):
        return "Object"
    if isinstance(v, (int, float)):
        # The runner's ConvertToString: .NET's "G15" (15 significant
        # digits, exponent form past them or below 1E-04), which Python's
        # ".15G" matches, and .NET's names for the non-finite values.
        if math.isnan(v):
            return "NaN"
        if math.isinf(v):
            return "Infinity" if v > 0 else "-Infinity"
        return format(float(v), ".15G")
    return str(v)


# A string read as a number the way the runner's ParseNumber reads it
# (actions/runner, ExpressionUtility.cs): trimmed of .NET's white space, a
# decimal with an optional sign and exponent in ASCII digits, Infinity in
# any case ('infinity' and '+INFINITY' too: .NET's Double.TryParse matches
# the symbol ignoring case), or a lower-case 0x/0o integer held in 32 bits
# (two's complement, so '0xffffffff' is -1). Python's float() differs both
# ways: it rejects '0x10' (16 on GitHub) and accepts 'inf', 'nan' and
# '1_000' (NaN on GitHub). GitHub's published evaluator also reads 0X, 0O
# and 0b, and any size, but reads Infinity only in that case: Gate 104
# lists those corpus entries as known differences.
_DECIMAL = re.compile(r"[-+]?(?:(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
                      r"|(?i:Infinity))")
_RADIX = re.compile(r"0(?:x[0-9a-fA-F]+|o[0-7]+)")


def str_to_num(s):
    s = s.strip(_NET_SPACE)
    if s == "":
        return 0.0
    if _DECIMAL.fullmatch(s):
        return float(s.lower().replace("infinity", "inf"))
    if _RADIX.fullmatch(s):
        n = int(s[2:], 16 if s[1] == "x" else 8)
        if n > 0xFFFFFFFF:
            return math.nan
        return float(n - (1 << 32) if n >= 1 << 31 else n)
    return math.nan


def to_num(v):
    if v is None:
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if not isinstance(v, str):
        return math.nan  # a fromJSON array or object is NaN, as on GitHub
    return str_to_num(v)


def fold(s):
    """GitHub's case folding for `==`, `<` and the string functions (.NET's
    OrdinalIgnoreCase): upper case one character at a time, leaving U+0131
    (dotless i) and any character whose upper case is longer ('ß') alone.
    Not lower(): '_' sorts after 'A' but before 'a', so `'_' < 'a'` is
    false on GitHub."""
    out = []
    for c in s:
        u = c.upper()
        out.append(u if len(u) == 1 and c != "\u0131" else c)
    return "".join(out)


def primitive(v):
    return not isinstance(v, (list, dict))


def truthy(v):
    if v is None or v is False or v == "":
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v != 0 and not math.isnan(v)
    return True


def loose_eq(a, b):
    if isinstance(a, str) and isinstance(b, str):
        return fold(a) == fold(b)
    if isinstance(a, (list, dict)) or isinstance(b, (list, dict)):
        # Arrays and objects are equal only as the same instance.
        return a is b
    if type(a) is type(b):
        return a == b
    x, y = to_num(a), to_num(b)
    return not (math.isnan(x) or math.isnan(y)) and x == y


def loose_order(a, b, op):
    """`<`/`<=`/`>`/`>=`: two strings compare case-insensitively by UTF-16
    code unit, any other pair as numbers, and a NaN on either side is
    false. `<=` and `>=` are `==` or the strict order, so an object or
    array is `<=` itself."""
    if op in ("<=", ">=") and loose_eq(a, b):
        return True
    if isinstance(a, str) and isinstance(b, str):
        x, y = (fold(v).encode("utf-16-be", "surrogatepass") for v in (a, b))
    else:
        x, y = to_num(a), to_num(b)
        if math.isnan(x) or math.isnan(y):
            return False
    return {"<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y}[op]


def fn_from_json(value):
    """fromJSON: a JSON number is a float, as every number here is. The
    runner reads with Newtonsoft's JsonTextReader (Sdk/Functions/FromJson.cs),
    which takes the NaN, Infinity and -Infinity tokens as numbers, as
    json.loads does; GitHub's published evaluator rejects them."""
    try:
        out = json.loads(to_str(value))
    except ValueError as exc:
        raise ValueError(f"fromJSON({to_str(value)!r}): {exc}") from None
    if isinstance(out, int) and not isinstance(out, bool):
        return float(out)
    return out


def fn_format(fmt, *args):
    """GitHub's format(): `{N}` is argument N (0-255, ASCII digits), `{{`
    and `}}` are braces, and any other brace, a format specifier, or a
    missing argument is an error (the runner's Format.cs). An empty
    specifier, `{N:}`, is no specifier, as the runner reads it."""
    fs, out, i = to_str(fmt), [], 0
    while i < len(fs):
        lb, rb = fs.find("{", i), fs.find("}", i)
        if lb >= 0 and (rb < 0 or rb > lb):
            if fs[lb + 1:lb + 2] == "{":
                out.append(fs[i:lb + 1])
                i = lb + 2
                continue
            digits = re.match(r"\d+", fs[lb + 1:rb]) if rb > lb + 1 else None
            if (not digits or not digits.group(0).isascii()
                    or int(digits.group(0)) > 255):
                raise ValueError(f"format({fs!r}): invalid format string")
            end = lb + 1 + len(digits.group(0))
            if fs[end:end + 2] == ":}" and fs[end + 2:end + 3] != "}":
                rb = end + 1
            elif end != rb:
                raise ValueError(f"format({fs!r}): invalid format string")
            n = int(digits.group(0))
            if n >= len(args):
                raise ValueError(f"format({fs!r}): no argument {n}")
            out.append(fs[i:lb])
            out.append(to_str(args[n]))
            i = rb + 1
        elif rb >= 0:
            if fs[rb + 1:rb + 2] != "}":
                raise ValueError(f"format({fs!r}): invalid format string")
            out.append(fs[i:rb + 1])
            i = rb + 2
        else:
            out.append(fs[i:])
            break
    return "".join(out)


def fn_contains(s, x):
    if isinstance(s, list):
        return any(loose_eq(x, e) for e in s)
    if not (primitive(s) and primitive(x)):
        return False
    return fold(to_str(x)) in fold(to_str(s))


def fn_affix(test):
    """startsWith/endsWith: false unless both sides are primitives."""
    return lambda s, x: (primitive(s) and primitive(x)
                         and test(fold(to_str(s)), fold(to_str(x))))


FUNCS = {
    "format": fn_format,
    "endswith": fn_affix(str.endswith),
    "startswith": fn_affix(str.startswith),
    "contains": fn_contains,
    "fromjson": fn_from_json,
}


_MISSING = object()


def _get_ci(d, key, default, exact=False):
    if key in d or exact:
        return d.get(key, default)
    low = key.lower()
    for k, v in d.items():
        if isinstance(k, str) and k.lower() == low:
            return v
    return default


def _exact(path, depth):
    """A property under `env` matches only in its own case: a Linux or
    macOS runner holds that context case-sensitively (actions/runner,
    ExecutionContext.cs). Every other name ignores case."""
    return depth >= 1 and path[0].lower() == "env"


def _merge(held, value, exact):
    """A dict value into the tree's dict at its path, all the way down: a
    key already there (in any case, but under env only its own) keeps its
    value unless both are dicts, which merge in turn. So a flat key and a
    dict value above it read the same in either order (code review of
    #1419, pass 3)."""
    for k, v in value.items():
        h = _get_ci(held, k, _MISSING, exact)
        if h is _MISSING:
            held[k] = v
        elif isinstance(h, dict) and isinstance(v, dict):
            _merge(h, v, exact)


def _nest(ctx):
    """Flat dotted keys -> nested dicts. Built once per expression, so one
    path read twice is the same object, as on GitHub (`a == a` is true).
    A dict value is copied, never shared: the caller's context is not
    changed, and every spelling of a path reads the one copy."""
    root = {}
    for key, value in ctx.items():
        if not isinstance(key, str) or key.endswith("()"):
            continue
        parts = key.split(".")
        node = root
        for depth, part in enumerate(parts[:-1]):
            nxt = _get_ci(node, part, None, _exact(parts, depth))
            if not isinstance(nxt, dict):
                nxt = {}
                node[part] = nxt
            node = nxt
        last = parts[-1]
        held = _get_ci(node, last, _MISSING, _exact(parts, len(parts) - 1))
        if isinstance(value, dict):
            value = copy.deepcopy(value)
        if isinstance(held, dict) and isinstance(value, dict):
            _merge(held, value, _exact(parts, len(parts)))
        elif not isinstance(held, dict):
            node[last] = value
    return root


def _filter_step(items, part):
    """One path segment after an object filter, as GitHub maps it."""
    out = []
    for item in items:
        if isinstance(item, dict):
            if part == "*":
                out.extend(item.values())
            else:
                hit = _get_ci(item, part, _MISSING)
                if hit is not _MISSING:
                    out.append(hit)
        elif isinstance(item, list) and part == "*":
            out.extend(item)
    return out


class Parser:
    def __init__(self, src, ctx, known=None):
        self.toks, self.i, self.ctx = tokenize(src), 0, ctx
        self.known = known
        self.tree = None
        # >0 while reading an `&&`/`||` right-hand side GitHub never
        # evaluates: a guarded `fromJSON('')` must not fail the expression
        # (code review of #954). Unmodelled names still raise -- a gate
        # must not pass on a construct it cannot read in any scenario.
        self.skip = 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def lookup(self, name):
        """A context reference as GitHub reads it. A flat key the caller
        gave wins; otherwise the dotted keys are read as nested objects:
        property names ignore case, a path above modelled keys is an
        object (truthy, equal to no string), a missing one is null, and
        `.*` is an object filter, an array even over null. The context's
        own get() is asked first: a caller's mapping may supply defaults
        (verify-lint-shard-layout.py, t7_gating.py)."""
        held = self.ctx.get(name, _MISSING)
        if held is not _MISSING and not isinstance(held, dict):
            return held
        if self.tree is None:
            self.tree = _nest(self.ctx)
        parts = name.split(".")
        node, filtered = self.tree, False
        for depth, part in enumerate(parts):
            if filtered:
                node = _filter_step(node, part)
            elif part == "*":
                node = (list(node.values()) if isinstance(node, dict)
                        else list(node) if isinstance(node, list) else [])
                filtered = True
            elif isinstance(node, dict):
                node = _get_ci(node, part, None, _exact(parts, depth))
            else:
                node = None
        return node

    def take(self, value=None):
        tok = self.peek()
        if tok[0] is None or (value is not None and tok[1] != value):
            raise ValueError(f"expected {value!r}, found {tok[1]!r}")
        self.i += 1
        return tok

    def parse(self):
        v = self.or_()
        if self.i != len(self.toks):
            raise ValueError(f"trailing tokens from {self.peek()[1]!r}")
        return v

    def _rhs(self, read, skipped):
        """Read one `&&`/`||` operand, unevaluated when `skipped`."""
        self.skip += skipped
        try:
            return read()
        finally:
            self.skip -= skipped

    def or_(self):
        v = self.and_()
        while self.peek() == ("op", "||"):
            self.take()
            rhs = self._rhs(self.and_, truthy(v))
            v = v if truthy(v) else rhs
        return v

    def and_(self):
        v = self.cmp()
        while self.peek() == ("op", "&&"):
            self.take()
            rhs = self._rhs(self.cmp, not truthy(v))
            v = rhs if truthy(v) else v
        return v

    def cmp(self):
        # `!` binds tighter than `==`/`!=` in GitHub's grammar -- `!a == b`
        # is `(!a) == b`, not `!(a == b)` -- so unary() must be resolved
        # before an equality operator is looked for, not the other way
        # around (MF-08).
        # Comparisons chain left to right: `a == b == c` is `(a == b) == c`.
        v = self.order()
        while self.peek() in (("op", "=="), ("op", "!=")):
            op = self.take()[1]
            eq = loose_eq(v, self.order())
            v = eq if op == "==" else not eq
        return v

    def order(self):
        # `<`/`<=`/`>`/`>=` bind tighter than `==`/`!=`, and looser than `!`.
        v = self.unary()
        while self.peek() in (("op", "<"), ("op", "<="), ("op", ">"),
                              ("op", ">=")):
            op = self.take()[1]
            v = loose_order(v, self.unary(), op)
        return v

    def unary(self):
        if self.peek() == ("op", "!"):
            self.take()
            return not truthy(self.unary())
        return self.primary()

    def call(self, name):
        """A `name(...)`: a string function, else a status function the
        caller modelled in its context under "<name>()". Never a guess."""
        self.take()
        args = []
        if self.peek() != ("op", ")"):
            args.append(self.or_())
            while self.peek() == ("op", ","):
                self.take()
                args.append(self.or_())
        self.take(")")
        fn = FUNCS.get(name.lower())
        if fn is not None:
            # Arity before the short-circuit skip: GitHub rejects a
            # bad-arity call when it parses the expression, on a side it
            # never evaluates too (code review of #954, round 14).
            try:
                inspect.signature(fn).bind(*args)
            except TypeError:
                raise ValueError(f"{name}() called with {len(args)} "
                                 f"argument(s)") from None
            if self.skip:
                return None
            return fn(*args)
        key = f"{name.lower()}()"
        if key in self.ctx:
            return self.ctx[key]
        raise ValueError(f"unsupported function {name}() -- model it in the "
                         f"context as {key!r} if this gate means to allow it")

    def primary(self):
        kind, val = self.take()
        if (kind, val) == ("op", "("):
            v = self.or_()
            self.take(")")
            return v
        if kind == "str":
            return val[1:-1].replace("''", "'")
        if kind == "num":
            # The runner reads a number token with ParseNumber and rejects
            # one it reads as NaN ('0X10', '0b1').
            n = str_to_num(val)
            if math.isnan(n):
                raise ValueError(f"unexpected number {val!r}")
            return n
        if kind == "name":
            if self.peek() == ("op", "("):
                return self.call(val)
            if val in ("true", "false"):
                return val == "true"
            if val == "null":
                return None
            if val in ("NaN", "Infinity"):
                return math.nan if val == "NaN" else math.inf
            if (self.known is not None and val not in self.ctx
                    and not val.lower().startswith(
                        tuple(k.lower() for k in self.known))):
                raise ValueError(f"unmodelled context reference {val!r}")
            return self.lookup(val)
        raise ValueError(f"unexpected token {val!r}")


def evaluate(expr, ctx, known=None):
    """An `if:` value (bare or ${{ }}-wrapped) -> its GitHub result."""
    s = expr.strip()
    m = re.fullmatch(r"\$\{\{(.*)\}\}", s, re.S)
    return Parser(m.group(1) if m else s, ctx, known).parse()


def evaluate_if(expr, ctx, known=None):
    """An `if:` -> whether the step runs (its result's truthiness)."""
    return truthy(evaluate(expr, ctx, known))


STATUS_FUNCS = ("success", "failure", "cancelled", "always")


def implicit_if(cond):
    """`if: cond` as GitHub evaluates it: an absent if: is success(), and
    one that CALLS no status function (read from its tokens, so
    `'always()'` inside a string literal is not a call) is wrapped in
    success() &&. Trimmed of white space and an optional ${{ }}."""
    expr = str(cond).strip() if cond not in (None, "") else "success()"
    m = re.fullmatch(r"\$\{\{(.*)\}\}", expr, re.S)
    expr = m.group(1) if m else expr
    toks = tokenize(expr)
    if any(kind == "name" and val.lower() in STATUS_FUNCS
           and i + 1 < len(toks) and toks[i + 1] == ("op", "(")
           for i, (kind, val) in enumerate(toks)):
        return expr
    return "success() && (" + expr + ")"


def segments(template):
    """A string field -> [("text", s) | ("expr", src), ...]. A `}}` inside a
    quoted literal does not end the expression, as on GitHub; an
    unterminated `${{` is a ValueError."""
    pieces, pos = [], 0
    while True:
        start = template.find("${{", pos)
        if start < 0:
            pieces.append(("text", template[pos:]))
            return pieces
        pieces.append(("text", template[pos:start]))
        j, quoted = start + 3, False
        while j < len(template):
            if template[j] == "'":
                quoted = not quoted
            elif not quoted and template.startswith("}}", j):
                break
            j += 1
        else:
            raise ValueError(f"unterminated ${{{{ in {template!r}")
        pieces.append(("expr", template[start + 3:j]))
        pos = j + 2


def interpolate(template, ctx, known=None):
    """A string field like run-name -> the string GitHub would render."""
    return "".join(s if kind == "text" else to_str(Parser(s, ctx, known).parse())
                   for kind, s in segments(template))


def evaluate_value(value, ctx, known=None):
    """A YAML value as GitHub reads it (a concurrency group, a
    cancel-in-progress): a non-string as itself, a string that is exactly
    one ${{ }}, with not even whitespace around it, as that expression's
    typed value, any other string as interpolate renders it."""
    if not isinstance(value, str):
        return value
    pieces = segments(value)
    exprs = [s for kind, s in pieces if kind == "expr"]
    if len(exprs) == 1 and all(s == "" for kind, s in pieces
                               if kind == "text"):
        return Parser(exprs[0], ctx, known).parse()
    return interpolate(value, ctx, known)


if __name__ == "__main__":
    # MF-08: `!` binds tighter than `==` -- `!a == b` is `(!a) == b`, never
    # `!(a == b)`. `!a` is `False`; `False == 'failure'` is `False`.
    assert evaluate("!a == b", {"a": "skipped", "b": "failure"}) is False
    # Code review of #940: fromJSON and the ordering operators, which bind
    # tighter than `==`; `==` on strings ignores case.
    assert evaluate("fromJSON(a) >= fromJSON(b)", {"a": "5", "b": "5"}) is True
    assert evaluate("fromJSON(a) < fromJSON(b)", {"a": "10", "b": "9"}) is False
    assert evaluate("a < b == true", {"a": "1", "b": "2"}) is True
    assert evaluate("fromJSON('[1]')", {}) == [1.0]
    assert evaluate("a == 'TRUE'", {"a": "true"}) is True
    # contains() on an array is element equality, not a substring of it.
    assert evaluate("contains(fromJSON('[\"ab\"]'), 'a')", {}) is False
    assert evaluate("contains(fromJSON('[\"ab\"]'), 'AB')", {}) is True
    # Code review of #954: `&&`/`||` stop as GitHub's do, so a guarded
    # fromJSON of an unset output does not fail the evaluation.
    assert evaluate("a == 'true' || fromJSON(b) >= 1", {"a": "true"}) is True
    assert evaluate("a == 'x' && fromJSON(b)", {"a": "y"}) is False
    assert evaluate("startsWith(a, '[') && fromJSON(a) || a",
                    {"a": "ubuntu-latest"}) == "ubuntu-latest"
    for bad, known in (("env.X == 'y'", ("steps.",)), ("fromJSON('[')", None),
                       ("true || env.X", ("steps.",)),
                       ("false && nope()", None),
                       # A bad-arity call is a ValueError, never a TypeError.
                       ("startsWith(a)", None), ("fromJSON()", None),
                       ("false && startsWith(a)", None),
                       ("true || fromJSON()", None)):
        try:
            evaluate(bad, {}, known)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{bad!r} must be a ValueError")
    # A fromJSON array or object compares as NaN -- false, never a crash.
    assert evaluate("fromJSON(a) == 1", {"a": '[{"k":1}]'}) is False
    assert evaluate("fromJSON(a) < 1", {"a": '{"k":1}'}) is False
    assert evaluate("contains(fromJSON(a), 1)", {"a": '[{"k":1}]'}) is False
    # Arrays and objects are equal only as the same instance.
    assert evaluate("fromJSON('[1]') == fromJSON('[1]')", {}) is False
    print("wc_gha_expr self-test: ok")
