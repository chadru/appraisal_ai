#!/usr/bin/env python3
"""Hide PII folders from the assistant.

Runs before every tool call (PreToolUse hook). Appraisers keep confidential
engagement material — order forms, lender info, borrower data — in a folder
named ``PII``. This script refuses any tool call that would look inside one.
Everything else in a workfile is public record and stays fully usable.

Two rules, that's all:

  1. If the call names a PII folder, refuse it.
  2. If the call searches a whole folder tree that has a PII folder in it,
     refuse it — otherwise the search reads those files without ever naming
     the folder.

Exit 2 refuses the call; exit 0 allows it.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# Matches PII, pii, "5. PII", "_PII" — numbering prefixes ignored.
# Does NOT match a file named pii.pdf, or a folder named PIIX.
_PII_NAME = re.compile(r"^[\d\s._-]*pii$", re.IGNORECASE)

# Fields that hold a path. Content fields (content, old_string, new_string)
# are never checked, so a document may mention "PII" freely. A Grep pattern
# is a search term, not a path.
_PATH_FIELDS = {
    "file_path", "path", "notebook_path", "glob", "pattern", "command", "cwd",
    "directory", "folder", "source", "destination", "old_path", "new_path",
    "files", "workfile_path", "project_path", "prompt",
}
_NOT_A_PATH = {"Grep": {"pattern"}}
# These hold free text; everything else holds one whole path.
_FREE_TEXT_FIELDS = {"command", "prompt"}

# Tools and commands that walk a whole tree by themselves.
_SEARCHES_A_TREE = {"Grep", "Glob"}
_RECURSIVE_COMMAND = re.compile(
    r"(?:^|[\s|;&])(?:find|rg|ag|fd|tree|du|tar|zip|rsync)(?:\s|$)"
    r"|(?:^|\s)-{1,2}(?:r|R|recursive)(?:\s|$)"
    r"|(?:^|[\s|;&])(?:ls|cp|grep)\s+-\w*[rR]",
    re.IGNORECASE,
)
_SPLIT = re.compile(r"""[\s"';|&><]+""")


def _is_pii_name(name: str) -> bool:
    return bool(_PII_NAME.match(name.strip()))


def _names_pii(text: str, whole_path: bool = False) -> bool:
    """True if any folder named in this text is a PII folder.

    `whole_path` fields (file_path, cwd, ...) hold ONE path and are checked
    as-is — appraisal folders contain spaces ("5. PII"), so splitting them on
    whitespace would miss. Free text (a command) is split into words, and a
    bare word only counts if it is really a folder here — so prose like
    "discussing PII policy" is fine, while `ls PII` is not.
    """
    if whole_path:
        return any(_is_pii_name(part) for part in re.split(r"[\\/]+", text))
    for token in _SPLIT.split(text):
        token = token.strip("()[],:=")
        if not token:
            continue
        if not any(sep in token for sep in ("/", "\\")):
            try:
                if not Path(token).is_dir():
                    continue
            except OSError:
                continue
        for part in re.split(r"[\\/]+", token):
            if part and _is_pii_name(part):
                return True
    return False


def _holds_pii(folder: Path) -> bool:
    """True if a PII folder exists anywhere inside this folder."""
    try:
        if not folder.is_dir():
            return False
        for _root, subfolders, _files in os.walk(folder):
            if any(_is_pii_name(name) for name in subfolders):
                return True
    except OSError:
        return True  # can't tell -> assume it does
    return False


def _values(payload: object, out: list[str]) -> None:
    if isinstance(payload, str):
        out.append(payload)
    elif isinstance(payload, list):
        for item in payload:
            _values(item, out)


def _refuse() -> int:
    print(
        "Refused: this would look inside a PII folder. Those hold "
        "confidential engagement material (order forms, lender info) and are "
        "off limits. Search a specific subfolder instead, or ask the "
        "appraiser for what you need from those documents.",
        file=sys.stderr,
    )
    return 2


def main() -> int:
    raw = sys.stdin.read()
    try:
        call = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return _refuse() if _names_pii(raw) else 0

    tool = str(call.get("tool_name") or "")
    args = call.get("tool_input") or {}
    if not isinstance(args, dict):
        return 0

    skip = _NOT_A_PATH.get(tool, set())
    paths: list[str] = []
    for field, value in args.items():
        if field in _PATH_FIELDS and field not in skip:
            whole = field not in _FREE_TEXT_FIELDS
            values: list[str] = []
            _values(value, values)
            # Rule 1 — the call names a PII folder.
            if any(_names_pii(text, whole) for text in values):
                return _refuse()
            paths.extend(values)

    # Rule 2 — the call searches a tree that contains a PII folder.
    command = args.get("command")
    searches_a_tree = tool in _SEARCHES_A_TREE or (
        isinstance(command, str) and bool(_RECURSIVE_COMMAND.search(command))
    )
    if searches_a_tree:
        cwd = args.get("cwd")
        base = Path(cwd) if isinstance(cwd, str) and cwd else Path.cwd()
        folders: set[Path] = set()
        if tool in _SEARCHES_A_TREE and not args.get("path"):
            folders.add(base)  # Grep/Glob with no path search the cwd
        for text in paths:
            for token in _SPLIT.split(text):
                token = token.strip("()[],:=")
                if not token:
                    continue
                candidate = Path(token)
                if not candidate.is_absolute():
                    candidate = base / candidate
                try:
                    if candidate.is_dir():
                        folders.add(candidate)
                except OSError:
                    continue
        if any(_holds_pii(folder) for folder in folders):
            return _refuse()

    return 0


if __name__ == "__main__":
    sys.exit(main())
