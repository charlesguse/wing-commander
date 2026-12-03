#!/usr/bin/env python3
"""Validate a board-loop review finding against
board-review-finding.schema.json (specs/057-autonomous-board-loop,
contracts/review-and-findings.md, research.md D11).

WHY THIS EXISTS
---------------
The reviewer's fenced `wing-commander-review-findings` block is agent
output, never trusted directly (FR-028/FR-031): each entry is validated
here before it can drive a fixer follow-up commit or an out-of-scope
filing. A malformed entry is dropped and logged, never defaulted or
guessed (matching spec 056's D5/D11 discipline).

Distinct from `.github/schemas/stage-finding.schema.json`
(verify-stage-finding-schema.py): this schema's items carry an additional
required field, `in_scope`, the datum FR-033's open-finding count is
computed from without parsing prose (research.md D11). This validator is a
small hand-written checker (D5-style, no third-party JSON Schema library)
that walks the checked-in schema document itself at import time, so the
schema and the checker cannot drift apart the way a second literal could.

WHAT IT COVERS
--------------
Just enough of JSON Schema draft 2020-12 to express this one document:
object (required/additionalProperties/properties), array
(minItems/items), and string (maxLength, pattern). Not a general-purpose
validator.

TITLE CLIP (#889)
----------------
`admit_finding()` is what the three consumers (spec-pr-review.yml,
lifecycle-review-gate.yml, board-loop.yml) apply to each finding. A
finding whose only schema violation is a title longer than the schema's
title maxLength is kept, its title clipped to the limit and ending in an
ellipsis; every other violation still rejects it, exactly as
`validate_finding()` does. The consumers log each clip with the original
length and post `clipped_titles_note()` in the round's review body.

It also checks every reviewer prompt under .github/workflows/ and
.github/actions/ that asks for a `wing-commander-review-findings` block: the prompt's example title must
state the schema's title maxLength ("at most 120 characters"), so the
agent is told the limit its output is held to (#889).
"""
import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_schema_pattern import python_pattern  # noqa: E402

SCHEMA_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "schemas",
    "board-review-finding.schema.json")

with open(SCHEMA_PATH, encoding="utf-8") as _fh:
    SCHEMA = json.load(_fh)
ITEM_SCHEMA = SCHEMA["items"]
TITLE_MAX_LENGTH = ITEM_SCHEMA["properties"]["title"]["maxLength"]
# The item schema with the title's maxLength removed: admit_finding() holds
# an over-long title to every other rule (type, pattern) unclipped, so the
# clip can never cut off the part of a title that breaks another rule.
ITEM_SCHEMA_UNBOUNDED_TITLE = dict(ITEM_SCHEMA, properties=dict(
    ITEM_SCHEMA["properties"],
    title=dict((k, v) for k, v in ITEM_SCHEMA["properties"]["title"].items()
               if k != "maxLength")))
ELLIPSIS = "\u2026"


def _validate_string(value, spec, where):
    if not isinstance(value, str):
        return "{0} must be a string, got {1}".format(where, type(value).__name__)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        # #583: a lone surrogate (JSON "\ud800") parses but cannot be
        # written back out as UTF-8.
        return "{0} is not valid Unicode text (a lone surrogate; it is {1} character(s) long)".format(
            where, len(value))
    max_length = spec.get("maxLength")
    if max_length is not None and len(value) > max_length:
        return "{0} must be at most {1} character(s) long (it is {2})".format(
            where, max_length, len(value))
    pattern = spec.get("pattern")
    if pattern is not None and re.search(python_pattern(pattern), value) is None:
        return "{0} does not match the required pattern {1!r} (it is {2} character(s) long)".format(
            where, pattern, len(value))
    return None


def _validate_boolean(value, where):
    if not isinstance(value, bool):
        return "{0} must be a boolean, got {1}".format(where, type(value).__name__)
    return None


