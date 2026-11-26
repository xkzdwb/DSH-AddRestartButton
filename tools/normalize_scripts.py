#!/usr/bin/env python3
"""Normalise the Windows scripts in this package to the encodings cmd.exe needs.

The two hard rules, both learned the hard way (see docs/diff.txt and the README):

* ``install.cmd``  -> pure ASCII, CRLF, **no** BOM.
  cmd.exe decodes a .cmd with the OEM code page (936 on zh-CN). A UTF-8 Chinese
  character is 3 bytes, which 936 reads as 2+ bytes and desyncs the line, so the
  next line loses its first character and every command breaks.

* ``*.ps1``        -> UTF-8 **with** BOM, CRLF.
  PowerShell 5.1 reads a BOM-less file as ANSI, which mangles the Chinese text.

Editing either file in an editor that saves LF or drops the BOM silently breaks
the installer, so ``test/run-tests.py`` asserts both rules and this script
repairs them.

Usage:
    python tools/normalize_scripts.py [--check]
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOM = b"\xef\xbb\xbf"

CMD_FILES = ["install.cmd"]
PS1_FILES = [
    "scripts/install_restart_menu.ps1",
    "scripts/apply_patch.ps1",
]


def to_crlf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def normalize_cmd(data: bytes) -> bytes:
    if data.startswith(BOM):
        data = data[len(BOM):]
    return to_crlf(data)


def normalize_ps1(data: bytes) -> bytes:
    if data.startswith(BOM):
        data = data[len(BOM):]
    return BOM + to_crlf(data)


def main(argv: list[str]) -> int:
    check_only = "--check" in argv
    problems = 0

    for rel in CMD_FILES:
        path = os.path.join(ROOT, rel)
        with open(path, "rb") as f:
            original = f.read()
        fixed = normalize_cmd(original)
        if original != fixed:
            problems += 1
            non_ascii = [b for b in original if b > 0x7F]
            why = []
            if original.startswith(BOM):
                why.append("BOM present")
            if b"\r\n" not in original or original.count(b"\n") != original.count(b"\r\n"):
                why.append("LF-only line endings")
            if non_ascii:
                why.append(f"{len(non_ascii)} non-ASCII bytes")
            if check_only:
                print(f"  BAD  {rel}: {', '.join(why) or 'not normalised'}")
            else:
                with open(path, "wb") as f:
                    f.write(fixed)
                print(f"  fixed {rel}: {', '.join(why)}")
        else:
            print(f"  ok   {rel}")

    for rel in PS1_FILES:
        path = os.path.join(ROOT, rel)
        with open(path, "rb") as f:
            original = f.read()
        fixed = normalize_ps1(original)
        if original != fixed:
            problems += 1
            why = []
            if not original.startswith(BOM):
                why.append("BOM missing")
            if b"\r\n" not in original or original.count(b"\n") != original.count(b"\r\n"):
                why.append("LF-only line endings")
            if check_only:
                print(f"  BAD  {rel}: {', '.join(why) or 'not normalised'}")
            else:
                with open(path, "wb") as f:
                    f.write(fixed)
                print(f"  fixed {rel}: {', '.join(why)}")
        else:
            print(f"  ok   {rel}")

    if check_only:
        print(f"\n{'OK' if not problems else f'{problems} file(s) need normalising'}")
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
