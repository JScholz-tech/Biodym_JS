"""``uv run biodym`` — start the SystemDefiner and the dashboard together.

One command on every platform. Both apps run as child processes of this one:
it picks free ports (preferring 8001 and 8866), tells each app where the other
lives (``BIODYM_SYSTEMDEFINER_URL`` / ``BIODYM_DASHBOARD_URL``), opens the
browser on the SystemDefiner, and stops both on Ctrl+C or when either exits.

Replaces the Windows-only tkinter launcher (``BioDYM_Launcher.py``).

    uv run biodym                  # both apps, browser opens
    uv run biodym --no-browser
    uv run biodym --only systemdefiner
    uv run biodym --open editor    # VS Code: no external tab, click the link

Where the app opens is ``--open`` or, as a standing setting, the environment
variable ``BIODYM_OPEN`` (``browser`` | ``editor`` | ``none``; default
``browser``). VS Code has no command-line way to open its integrated browser,
so ``editor`` skips the external tab and relies on VS Code opening localhost
links from its terminal in the integrated browser
(``workbench.browser.openLocalhostLinks``, on by default since 1.109).
Set it per workspace with ``"terminal.integrated.env.windows":
{"BIODYM_OPEN": "editor"}`` in ``.vscode/settings.json``.
"""
from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]       # repo root (…/02_src/systemdefiner/launch.py)
DASHBOARD_NOTEBOOK = "01_BioDYM_Dashboard.ipynb"
HOST = "127.0.0.1"
OPEN_MODES = ("browser", "editor", "none")


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, port))
        except OSError:
            return False
    return True


def free_port(preferred: int, taken: set[int] = frozenset()) -> int:
    """The preferred port if free, otherwise the next free one above it."""
    port = preferred
    while port in taken or not _port_free(port):
        port += 1
    return port


def _wait_until_listening(port: int, proc: subprocess.Popen, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            if s.connect_ex((HOST, port)) == 0:
                return True
        time.sleep(0.3)
    return False


def _stop(procs: list[subprocess.Popen]) -> None:
    for p in procs:
        if p.poll() is not None:
            continue
        if os.name == "nt":
            # A venv's python.exe is a launcher that runs the real interpreter
            # as a child; terminating only the launcher leaves the server up.
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                           capture_output=True, check=False)
        else:
            p.terminate()
    deadline = time.monotonic() + 5
    for p in procs:
        try:
            p.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            p.kill()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="biodym",
        description="Start the bioDYM SystemDefiner and dashboard together.",
    )
    ap.add_argument("--open", choices=OPEN_MODES,
                    default=os.environ.get("BIODYM_OPEN", "browser").strip().lower() or "browser",
                    help="where to open the app: external browser, the code editor "
                         "(VS Code integrated browser, via the terminal link) or nowhere "
                         "(default: $BIODYM_OPEN, else browser)")
    ap.add_argument("--no-browser", action="store_true", help="same as --open none")
    ap.add_argument("--only", choices=("systemdefiner", "dashboard"),
                    help="start only one of the two apps")
    args = ap.parse_args(argv)
    if args.open not in OPEN_MODES:
        ap.error(f"BIODYM_OPEN={args.open!r}: expected one of {', '.join(OPEN_MODES)}")
    if args.no_browser:
        args.open = "none"

    want_sd = args.only in (None, "systemdefiner")
    want_db = args.only in (None, "dashboard")

    sd_port = free_port(8001) if want_sd else 8001
    db_port = free_port(8866, {sd_port}) if want_db else 8866
    sd_url = f"http://{HOST}:{sd_port}"
    db_url = f"http://{HOST}:{db_port}"

    env = dict(os.environ)
    env["BIODYM_SYSTEMDEFINER_URL"] = sd_url
    env["BIODYM_DASHBOARD_URL"] = db_url
    env["SYSTEMDEFINER_PORT"] = str(sd_port)
    # Lets the children import bioDYM even where the project is not installed
    # (e.g. a conda env), so `python 02_src/systemdefiner/launch.py` works too.
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT / "02_src"), env.get("PYTHONPATH", "")])
    )

    procs: list[subprocess.Popen] = []
    try:
        if want_sd:
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "systemdefiner"], cwd=ROOT, env=env))
        if want_db:
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "voila", DASHBOARD_NOTEBOOK,
                 f"--port={db_port}", "--no-browser",
                 f"--Voila.ip={HOST}"],
                cwd=ROOT, env=env))

        first_port, first_proc = (sd_port, procs[0]) if want_sd else (db_port, procs[0])
        if not _wait_until_listening(first_port, first_proc, timeout=60):
            print("biodym: the app did not start — see the messages above.", file=sys.stderr)
            return 1

        print(flush=True)
        print("  bioDYM is running")
        if want_sd:
            print(f"    SystemDefiner  {sd_url}")
        if want_db:
            print(f"    Dashboard      {db_url}   (starts its kernel on first visit)")
        if args.open == "editor":
            print("  Ctrl+click a link above to open it in the editor's browser.")
        print("  Press Ctrl+C to stop.")
        print(flush=True)
        if args.open == "browser":
            webbrowser.open(sd_url if want_sd else db_url)

        # Stop everything as soon as one app exits on its own.
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
        print("biodym: one of the apps stopped — stopping the other.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nbiodym: stopping…")
        return 0
    finally:
        _stop(procs)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.default_int_handler)
    sys.exit(main())