def _validate_integer(value, spec, where):
    # bool is an int subclass in Python; JSON true is not an integer.
    if isinstance(value, bool) or not isinstance(value, int):
        return "{0} must be an integer, got {1}".format(where, type(value).__name__)
    minimum = spec.get("minimum")
    if minimum is not None and value < minimum:
        return "{0} must be at least {1}, got {2}".format(where, minimum, value)
    return None


def _validate_array(value, spec, where):
    if not isinstance(value, list):
        return "{0} must be an array, got {1}".format(where, type(value).__name__)
    min_items = spec.get("minItems")
    if min_items is not None and len(value) < min_items:
        return "{0} must have at least {1} item(s), got {2}".format(
            where, min_items, len(value))
    items_spec = spec.get("items")
    if items_spec is not None:
        for i, item in enumerate(value):
            err = _validate_value(item, items_spec, "{0}[{1}]".format(where, i))
            if err:
                return err
    return None


def _validate_object(value, spec, where):
    if not isinstance(value, dict):
        return "{0} must be an object, got {1}".format(where, type(value).__name__)
    for field in spec.get("required", []):
        if field not in value:
            return "{0}.{1} is missing".format(where, field)
    properties = spec.get("properties", {})
    if spec.get("additionalProperties") is False:
        extra = sorted(set(value.keys()) - set(properties.keys()))
        if extra:
            return "{0} has field(s) not allowed by the schema: {1}".format(where, extra)
    for field, field_spec in properties.items():
        if field in value:
            err = _validate_value(value[field], field_spec, "{0}.{1}".format(where, field))
            if err:
                return err
    return None


def _validate_value(value, spec, where):
    kind = spec.get("type")
    if kind == "object":
        return _validate_object(value, spec, where)
    if kind == "array":
        return _validate_array(value, spec, where)
    if kind == "string":
        return _validate_string(value, spec, where)
    if kind == "boolean":
        return _validate_boolean(value, where)
    if kind == "integer":
        return _validate_integer(value, spec, where)
    return None


def validate_finding(obj, item_schema=ITEM_SCHEMA):
    """-> (True, "") if `obj` conforms to board-review-finding.schema.json's
    item shape, else (False, reason) naming the first field that failed
    and, for a string, its length (never its text)."""
    if not isinstance(obj, dict):
        return False, "finding must be a JSON object, got {0}".format(type(obj).__name__)
    # spec 116 FR-005: an invalid optional `line` makes the finding
    # unattributable, never rejects it -- dropping a real in-scope finding
    # over its line number could leave a round reading clean. The bad line
    # is removed from `obj` in place, so the caller keeps the finding
    # without it.
    if "line" in obj and _validate_value(
            obj["line"], ITEM_SCHEMA["properties"]["line"], "finding.line"):
        del obj["line"]
    err = _validate_value(obj, item_schema, "finding")
    if err:
        return False, err
    return True, ""


def clip_title(title, limit=TITLE_MAX_LENGTH):
    """`title` cut to at most `limit` characters (code points, as the
    schema's maxLength counts them), ending in an ellipsis when cut. Python
    slices whole code points, so a multi-byte character is never split."""
    if len(title) <= limit:
        return title
    return title[:limit - len(ELLIPSIS)] + ELLIPSIS


def admit_finding(obj):
    """-> (ok, reason, clipped_from): what a consumer applies to each
    reviewer finding (#889).

    As validate_finding(), except that a finding whose ONLY violation is a
    title over the schema's maxLength is kept, with `obj["title"]` clipped
    in place by clip_title(); `clipped_from` is then the title's original
    length, else None. The over-long title is held to every other rule
    before it is clipped, and any other violation rejects the finding."""
    title = obj.get("title") if isinstance(obj, dict) else None
    if not isinstance(title, str) or len(title) <= TITLE_MAX_LENGTH:
        ok, reason = validate_finding(obj)
        return ok, reason, None
    ok, reason = validate_finding(obj, ITEM_SCHEMA_UNBOUNDED_TITLE)
    if not ok:
        return False, reason, None
    obj["title"] = clip_title(title)
    ok, reason = validate_finding(obj)
    return ok, reason, (len(title) if ok else None)


