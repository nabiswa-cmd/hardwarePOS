
"""The single program behind every shortcut.

WinesPOS.exe <command>

Commands:
    pos | manager | receiving
    server
    manage <django command...>
    configure ...
    printers [--test NAME]
    pair-agent ...
    update --installer PATH --sha256 HASH
"""

import argparse
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

GUI = ("pos", "manager", "receiving")


def verify_sha256(file_path, expected_hash):
    """Verify a downloaded update installer before execution."""
    digest = hashlib.sha256()

    with open(file_path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest().lower() == expected_hash.strip().lower()


def run_update(rest):
    """Launch a verified Inno Setup update installer."""
    parser = argparse.ArgumentParser(prog="WinesPOS update")
    parser.add_argument("--installer", required=True)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args(rest)

    installer = Path(args.installer).resolve()

    if not installer.is_file():
        print("Update installer was not found.", file=sys.stderr)
        return 1

    if len(args.sha256.strip()) != 64:
        print("Invalid SHA-256 hash.", file=sys.stderr)
        return 1

    if not verify_sha256(installer, args.sha256):
        print("Update verification failed. Installer will not run.",
              file=sys.stderr)
        return 1

    if os.name != "nt":
        print("Automatic installer updates are supported on Windows only.",
              file=sys.stderr)
        return 1

    app_dir = Path(sys.executable).resolve().parent

    if not (app_dir / "WinesPOS.exe").exists():
        print("Could not identify the installed WinesPOS application.",
              file=sys.stderr)
        return 1

    # Do not attempt to replace files while the desktop application
    # is still running. The dedicated updater helper will handle this
    # shutdown/restart sequence in the next implementation stage.
    try:
        subprocess.Popen(
            [
                str(installer),
                "/UPDATE",
                "/SUPPRESSMSGBOXES",
                "/NORESTART",
            ],
            cwd=str(installer.parent),
            shell=False,
        )
    except OSError as exc:
        print(f"Could not start the update installer: {exc}",
              file=sys.stderr)
        return 1

    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)

    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    command, rest = argv[0], argv[1:]

    if command == "update":
        return run_update(rest)

    from desktop import paths

    if command in GUI:
        paths.load_client_env_file()
    else:
        paths.load_env_file()

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    if command in GUI:
        from desktop import launcher
        return launcher.main(["--mode", command] + rest)

    if command == "server":
        from desktop import run_server
        run_server.main()
        return 0

    if command == "manage":
        from django.core.management import execute_from_command_line
        execute_from_command_line(["winespos"] + rest)
        return 0

    if command == "configure":
        from desktop import configure
        return configure.main(rest)

    if command == "printers":
        from desktop import printers
        return printers.main(rest)

    if command == "pair-agent":
        from desktop import receipt_agent_setup
        return receipt_agent_setup.main(rest)

    print(f"Unknown command '{command}'.\n{__doc__}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
