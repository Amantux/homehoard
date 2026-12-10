#!/usr/bin/env python3
"""Validate docs/fix-ledger.yaml against the documented strict subset.

The ledger is the single memory of the "Fix PR #N of idea M" fix loop; its
header comments define the schema. This checker enforces that subset plus the
two acceptance invariants mechanically, so a bad edit cannot slip through:

  * every ``(idea, pr)`` key is unique across entries;
  * every entry with ``status: stalled`` names a reason in ``last_failure``.

    python3 tools/check_fix_ledger.py             # check docs/fix-ledger.yaml
    python3 tools/check_fix_ledger.py other.yaml  # check a copy

Exit 0 when clean — including when the ledger file is absent, because
deleting it is the documented undo of the fix-loop feature. Exit 1 on
violations: one line-numbered error per violation, then a summary.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER = REPO_ROOT / "docs" / "fix-ledger.yaml"

# The entry keys (exactly these) and the only statuses allowed, per the
# schema documented in the ledger's header comments.
ENTRY_KEYS = ("idea", "pr", "fingerprint", "attempts", "status", "last_failure")
STATUSES = ("open", "merged", "stalled")

_KEY_VALUE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:\s+(.*))?$")
_ENTRY_START_RE = re.compile(r"^([ ]*)- (.*)$")
_INT_RE = re.compile(r"^-?[0-9]+$")

_UNPARSEABLE = object()  # a scalar failed to parse; the error is already recorded


def _match_key_value(text):
    """Match ``key: value`` — the only line form the subset supports.

    Returns ``(key, value)`` with the value right-stripped (trailing spaces
    are not part of a plain scalar), ``value=None`` for a bare ``key:``, or
    ``None`` when the line is not a key/value pair.
    """
    m = _KEY_VALUE_RE.match(text)
    if not m:
        return None
    value = m.group(2)
    return m.group(1), None if value is None else value.rstrip()


def _parse_scalar(text, lineno, errors):
    """Parse one single-line scalar per the documented subset.

    ``text`` is everything after ``key: `` (or None for a bare ``key:``).
    Quoted contents are taken literally — no escape processing. Returns the
    Python value, or ``_UNPARSEABLE`` after recording an error.
    """
    if text is None or text == "":
        # A bare ``key:`` is an empty value. The type checks downstream
        # reject it wherever a value is required, and it is legal for
        # ``fixes:``, which opens a block list.
        return ""
    if text[0] in "&*":
        errors.append((lineno, f"anchor/alias syntax is not supported: {text!r}"))
        return _UNPARSEABLE
    if text[0] in "[{":
        errors.append((lineno, "flow syntax is not supported "
                               f"(single-line scalars only): {text!r}"))
        return _UNPARSEABLE
    if text[0] in "|>":
        errors.append((lineno, "block scalar is not supported "
                               f"(single-line scalars only): {text!r}"))
        return _UNPARSEABLE
    if text == "null":
        return None
    if _INT_RE.match(text):
        return int(text)
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    if text[0] in "'\"":
        errors.append((lineno, f"unterminated quoted string: {text!r}"))
        return _UNPARSEABLE
    return text


def _record_entry_key(vals, key, value, lineno, entry_no, errors):
    """Add one ``key: value`` pair to an entry, checking key legality."""
    if key not in ENTRY_KEYS:
        errors.append((lineno, f"unknown key '{key}' in entry #{entry_no} "
                               f"(entry keys are exactly: {', '.join(ENTRY_KEYS)})"))
        return
    if key in vals:
        errors.append((lineno, f"duplicate key '{key}' within entry #{entry_no} "
                               f"(first seen on line {vals[key][1]})"))
        return
    parsed = _parse_scalar(value, lineno, errors)
    if parsed is not _UNPARSEABLE:
        vals[key] = (parsed, lineno)


def check(path: Path) -> int:
    if not path.exists():
        print(f"note: no fix ledger at {path}; nothing to validate. Deleting "
              f"docs/fix-ledger.yaml is the documented undo of the fix-loop "
              f"feature, so this is not an error.")
        return 0
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return 1

    lines = text.splitlines()
    errors = []  # (lineno, message); lineno 0 means file-level
    entries = []  # {"line": int, "vals": {key: (value, lineno)}}
    top_seen = {}  # top-level key -> lineno
    schema_version = None
    fixes_line = None
    fixes_empty = False

    i, n = 0, len(lines)
    while i < n:
        raw = lines[i]
        lineno = i + 1
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        lead = raw[: len(raw) - len(raw.lstrip())]
        if "\t" in lead:
            errors.append((lineno,
                           "tab indentation is not supported in the ledger subset"))
            i += 1
            continue

        # Top-level ``key: value`` — must start at column 0.
        kv = _match_key_value(raw) if not lead else None
        if kv is not None:
            key, value = kv
            if key in top_seen:
                errors.append((lineno, f"duplicate top-level key '{key}' "
                                       f"(first seen on line {top_seen[key]})"))
                i += 1
                continue
            top_seen[key] = lineno
            if key == "schema_version":
                parsed = _parse_scalar(value, lineno, errors)
                if parsed is not _UNPARSEABLE:
                    if isinstance(parsed, int):
                        schema_version = parsed
                    else:
                        errors.append((lineno, "schema_version must be an integer, "
                                               f"got {parsed!r}"))
            elif key == "fixes":
                if value == "[]":
                    # The empty-list sentinel, legal only while the ledger
                    # is empty (documented in the header comments).
                    fixes_line, fixes_empty = lineno, True
                elif value is not None and value[0] in "[{":
                    errors.append((lineno, "flow syntax is not supported for "
                                           "fixes: (use a block list, or the "
                                           "empty-list sentinel [])"))
                elif value is not None:
                    errors.append((lineno, "fixes: expects a block list of "
                                           "entries, not a scalar value"))
                else:
                    fixes_line = lineno
            else:
                errors.append((lineno, f"unknown top-level key '{key}' (the "
                                       f"subset allows only schema_version and fixes)"))
            i += 1
            continue

        # One ``fixes:`` list entry: ``- idea: ...`` then aligned keys.
        entry = _ENTRY_START_RE.match(raw)
        if entry is not None and fixes_line is not None and not fixes_empty:
            key_col = len(entry.group(1)) + 2  # column of the first key
            vals = {}
            first = _match_key_value(entry.group(2))
            if first is None:
                errors.append((lineno, "expected 'key: value' on the entry's "
                                       f"first line: {entry.group(2).strip()!r}"))
            else:
                _record_entry_key(vals, first[0], first[1], lineno,
                                  len(entries) + 1, errors)
            j = i + 1
            while j < n:
                raw2 = lines[j]
                lineno2 = j + 1
                s2 = raw2.strip()
                if not s2 or s2.startswith("#"):
                    j += 1
                    continue
                lead2 = raw2[: len(raw2) - len(raw2.lstrip())]
                if "\t" in lead2:
                    errors.append((lineno2, "tab indentation is not supported "
                                            "in the ledger subset"))
                    j += 1
                    continue
                indent2 = len(lead2)
                if indent2 == key_col:
                    kv2 = _match_key_value(s2)
                    if kv2 is None:
                        errors.append((lineno2, "expected 'key: value' (a bare "
                                                "continuation line is a "
                                                "multi-line value, which the "
                                                f"subset does not support): {s2!r}"))
                    else:
                        _record_entry_key(vals, kv2[0], kv2[1], lineno2,
                                          len(entries) + 1, errors)
                    j += 1
                elif indent2 > key_col:
                    errors.append((lineno2, "nesting beyond one level under an "
                                            f"entry is not supported: {s2!r}"))
                    j += 1
                else:
                    break  # shallower indent: entry ends; re-read the line
            entries.append({"line": lineno, "vals": vals})
            i = j
            continue

        # Structural fallthrough: stray indentation, garbage, or a dash
        # outside a non-empty fixes block.
        if lead and _KEY_VALUE_RE.match(stripped) is not None:
            errors.append((lineno, "unexpected indentation (top-level keys "
                                   "start at column 0; entry keys align under "
                                   f"the first key after '-'): {stripped!r}"))
        else:
            errors.append((lineno, "unexpected line (expected a top-level key "
                                   f"or a '- idea: ...' fixes entry): {stripped!r}"))
        i += 1

    if "schema_version" not in top_seen:
        errors.append((0, "missing top-level key 'schema_version'"))
    if fixes_line is None:
        errors.append((0, "missing top-level key 'fixes'"))

    for idx, entry in enumerate(entries, start=1):
        vals = entry["vals"]
        line = entry["line"]
        idea = vals.get("idea", (None, 0))[0]
        pr = vals.get("pr", (None, 0))[0]
        ctx = f"entry #{idx} (line {line}"
        if isinstance(idea, int) and isinstance(pr, int):
            ctx += f", idea={idea}, pr={pr}"
        ctx += ")"

        missing = [k for k in ENTRY_KEYS if k not in vals]
        if missing:
            errors.append((line, f"{ctx} is missing required key(s): "
                                 f"{', '.join(missing)}"))
        for key in ("idea", "pr", "attempts"):
            if key in vals and not isinstance(vals[key][0], int):
                errors.append((vals[key][1], f"{ctx}: '{key}' must be an "
                                             f"integer, got {vals[key][0]!r}"))
        if ("attempts" in vals and isinstance(vals["attempts"][0], int)
                and vals["attempts"][0] < 1):
            errors.append((vals["attempts"][1], f"{ctx}: 'attempts' must be "
                                                f">= 1, got {vals['attempts'][0]}"))
        if "fingerprint" in vals:
            value = vals["fingerprint"][0]
            if not isinstance(value, str) or not value:
                errors.append((vals["fingerprint"][1], f"{ctx}: 'fingerprint' "
                                                       f"must be a non-empty string, "
                                                       f"got {value!r}"))
        if "status" in vals and vals["status"][0] not in STATUSES:
            errors.append((vals["status"][1], f"{ctx}: 'status' must be one of "
                                              f"{', '.join(STATUSES)}, got "
                                              f"{vals['status'][0]!r}"))
        if "last_failure" in vals:
            value = vals["last_failure"][0]
            if value is not None and (not isinstance(value, str) or not value):
                errors.append((vals["last_failure"][1], f"{ctx}: 'last_failure' "
                                                        f"must be null or a "
                                                        f"non-empty string, got "
                                                        f"{value!r}"))

    # Invariant (a): every (idea, pr) key is unique across entries.
    seen = {}
    for idx, entry in enumerate(entries, start=1):
        idea = entry["vals"].get("idea", (None, 0))[0]
        pr = entry["vals"].get("pr", (None, 0))[0]
        if not (isinstance(idea, int) and isinstance(pr, int)):
            continue
        if (idea, pr) in seen:
            first_idx, first_line = seen[(idea, pr)]
            errors.append((entry["line"], f"duplicate fix key (idea={idea}, "
                                          f"pr={pr}): entry #{idx} (line "
                                          f"{entry['line']}) repeats entry "
                                          f"#{first_idx} (line {first_line})"))
        else:
            seen[(idea, pr)] = (idx, entry["line"])

    # Invariant (b): a stalled entry must name why the attempt died.
    for idx, entry in enumerate(entries, start=1):
        if entry["vals"].get("status", (None, 0))[0] != "stalled":
            continue
        last_failure = entry["vals"].get("last_failure")
        if last_failure is None or not (isinstance(last_failure[0], str)
                                        and last_failure[0]):
            idea = entry["vals"].get("idea", (None, 0))[0]
            pr = entry["vals"].get("pr", (None, 0))[0]
            extra = (f", idea={idea}, pr={pr}"
                     if isinstance(idea, int) and isinstance(pr, int) else "")
            errors.append((entry["line"], f"entry #{idx} (line {entry['line']}"
                                          f"{extra}) has status 'stalled' but "
                                          f"no non-empty last_failure: a stalled "
                                          f"entry must name why the attempt died"))

    if errors:
        for lineno, msg in errors:
            loc = f"{path}:{lineno}" if lineno else str(path)
            print(f"{loc}: {msg}", file=sys.stderr)
        print(f"fix-ledger: {len(errors)} violation(s) in {path}", file=sys.stderr)
        print("The schema is documented in the ledger's header comments; fix "
              "the lines above, then re-run:\n"
              "  python3 tools/check_fix_ledger.py", file=sys.stderr)
        return 1

    entry_word = "entry" if len(entries) == 1 else "entries"
    print(f"fix-ledger OK: {path} (schema_version {schema_version}, "
          f"{len(entries)} {entry_word})")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ledger", nargs="?", default=None,
                        help=f"path to the ledger file "
                             f"(default: {DEFAULT_LEDGER})")
    args = parser.parse_args(argv)
    path = Path(args.ledger) if args.ledger else DEFAULT_LEDGER
    return check(path)


if __name__ == "__main__":
    sys.exit(main())