def clip_log_line(original_length):
    """The log line a consumer prints for one clipped title (its length,
    never its text)."""
    return ("a finding title was {0} characters, over the schema's {1}-character "
            "limit; it was clipped to {1} and the finding kept".format(
                original_length, TITLE_MAX_LENGTH))


def clipped_titles_note(lengths):
    """The one-line note a round's review body carries when any title was
    clipped, or "" when none was. `lengths` is the original lengths."""
    lengths = [n for n in lengths if isinstance(n, int) and not isinstance(n, bool)]
    if not lengths:
        return ""
    return ("{0} finding title(s) were longer than the schema's {1}-character limit "
            "({2} characters) and were clipped to it, ending in \u2026; the findings "
            "were kept.".format(len(lengths), TITLE_MAX_LENGTH,
                                ", ".join(str(n) for n in lengths)))


# ----------------------------------------------------------------------------
# Prompt check: every reviewer prompt that asks for a
# `wing-commander-review-findings` block states the schema's title limit.
# The schema is the limit's one home; a prompt that leaves the limit out
# gets titles over it, and each one fails a spec-pr-review round outright
# (four rounds in a row on 2026-12-03, #889) or is dropped by the
# lifecycle review gate and the board loop. The prompt names the number as
# a literal, so this check holds it equal to the schema's maxLength: a
# change to either without the other turns Gate 85 red.
# ----------------------------------------------------------------------------
GITHUB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
FINDINGS_FENCE = "```wing-commander-review-findings"
_PROMPT_TITLE_LIMIT_RE = re.compile(r'"title":\s*"[^"\n]*\bat most (\d+) characters\b')
# A file that parses the reviewer's block (the workflow step that reads the
# agent's output) carries its own prompt, so it must hold at least one fence
# this check recognised; otherwise a prompt whose fence line drifted from
# the exact form above, or that moved out of the scanned files, would drop
# out of the check while the other prompts kept it green.
_FINDINGS_CONSUMER_RE = re.compile(
    r'extract_fenced_json\([^)]*["\']wing-commander-review-findings["\']')
# A file that parses the block admits each finding through admit_finding()
# (#889), the clip's one home: a consumer that called validate_finding()
# itself would fail or drop a finding over its title's length alone. Only
# a call before any `#` on its line counts: every consumer also names
# admit_finding() in a comment, which must not stand in for the call.
_ADMIT_CALL_RE = re.compile(r'^[^#\n]*\badmit_finding\(', re.MULTILINE)


def prompt_title_limit_errors(text, label, limit=TITLE_MAX_LENGTH):
    """-> (fences_seen, [error, ...]) for every findings fence in `text`
    whose example `title` does not say "at most <limit> characters"."""
    lines = text.splitlines()
    seen = 0
    errors = []
    for i, line in enumerate(lines):
        if line.strip() != FINDINGS_FENCE:
            continue
        seen += 1
        block = []
        for nxt in lines[i + 1:]:
            if nxt.strip() == "```":
                break
            block.append(nxt)
        match = _PROMPT_TITLE_LIMIT_RE.search("\n".join(block))
        if match is None:
            errors.append("{0}:{1}: the findings block's example title does not "
                          "state the limit (\"at most {2} characters\")".format(label, i + 1, limit))
        elif int(match.group(1)) != limit:
            errors.append("{0}:{1}: the findings block's example title states "
                          "{2} characters, the schema's title maxLength is {3}".format(
                              label, i + 1, match.group(1), limit))
    return seen, errors


def _prompt_files(github_dir):
    """Every workflow and every composite action under `github_dir`: a
    reviewer prompt moved into a composite (CLAUDE.md's single-home rule)
    is still checked."""
    found = []
    for pattern in ("workflows/*.yml", "workflows/*.yaml",
                    "actions/**/*.yml", "actions/**/*.yaml"):
        found.extend(glob.glob(os.path.join(github_dir, pattern), recursive=True))
    return sorted(set(found))


