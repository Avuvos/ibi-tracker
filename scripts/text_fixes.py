"""Trailing-whitespace and end-of-file fixes for pre-commit.

Windows Application Control blocks the pre-commit-hooks ``.exe`` launchers, so these run under ``python``.
"""

import os
import sys
from collections.abc import Sequence


def _trim_line(line: bytes) -> bytes:
    if line.endswith(b"\r\n"):
        return line[:-2].rstrip() + b"\r\n"
    if line.endswith(b"\n"):
        return line[:-1].rstrip() + b"\n"
    return line.rstrip()


def trim_trailing_whitespace(filenames: Sequence[str]) -> int:
    """Strip trailing whitespace. Returns 1 when a file changes."""
    changed = 0
    for filename in filenames:
        with open(filename, "rb") as file:
            lines = file.readlines()
        trimmed = [_trim_line(line) for line in lines]
        if trimmed == lines:
            continue
        with open(filename, "wb") as file:
            file.writelines(trimmed)
        print(f"Fixing {filename}")
        changed = 1
    return changed


def _fix_eof(filename: str) -> bool:
    with open(filename, "rb+") as file_obj:
        try:
            file_obj.seek(-1, os.SEEK_END)
        except OSError:
            return False
        last = file_obj.read(1)
        if last not in {b"\n", b"\r"}:
            file_obj.seek(0, os.SEEK_END)
            file_obj.write(b"\n")
            return True
        while last in {b"\n", b"\r"}:
            if file_obj.tell() == 1:
                file_obj.seek(0)
                file_obj.truncate()
                return True
            file_obj.seek(-2, os.SEEK_CUR)
            last = file_obj.read(1)
        position = file_obj.tell()
        remaining = file_obj.read()
        for sequence in (b"\n", b"\r\n", b"\r"):
            if remaining == sequence:
                return False
            if remaining.startswith(sequence):
                file_obj.seek(position + len(sequence))
                file_obj.truncate()
                return True
    return False


def fix_end_of_files(filenames: Sequence[str]) -> int:
    """Leave each file empty or ending in one newline. Returns 1 when a file changes."""
    changed = 0
    for filename in filenames:
        if _fix_eof(filename):
            print(f"Fixing {filename}")
            changed = 1
    return changed


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``trailing-whitespace`` or ``end-of-file`` on the given filenames."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: text_fixes.py trailing-whitespace|end-of-file [files...]", file=sys.stderr)
        return 2
    command, filenames = args[0], args[1:]
    if command == "trailing-whitespace":
        return trim_trailing_whitespace(filenames)
    if command == "end-of-file":
        return fix_end_of_files(filenames)
    print(f"unknown command: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
