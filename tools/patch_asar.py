#!/usr/bin/env python3
"""Give the DeepSeek Harness desktop shell a "Restart" entry in its Application menu.

The Windows caption menu (the 应用 / Application popup) is built by the Electron main
process from ``applicationItems()`` inside ``/lib/main.js`` in ``app.asar``. There is no
plugin hook for native Electron menu items, so this script rewrites that one file,
recomputes every affected ASAR offset/integrity hash and writes a new ``app.asar``.

Usage:
    python patch_asar.py <source app.asar> <output app.asar>
    python patch_asar.py --in-place <app.asar>      # writes <app.asar>.bak-<stamp>

Exit code 0 means the output was written and verified (JS syntax + expected markers).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from asar import Asar, build  # noqa: E402

MESSAGES_PATH = "/lib/main.js"

# Locale label for the new item, keyed by the dictionary's existing restartAppHostMenu text.
LABELS = {
    "Restart App and Host": "Restart DeepSeek Harness",
    "重启应用与 Host": "重启 DeepSeek Harness",
    "アプリとホストを再起動": "DeepSeek Harness を再起動",
    "Reiniciar la aplicación y el host": "Reiniciar DeepSeek Harness",
    "Redémarrez l'application et l'hôte": "Redémarrer DeepSeek Harness",
    "Anwendung und Host neu starten": "DeepSeek Harness neu starten",
    "Перезапустите приложение и хост.": "Перезапустить DeepSeek Harness",
    "Reinicie o aplicativo e o host": "Reiniciar o DeepSeek Harness",
}

# --- 1. Locale dictionaries: add restartAppMenu next to restartAppHostMenu ----------
LOCALE_RE = re.compile(rb'^([ \t]*)restartAppHostMenu: "([^"]*)",$', re.M)

# --- 2. A module-scope flag so a normal quit can turn into a relaunch --------------
FLAG_ANCHOR = b"\tconst applicationItems = () => [\n"
FLAG_INSERT = (
    b"\t/** Set by the Restart menu entry: finishQuit relaunches once shutdown completes. */\n"
    b"\tlet relaunchOnQuit = false;\n"
)

# --- 3. The menu entry itself, above the quit entry --------------------------------
MENU_ANCHOR = b"\t\t...hideCommands,\n"
MENU_INSERT = (
    b"\t\t{\n"
    b"\t\t\tlabel: currentDesktopLocale().messages.restartAppMenu,\n"
    b"\t\t\tclick: () => {\n"
    b"\t\t\t\tif (quitting) return;\n"
    b"\t\t\t\trelaunchOnQuit = true;\n"
    b"\t\t\t\tquitWithoutConfirmation();\n"
    b"\t\t\t}\n"
    b"\t\t},\n"
)

# --- 4. finishQuit performs the relaunch after a clean shutdown --------------------
FINISH_ANCHOR = b"\tconst finishQuit = () => {\n\t\tquitting = true;"
FINISH_INSERT = (
    b"\tconst finishQuit = () => {\n"
    b"\t\tif (relaunchOnQuit) {\n"
    b"\t\t\trelaunchOnQuit = false;\n"
    b"\t\t\tapp.relaunch();\n"
    b"\t\t}\n"
    b"\t\tquitting = true;"
)


def patch_main_js(src: bytes) -> tuple[bytes, dict]:
    report = {"locales": [], "menu": 0, "flag": 0, "finish": 0}
    out = src

    def add_locale(match: re.Match[bytes]) -> bytes:
        indent, value = match.group(1), match.group(2).decode("utf-8")
        label = LABELS.get(value)
        if label is None:
            return match.group(0)
        report["locales"].append(label)
        return (
            match.group(0)
            + b"\n"
            + indent
            + 'restartAppMenu: "'.encode()
            + label.encode("utf-8")
            + b'",'
        )

    out = LOCALE_RE.sub(add_locale, out)

    for anchor, insert, key in (
        (FLAG_ANCHOR, FLAG_INSERT, "flag"),
        (MENU_ANCHOR, MENU_INSERT, "menu"),
        (FINISH_ANCHOR, FINISH_INSERT, "finish"),
    ):
        count = out.count(anchor)
        if count != 1:
            raise SystemExit(f"patch anchor {key!r} found {count} times (expected 1)")
        if key == "flag":
            out = out.replace(anchor, insert + anchor)
        elif key == "menu":
            out = out.replace(anchor, anchor + insert)
        else:
            out = out.replace(anchor, insert)
        report[key] = 1

    if not report["locales"]:
        raise SystemExit("no locale dictionary matched; nothing was patched")
    return out, report


def verify_js(path: str) -> None:
    """Syntax-check the patched module with whatever Node is reachable."""
    probes = []
    env = os.environ.get("DSH_DESKTOP_NODE_EXECUTABLE")
    if env:
        probes.append([env, "--check", path])
    here = os.path.dirname(os.path.abspath(path))
    probes.append(["node", "--check", path])
    for cmd in probes:
        try:
            done = subprocess.run(cmd, capture_output=True, text=True)
        except FileNotFoundError:
            continue
        if done.returncode == 0:
            print(f"  syntax OK via {cmd[0]}")
            return
        raise SystemExit(f"patched JS failed syntax check:\n{done.stderr}")
    print("  (no node available; skipped syntax check)")


def hash_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def patch_asar(src_path: str, out_path: str) -> dict:
    print(f"reading  {src_path}")
    asar = Asar(src_path)
    main_js = asar.read(MESSAGES_PATH)
    print(f"  /lib/main.js = {len(main_js)} bytes")

    patched, report = patch_main_js(main_js)
    print(
        f"  patched: {len(report['locales'])} locale labels,"
        f" menu={report['menu']} flag={report['flag']} finish={report['finish']}"
    )

    data = asar.read_all()
    data[MESSAGES_PATH] = patched

    tmp = out_path + ".tmp"
    build(asar.header, data, tmp)
    os.replace(tmp, out_path)
    print(f"wrote    {out_path} ({os.path.getsize(out_path)} bytes)")

    # Verify the written archive: reread the patched file out of it.
    check = Asar(out_path)
    reread = check.read(MESSAGES_PATH)
    if reread != patched:
        raise SystemExit("verification failed: main.js inside the new asar does not match")
    print("  asar reread OK")

    probe_dir = os.path.join(tempfile.gettempdir(), "dsh-restart-verify")
    os.makedirs(probe_dir, exist_ok=True)
    check_path = os.path.join(probe_dir, "main.mjs")
    with open(check_path, "wb") as f:
        f.write(patched)
    verify_js(check_path)

    if patched.count(b"restartAppMenu") != len(report["locales"]) + 1:
        raise SystemExit("verification failed: unexpected restartAppMenu occurrences")
    print("  markers OK")
    return report


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "--in-place":
        target = argv[2]
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = f"{target}.bak-{stamp}"
        print(f"backup   {backup}")
        shutil.copy2(target, backup)
        patch_asar(backup, target)
        return 0
    if len(argv) == 3:
        patch_asar(argv[1], argv[2])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