def check_prompts(github_dir=GITHUB_DIR):
    """-> [error, ...] over every workflow and composite action; no
    findings fence at all is an error too, so the check cannot pass by
    matching nothing."""
    seen = 0
    errors = []
    for path in _prompt_files(github_dir):
        label = os.path.relpath(path, github_dir)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        n, errs = prompt_title_limit_errors(text, label)
        seen += n
        errors.extend(errs)
        if n == 0 and _FINDINGS_CONSUMER_RE.search(text):
            errors.append("{0}: parses a wing-commander-review-findings block but "
                          "holds no line that is exactly {1} -- its prompt was not "
                          "checked for the title limit".format(label, FINDINGS_FENCE))
        if _FINDINGS_CONSUMER_RE.search(text) and not _ADMIT_CALL_RE.search(text):
            errors.append("{0}: parses a wing-commander-review-findings block but "
                          "never calls admit_finding() -- its findings miss the "
                          "title clip (#889)".format(label))
    if seen == 0:
        errors.append("no ```wing-commander-review-findings prompt found under "
                      "{0} -- the prompt check matched nothing".format(github_dir))
    return errors


_PROMPT_MUTANTS = (
    # (label, example title line, expected to pass)
    ("states-the-limit", '[{"title": "one line, at most %d characters", "what": "x",' % TITLE_MAX_LENGTH, True),
    ("no-limit", '[{"title": "one line", "what": "x",', False),
    ("wrong-limit", '[{"title": "one line, at most %d characters", "what": "x",' % (TITLE_MAX_LENGTH + 80), False),
    ("limit-outside-title", '[{"title": "one line", "what": "at most %d characters",' % TITLE_MAX_LENGTH, False),
)


def _composite_prompt_self_test():
    """A prompt in a composite action is checked like one in a workflow:
    a tree whose only unstated limit sits in actions/x/action.yml must be
    rejected, naming that file."""
    import tempfile
    good = "{0}\n[{{\"title\": \"one line, at most {1} characters\"}}]\n```\n".format(
        FINDINGS_FENCE, TITLE_MAX_LENGTH)
    unstated = "{0}\n[{{\"title\": \"one line\"}}]\n```\n".format(FINDINGS_FENCE)
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, "workflows"))
        os.makedirs(os.path.join(root, "actions", "x"))
        with open(os.path.join(root, "workflows", "ok.yml"), "w", encoding="utf-8") as fh:
            fh.write(good)
        with open(os.path.join(root, "actions", "x", "action.yml"), "w", encoding="utf-8") as fh:
            fh.write(unstated)
        errors = check_prompts(root)
    want = os.path.join("actions", "x", "action.yml")
    if len(errors) == 1 and errors[0].startswith(want + ":"):
        print("[ok] prompt mutant composite-action: rejected ({0})".format(errors[0]))
        return 0
    print("[FAIL] prompt mutant composite-action: expected one rejection naming "
          "{0}, got {1}".format(want, errors or "pass"))
    return 1


def _consumer_prompt_self_test():
    """A file that parses the findings block but whose prompt fence the
    check does not recognise (here, a drifted fence line) is rejected,
    naming that file, even though another prompt states the limit."""
    import tempfile
    good = "{0}\n[{{\"title\": \"one line, at most {1} characters\"}}]\n```\n".format(
        FINDINGS_FENCE, TITLE_MAX_LENGTH)
    drifted = ("Reply with {0} json\n[{{\"title\": \"one line\"}}]\n```\n"
               "parsed, err = extract_fenced_json(text, \"wing-commander-review-findings\")\n"
               "ok, reason, clipped_from = admit_finding(item)\n"
               ).format(FINDINGS_FENCE)
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, "workflows"))
        with open(os.path.join(root, "workflows", "ok.yml"), "w", encoding="utf-8") as fh:
            fh.write(good)
        with open(os.path.join(root, "workflows", "drifted.yml"), "w", encoding="utf-8") as fh:
            fh.write(drifted)
        errors = check_prompts(root)
    want = os.path.join("workflows", "drifted.yml")
    if len(errors) == 1 and errors[0].startswith(want + ":"):
        print("[ok] prompt mutant unrecognised-fence: rejected ({0})".format(errors[0]))
        return 0
    print("[FAIL] prompt mutant unrecognised-fence: expected one rejection naming "
          "{0}, got {1}".format(want, errors or "pass"))
    return 1


