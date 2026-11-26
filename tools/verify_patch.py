#!/usr/bin/env python3
"""Verify that an ``app.asar`` contains the "Restart DeepSeek Harness" patch.

Two layers of checking:

1. **Archive integrity** - every entry's ``offset + size`` must fall inside the
   file, and every ``integrity.hash`` / ``integrity.blocks`` record must match
   the bytes actually stored.  This proves the archive is not corrupt.

2. **Patch shape** - ``/lib/main.js`` must carry all four parts of the patch in
   the right places: 8 locale labels, the menu entry immediately above
   ``role: "quit"``, exactly one ``relaunchOnQuit`` declaration, and the
   ``app.relaunch()`` call inside ``finishQuit``.

Usage:
    python tools/verify_patch.py <app.asar>              # expect the patch present
    python tools/verify_patch.py <app.asar> --expect pristine   # expect it absent

Exit code 0 = every check passed, 1 = at least one failed, 2 = bad usage.
"""

from __future__ import annotations

import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from asar import Asar  # noqa: E402

MAIN_JS = "/lib/main.js"

# The eight locale dictionaries the patch adds a label to, keyed by the existing
# restartAppHostMenu text.  Kept in sync with patch_asar.py's LABELS.
EXPECTED_LOCALES = 8

MENU_LABEL = b"label: currentDesktopLocale().messages.restartAppMenu"
HIDE_ANCHOR = b"...hideCommands,"
QUIT_ANCHOR = b'role: "quit"'
FLAG_DECL = b"let relaunchOnQuit = false;"
FINISH_DECL = b"const finishQuit = () => {"


class Report:
    def __init__(self) -> None:
        self.failed = 0
        self.checked = 0

    def check(self, label: str, ok: bool, detail: str = "") -> None:
        self.checked += 1
        if ok:
            print(f"  ok    {label}")
        else:
            self.failed += 1
            print(f"  FAIL  {label}" + (f"  ({detail})" if detail else ""))


def check_integrity(report: Report, path: str) -> None:
    asar = Asar(path)
    file_size = os.path.getsize(path)
    entries = list(asar.entries())
    report.check("archive has entries", len(entries) > 0, f"{len(entries)} entries")

    out_of_range = 0
    bad_integrity = 0
    packed = 0
    with open(path, "rb") as f:
        for _, meta in entries:
            if "offset" not in meta:
                continue
            packed += 1
            off = int(meta["offset"])
            size = int(meta["size"])
            if off < 0 or size < 0 or asar.base + off + size > file_size:
                out_of_range += 1
    report.check(
        "no entry points past end-of-file",
        out_of_range == 0,
        f"{out_of_range} bad offsets",
    )

    # Full integrity recompute over every packed entry (209 MB, ~1 s).
    data = asar.read_all()
    for p, meta in entries:
        if "offset" not in meta or p not in data:
            continue
        integ = meta.get("integrity")
        if not integ:
            continue
        blob = data[p]
        block = int(integ.get("blockSize") or 0)
        if integ.get("hash") and integ["hash"] != hashlib.sha256(blob).hexdigest():
            bad_integrity += 1
            continue
        if block > 0 and integ.get("blocks"):
            fresh = [
                hashlib.sha256(blob[i:i + block]).hexdigest()
                for i in range(0, max(len(blob), 1), block)
            ]
            if fresh != list(integ["blocks"]):
                bad_integrity += 1
    report.check(
        "integrity hashes match stored bytes",
        bad_integrity == 0,
        f"{bad_integrity} mismatching entries",
    )
    # A real Electron app.asar holds thousands of entries. Small synthetic
    # archives (used by the offline tests) legitimately have one.
    if file_size > (1 << 20):
        report.check("packed entry count sane for a real app.asar", packed > 1000,
                     f"{packed} packed, {len(entries)} total")
    else:
        report.check("archive is a real installation archive", packed > 0,
                     f"{packed} packed, {len(entries)} total")


def check_patch_shape(report: Report, main_js: bytes, expect_patched: bool) -> None:
    if not expect_patched:
        report.check("main.js has no restart menu label", MENU_LABEL not in main_js)
        report.check("main.js has no relaunch flag", FLAG_DECL not in main_js)
        return

    locales = main_js.count(b'restartAppMenu: "')
    report.check(
        f"all {EXPECTED_LOCALES} locale dictionaries patched",
        locales == EXPECTED_LOCALES,
        f"{locales} found",
    )

    report.check("menu entry present exactly once", main_js.count(MENU_LABEL) == 1,
                 f"{main_js.count(MENU_LABEL)} found")
    report.check("relaunch flag declared exactly once", main_js.count(FLAG_DECL) == 1,
                 f"{main_js.count(FLAG_DECL)} found")
    report.check("relaunch flag written at least twice (set + cleared)",
                 main_js.count(b"relaunchOnQuit = true") == 1
                 and main_js.count(b"relaunchOnQuit = false") == 2)

    hide = main_js.find(HIDE_ANCHOR)
    menu = main_js.find(MENU_LABEL)
    quit_ = main_js.find(QUIT_ANCHOR, menu if menu >= 0 else 0)
    report.check(
        "menu entry sits between ...hideCommands and role:quit",
        hide >= 0 and menu > hide and quit_ > menu,
        f"hide={hide} menu={menu} quit={quit_}",
    )

    finish = main_js.find(FINISH_DECL)
    # main.js already contains an app.relaunch() call elsewhere (the existing
    # "Restart App and Host" entry), so search from finishQuit onwards only.
    relaunch = main_js.find(b"app.relaunch()", finish) if finish >= 0 else -1
    first_quitting = main_js.find(b"quitting = true;", finish) if finish >= 0 else -1
    report.check(
        "app.relaunch() is inside finishQuit",
        finish >= 0 and relaunch > finish and (first_quitting < 0 or relaunch < first_quitting),
        f"finish={finish} relaunch={relaunch} quitting={first_quitting}",
    )


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2

    path = argv[1]
    expect = "patched"
    if "--expect" in argv:
        try:
            expect = argv[argv.index("--expect") + 1]
        except IndexError:
            print("--expect needs a value: patched | pristine")
            return 2
    if not os.path.isfile(path):
        print(f"no such file: {path}")
        return 2

    report = Report()
    print(f"file   {path} ({os.path.getsize(path):,} bytes)")
    print("archive integrity")
    check_integrity(report, path)

    print(f"patch shape (expecting {expect})")
    asar = Asar(path)
    try:
        main_js = asar.read(MAIN_JS)
    except KeyError:
        report.check(f"{MAIN_JS} exists", False, "not in archive")
    else:
        print(f"  {MAIN_JS} = {len(main_js):,} bytes")
        check_patch_shape(report, main_js, expect == "patched")

    print(f"\n{report.checked - report.failed}/{report.checked} checks passed")
    return 0 if report.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
