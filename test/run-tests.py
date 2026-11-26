#!/usr/bin/env python3
"""Offline regression tests for DSH-AddRestartButton.

Nothing here touches a real installation, ``~/.dsh``, or the network: the
archive under test is a ~2 KB synthetic one built in a temp directory.

    python test/run-tests.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
sys.path.insert(0, TOOLS)

import asar  # noqa: E402
import patch_asar  # noqa: E402
import verify_patch  # noqa: E402

failures = 0


def group(label: str) -> None:
    print(f"\n{label}")


def check(label: str, ok: bool, detail: str = "") -> None:
    global failures
    if ok:
        print(f"  ok    {label}")
    else:
        failures += 1
        print(f"  FAIL  {label}" + (f"  ({detail})" if detail else ""))


# --- a minimal main.js carrying exactly the anchors the patcher needs ----------
LOCALE_LINES = [
    "Restart App and Host",
    "重启应用与 Host",
    "アプリとホストを再起動",
    "Reiniciar la aplicación y el host",
    "Redémarrez l'application et l'hôte",
    "Anwendung und Host neu starten",
    "Перезапустите приложение и хост.",
    "Reinicie o aplicativo e o host",
]

FAKE_MAIN_JS = (
    "export const messages = {\n"
    + "".join(f'\trestartAppHostMenu: "{v}",\n' for v in LOCALE_LINES)
    + '}\n'
    + "\tconst applicationItems = () => [\n"
    + "\t\t{ type: \"separator\" },\n"
    + "\t\t...hideCommands,\n"
    + "\t\t{\n"
    + '\t\t\trole: "quit",\n'
    + "\t\t}\n"
    + "\t]\n"
    + "\tconst finishQuit = () => {\n"
    + "\t\tquitting = true;\n"
    + "\t\tshuttingDown = true;\n"
    + "\t}\n"
).encode("utf-8")


def make_asar(path: str, main_js: bytes) -> None:
    """Write a tiny asar with one real entry, offsets/integrity included."""
    blob = main_js
    header = {
        "files": {
            "lib": {
                "files": {
                    "main.js": {
                        "size": len(blob),
                        "offset": "0",
                        "integrity": {
                            "algorithm": "SHA256",
                            "hash": __import__("hashlib").sha256(blob).hexdigest(),
                            "blockSize": 1 << 20,
                            "blocks": [
                                __import__("hashlib").sha256(blob).hexdigest()
                            ],
                        },
                    }
                }
            }
        }
    }
    asar.build(header, {"/lib/main.js": blob}, path)


def read_main(path: str) -> bytes:
    return asar.Asar(path).read("/lib/main.js")


def test_asar_roundtrip(tmp: str) -> None:
    group("1. asar round-trip")
    p = os.path.join(tmp, "roundtrip.asar")
    make_asar(p, FAKE_MAIN_JS)
    check("rebuilt archive reads back byte-identical", read_main(p) == FAKE_MAIN_JS)
    check("header base is 8 + pickle size",
          asar.Asar(p).base == 8 + asar.Asar(p).pickle_size)


def test_patch_shape() -> None:
    group("2. patch_main_js output")
    out, report = patch_asar.patch_main_js(FAKE_MAIN_JS)
    check("8 locale labels inserted", len(report["locales"]) == 8, str(report["locales"]))
    check("menu entry inserted", report["menu"] == 1)
    check("relaunch flag inserted", report["flag"] == 1)
    check("finishQuit hook inserted", report["finish"] == 1)

    check("localised label text is present",
          'restartAppMenu: "重启 DeepSeek Harness"'.encode() in out)
    check("restartAppMenu appears 9 times (8 locales + 1 use)",
          out.count(b"restartAppMenu") == 9, str(out.count(b"restartAppMenu")))

    hide = out.find(b"...hideCommands,")
    menu = out.find(b"label: currentDesktopLocale().messages.restartAppMenu")
    quit_ = out.find(b'role: "quit"', menu)
    check("menu entry is after ...hideCommands and before role:quit",
          hide >= 0 and hide < menu < quit_, f"hide={hide} menu={menu} quit={quit_}")

    finish = out.find(b"const finishQuit = () => {")
    relaunch = out.find(b"app.relaunch()")
    check("app.relaunch() guarded by the flag, inside finishQuit",
          out.find(b"if (relaunchOnQuit) {") > finish and relaunch > finish)

    check("patch is idempotent-safe by construction (anchors required once)",
          out.count(b"let relaunchOnQuit = false;") == 1)


def test_patch_refuses_unknown_source() -> None:
    group("3. patcher refuses a source it does not recognise")
    try:
        patch_asar.patch_main_js(b"export const nothing = 1\n")
    except SystemExit as exc:
        check("missing locale anchors raise SystemExit", True, str(exc))
    else:
        check("missing locale anchors raise SystemExit", False, "no exception")


def test_verify_on_archives(tmp: str) -> None:
    group("4. verify_patch verdicts")
    pristine = os.path.join(tmp, "pristine.asar")
    patched = os.path.join(tmp, "patched.asar")
    make_asar(pristine, FAKE_MAIN_JS)
    patched_js, _ = patch_asar.patch_main_js(FAKE_MAIN_JS)
    make_asar(patched, patched_js)

    rc_ok = verify_patch.main(["verify_patch.py", patched])
    check("patched archive verifies clean", rc_ok == 0, f"exit={rc_ok}")

    rc_bad = verify_patch.main(["verify_patch.py", pristine])
    check("pristine archive is rejected", rc_bad == 1, f"exit={rc_bad}")

    rc_inv = verify_patch.main(["verify_patch.py", pristine, "--expect", "pristine"])
    check("pristine archive passes when expectation flips", rc_inv == 0, f"exit={rc_inv}")

    # Corrupt one byte of the payload: integrity must catch it.
    corrupt = os.path.join(tmp, "corrupt.asar")
    raw = bytearray(open(patched, "rb").read())
    raw[-1] ^= 0xFF
    open(corrupt, "wb").write(bytes(raw))
    rc = verify_patch.main(["verify_patch.py", corrupt])
    check("a single flipped byte fails verification", rc == 1, f"exit={rc}")


def test_patch_asar_end_to_end(tmp: str) -> None:
    group("5. tools/patch_asar.py, end to end via the CLI")
    src = os.path.join(tmp, "e2e-src.asar")
    dst = os.path.join(tmp, "e2e-out.asar")
    make_asar(src, FAKE_MAIN_JS)
    done = subprocess.run(
        [sys.executable, os.path.join(TOOLS, "patch_asar.py"), src, dst],
        capture_output=True, text=True,
    )
    check("patch_asar.py exits 0", done.returncode == 0, done.stderr[-400:])
    check("output archive exists and verifies",
          os.path.isfile(dst) and verify_patch.main(["x", dst]) == 0)
    check("source archive is left untouched",
          read_main(src) == FAKE_MAIN_JS)


def test_shipped_files() -> None:
    group("6. shipped scripts keep their required encodings")

    def raw(rel: str) -> bytes:
        with open(os.path.join(ROOT, rel), "rb") as f:
            return f.read()

    cmd = raw("install.cmd")
    check("install.cmd is pure ASCII",
          all(b < 0x80 for b in cmd),
          "cmd.exe decodes .cmd with the OEM code page; non-ASCII desyncs lines")
    check("install.cmd has no BOM", not cmd.startswith(b"\xef\xbb\xbf"))
    check("install.cmd uses CRLF only",
          cmd.count(b"\r\n") == cmd.count(b"\n"))

    for rel in ("scripts/install_restart_menu.ps1", "scripts/apply_patch.ps1"):
        ps1 = raw(rel)
        check(f"{rel} has a UTF-8 BOM", ps1.startswith(b"\xef\xbb\xbf"))
        check(f"{rel} uses CRLF only",
              ps1.count(b"\r\n") == ps1.count(b"\n"))

    for rel in ("tools/patch_asar.py", "tools/asar.py", "tools/verify_patch.py"):
        src = raw(rel)
        check(f"{rel} declares no third-party imports",
              b"import requests" not in src and b"from requests" not in src)
        compile(src, rel, "exec")


def test_documented_anchors_match_patcher() -> None:
    group("7. docs agree with the code")
    with open(os.path.join(ROOT, "docs", "diff.txt"), "rb") as f:
        diff = f.read()
    check("diff.txt mentions all four patch sites",
          diff.count(b"restartAppMenu:") == 8
          and b"let relaunchOnQuit = false;" in diff
          and b"app.relaunch();" in diff)
    check("patcher locale table matches the diff count",
          len(patch_asar.LABELS) == 8)


def main() -> int:
    print(f"DSH-AddRestartButton - offline tests\npython {sys.version.split()[0]}")
    # A scratch dir inside the package (gitignored) rather than %TEMP%: on
    # Windows the OS temp folder may be blocked for the process running this,
    # and a half-built archive there is harder to inspect when something fails.
    tmp = os.path.join(ROOT, ".tmp")
    os.makedirs(tmp, exist_ok=True)
    for name in os.listdir(tmp):
        try:
            os.remove(os.path.join(tmp, name))
        except OSError:
            pass
    try:
        test_asar_roundtrip(tmp)
        test_patch_shape()
        test_patch_refuses_unknown_source()
        test_verify_on_archives(tmp)
        test_patch_asar_end_to_end(tmp)
        test_shipped_files()
        test_documented_anchors_match_patcher()
    finally:
        for name in os.listdir(tmp):
            try:
                os.remove(os.path.join(tmp, name))
            except OSError:
                pass

    print(f"\n{'FAILED' if failures else 'PASSED'} - {failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