def _consumer_admit_self_test():
    """A file that parses the findings block and validates each finding
    with validate_finding() instead of admit_finding() is rejected, naming
    that file: its findings would miss the title clip (#889). So is one
    that names admit_finding() only in a comment."""
    import tempfile
    consumer = ("{0}\n[{{\"title\": \"one line, at most {1} characters\"}}]\n```\n"
                "parsed, err = extract_fenced_json(text, \"wing-commander-review-findings\")\n"
                "{{call}}\n").format(FINDINGS_FENCE, TITLE_MAX_LENGTH)
    bad = 0
    for call, expect_ok in (("ok, reason, clipped_from = admit_finding(item)", True),
                            ("ok, reason = validate_finding(item)", False),
                            ("# admit_finding() admits each finding\n"
                             "ok, reason = validate_finding(item)", False)):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "workflows"))
            with open(os.path.join(root, "workflows", "consumer.yml"), "w", encoding="utf-8") as fh:
                fh.write(consumer.replace("{call}", call))
            errors = check_prompts(root)
        ok = not errors
        want = os.path.join("workflows", "consumer.yml")
        if ok != expect_ok or (errors and not errors[0].startswith(want + ":")):
            bad += 1
            print("[FAIL] consumer mutant {0!r}: expected {1}, got {2}".format(
                call, "pass" if expect_ok else "a rejection naming " + want, errors or "pass"))
        else:
            print("[ok] consumer mutant {0!r}: {1}".format(
                call, "passes" if ok else "rejected ({0})".format(errors[0])))
    return bad


def prompt_self_test():
    bad = (_composite_prompt_self_test() + _consumer_prompt_self_test()
           + _consumer_admit_self_test())
    for label, title_line, expect_ok in _PROMPT_MUTANTS:
        text = "          prompt: |\n            {0}\n            {1}\n            ```\n".format(
            FINDINGS_FENCE, title_line)
        seen, errors = prompt_title_limit_errors(text, label)
        ok = seen == 1 and not errors
        if ok != expect_ok:
            bad += 1
            print("[FAIL] prompt mutant {0}: expected {1}, got {2}".format(
                label, "pass" if expect_ok else "rejection", errors or "pass"))
        else:
            print("[ok] prompt mutant {0}: {1}".format(
                label, "passes" if ok else "rejected ({0})".format(errors[0])))
    for err in check_prompts():
        bad += 1
        print("[FAIL] {0}".format(err))
    if not bad:
        print("[ok] every reviewer prompt under .github/workflows/ and "
              ".github/actions/ states the schema's title limit ({0} "
              "characters)".format(TITLE_MAX_LENGTH))
    return bad


# ----------------------------------------------------------------------------
# Self-test: one well-formed finding (validates) and one per omitted
# required field (title, what, evidence.file_paths, in_scope,
# fingerprint_basis) -- each rejected with the missing field named
# (FR-064's own bullet-5 enumeration for this gate), plus two titles that
# are not a single line (#583): an embedded LF, and a trailing LF alone;
# and a lone surrogate in `what`, which cannot be encoded as UTF-8; plus
# spec 116's optional `line`: present and valid, and zero or not an
# integer -- both kept, with the bad line dropped (FR-005). Every fixture
# goes through admit_finding(), the consumers' path, so the title clip
# (#889) is covered too: an over-long title (ASCII, and multi-byte with an
# astral character) is kept and clipped (`-clipped.json`), a title at
# exactly the limit is untouched, and an over-long title beside a missing
# `what`, or with a control character past the clip point, is rejected.
# ----------------------------------------------------------------------------
FIXTURES_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "tests", "board-review-finding-schema")


def _fixture_files():
    if not os.path.isdir(FIXTURES_DIR):
        return []
    found = sorted(glob.glob(os.path.join(FIXTURES_DIR, "*.json")))
    if len(found) != 18:
        sys.exit("::error::board-review-finding-schema: expected exactly 18 "
                 "fixtures under {0}, found {1} -- a fixture was added or "
                 "removed without updating this pin.".format(FIXTURES_DIR, len(found)))
    return found


def _clip_problem(name, ok, finding, original, clipped_from):
    """-> a problem with a fixture's title clip (#889), or None. A
    `valid-*-clipped.json` fixture must be kept with its title clipped to
    exactly the limit: the original's leading characters, then the
    ellipsis, valid UTF-8, and clipped_from its original length. Every
    other kept fixture keeps its title byte for byte."""
    if not ok:
        return None
    title = finding.get("title")
    if name.endswith("-clipped.json"):
        if clipped_from != len(original) or len(original) <= TITLE_MAX_LENGTH:
            return "expected a clip from {0} characters, got clipped_from={1!r}".format(
                len(original), clipped_from)
        if len(title) != TITLE_MAX_LENGTH or not title.endswith(ELLIPSIS):
            return "clipped title is {0} characters, expected {1} ending in {2!r}: {3!r}".format(
                len(title), TITLE_MAX_LENGTH, ELLIPSIS, title[-8:])
        if not original.startswith(title[:-len(ELLIPSIS)]):
            return "clipped title is not the original's leading characters"
        try:
            title.encode("utf-8").decode("utf-8")
        except UnicodeError:
            return "clipped title is not valid UTF-8"
        return None
    if clipped_from is not None or title != original:
        return "expected the title untouched, got clipped_from={0!r}".format(clipped_from)
    return None


def self_test():
    bad = 0
    total = 0
    for path in _fixture_files():
        total += 1
        name = os.path.basename(path)
        expect_valid = name.startswith("valid-")
        with open(path, encoding="utf-8") as fh:
            finding = json.load(fh)
        original_title = finding.get("title") if isinstance(finding, dict) else None
        ok, reason, clipped_from = admit_finding(finding)
        clip_problem = expect_valid and _clip_problem(name, ok, finding, original_title, clipped_from)
        if clip_problem:
            bad += 1
            print("[FAIL] {0}: {1}".format(name, clip_problem))
            continue
        if ok and name.endswith("-dropped.json") and "line" in finding:
            bad += 1
            print("[FAIL] {0}: expected its invalid line dropped, still {1!r}".format(
                name, finding["line"]))
            continue
        if expect_valid and not ok:
            bad += 1
            print("[FAIL] {0}: expected valid, got: {1}".format(name, reason))
        elif not expect_valid and ok:
            bad += 1
            print("[FAIL] {0}: expected rejection, but validated cleanly".format(name))
        else:
            print("[ok] {0}: {1}".format(
                name, "valid" if ok else "rejected ({0})".format(reason)))
    if total == 0:
        print("[FAIL] no fixtures found under {0}".format(FIXTURES_DIR))
        return 1
    # The fixture count covers the fixtures alone; the prompt check reports
    # its own failures above, so they never show up as a failed fixture.
    print("verify-board-review-finding-schema self-test: {0}/{1} fixtures "
          "behaved as specified.".format(total - bad, total))
    prompt_bad = prompt_self_test()
    return 1 if bad or prompt_bad else 0


def main():
    parser = argparse.ArgumentParser(
        description="Validate a board-loop review finding against "
                    "board-review-finding.schema.json")
    parser.add_argument("files", nargs="*")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        return self_test()

    files = args.files
    if not files:
        print("usage: verify-board-review-finding-schema.py <finding.json> "
              "[...] | --self-test", file=sys.stderr)
        return 2
    failures = 0
    for path in files:
        with open(path, encoding="utf-8") as fh:
            finding = json.load(fh)
        ok, reason = validate_finding(finding)
        if ok:
            print("[ok] {0}: valid".format(path))
        else:
            print("::error::{0}: {1}".format(path, reason))
            failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
