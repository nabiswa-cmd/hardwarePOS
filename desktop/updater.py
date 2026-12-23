
"""Secure Windows updater for Mare Mare General Shop POS.

Downloads the release installer over HTTPS, verifies SHA256, and prepares
a separate Windows coordinator to wait for POS, Manager and Receiving
to close before launching Inno Setup.

Application data and the database under ProgramData are not modified
directly by this module.
"""

import hashlib
import os
import re
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import urlparse


class UpdateError(Exception):
    """Raised when an update cannot safely be downloaded or started."""


UPDATE_HOST = "k8systems.duckdns.org"

MAX_INSTALLER_SIZE = 1024 * 1024 * 1024
DOWNLOAD_TIMEOUT = 120
LOCK_WAIT_SECONDS = 600

UPDATE_DIRECTORY = (
    Path(tempfile.gettempdir()) / "MareMarePOSUpdates"
)

INSTALLER_PATH = UPDATE_DIRECTORY / "MareMarePOS-Update.exe"
PARTIAL_PATH = UPDATE_DIRECTORY / "MareMarePOS-Update.exe.part"
COORDINATOR_PATH = UPDATE_DIRECTORY / "MareMarePOS-UpdateCoordinator.ps1"
COORDINATOR_LOG = UPDATE_DIRECTORY / "update-coordinator.log"

UPDATE_REQUEST_FILE = (
    Path(tempfile.gettempdir()) / "WinesPOS-update-request.json"
)

LOCK_FILES = (
    Path(tempfile.gettempdir()) / "winespos-pos.lock",
    Path(tempfile.gettempdir()) / "winespos-manager.lock",
    Path(tempfile.gettempdir()) / "winespos-receiving.lock",
)


def _validate_release(installer_url, expected_sha256):
    """Validate the installer URL and published checksum."""

    installer_url = str(installer_url or "").strip()
    parsed = urlparse(installer_url)

    if (
        parsed.scheme.lower() != "https"
        or (parsed.hostname or "").lower() != UPDATE_HOST
        or parsed.port not in (None, 443)
        or parsed.username
        or parsed.password
        or not parsed.path.lower().endswith(".exe")
    ):
        raise UpdateError(
            "The installer must be an HTTPS executable hosted on "
            f"{UPDATE_HOST}."
        )

    checksum = str(expected_sha256 or "").strip().lower()

    if not re.fullmatch(r"[a-f0-9]{64}", checksum):
        raise UpdateError("The release SHA256 checksum is invalid.")

    return installer_url, checksum


def prepare_update(installer_url, expected_sha256):
    """Download the installer and verify its SHA256 checksum.

    Does not launch the installer. This is called by the manager window
    before requesting all desktop windows to close.
    """

    if os.name != "nt":
        raise UpdateError(
            "Automatic installation is currently supported on Windows only."
        )

    installer_url, expected_sha256 = _validate_release(
        installer_url,
        expected_sha256,
    )

    UPDATE_DIRECTORY.mkdir(
        parents=True,
        exist_ok=True,
    )

    request = urllib.request.Request(
        installer_url,
        headers={
            "User-Agent": "MareMarePOS-Updater/1.0",
            "Cache-Control": "no-cache",
        },
    )

    digest = hashlib.sha256()
    downloaded = 0

    try:
        with urllib.request.urlopen(
            request,
            timeout=DOWNLOAD_TIMEOUT,
        ) as response:

            final_url = urlparse(response.geturl())

            if (
                final_url.scheme.lower() != "https"
                or (final_url.hostname or "").lower() != UPDATE_HOST
                or final_url.port not in (None, 443)
            ):
                raise UpdateError(
                    "The installer download redirected to an "
                    "unauthorised location."
                )

            content_length = response.headers.get("Content-Length")

            if content_length:
                try:
                    if int(content_length) > MAX_INSTALLER_SIZE:
                        raise UpdateError(
                            "The installer exceeds the permitted size."
                        )
                except ValueError:
                    raise UpdateError(
                        "The server returned an invalid installer size."
                    )

            with PARTIAL_PATH.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)

                    if not chunk:
                        break

                    downloaded += len(chunk)

                    if downloaded > MAX_INSTALLER_SIZE:
                        raise UpdateError(
                            "The installer exceeds the permitted size."
                        )

                    digest.update(chunk)
                    output.write(chunk)

        if downloaded == 0:
            raise UpdateError("The downloaded installer is empty.")

        actual_checksum = digest.hexdigest()

        if actual_checksum != expected_sha256:
            raise UpdateError(
                "Installer verification failed. The downloaded file "
                "does not match the published SHA256 checksum."
            )

        # Atomically replace the previously downloaded installer.
        os.replace(
            PARTIAL_PATH,
            INSTALLER_PATH,
        )

        return INSTALLER_PATH

    except UpdateError:
        raise

    except Exception as exc:
        raise UpdateError(
            f"Could not download the update: {exc}"
        ) from exc

    finally:
        try:
            if PARTIAL_PATH.exists():
                PARTIAL_PATH.unlink()
        except OSError:
            pass


def _powershell_quote(value):
    """Safely quote a string for a PowerShell single-quoted literal."""

    return "'" + str(value).replace("'", "''") + "'"


def _build_coordinator(installer_path):
    """Create a PowerShell process that waits for all desktop locks."""

    installer_path = Path(installer_path).resolve()

    if not installer_path.is_file():
        raise UpdateError(
            "The verified installer file could not be found."
        )

    installer_literal = _powershell_quote(installer_path)
    request_literal = _powershell_quote(UPDATE_REQUEST_FILE)
    log_literal = _powershell_quote(COORDINATOR_LOG)

    locks_literal = ", ".join(
        _powershell_quote(path)
        for path in LOCK_FILES
    )

    script = f"""
$ErrorActionPreference = 'Stop'

$installer = {installer_literal}
$requestFile = {request_literal}
$logFile = {log_literal}
$lockFiles = @({locks_literal})

function Write-UpdateLog([string]$Message) {{
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -LiteralPath $logFile -Value "[$stamp] $Message"
}}

try {{
    Write-UpdateLog 'Update coordinator started.'

    if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) {{
        throw 'Verified installer file is missing.'
    }}

    $deadline = (Get-Date).AddSeconds({LOCK_WAIT_SECONDS})

    while ($true) {{
        $activeLocks = @(
            $lockFiles | Where-Object {{
                Test-Path -LiteralPath $_
            }}
        )

        if ($activeLocks.Count -eq 0) {{
            break
        }}

        if ((Get-Date) -ge $deadline) {{
            throw 'Timed out waiting for POS, Manager and Receiving to close.'
        }}

        Start-Sleep -Seconds 1
    }}

    Write-UpdateLog 'All desktop windows have closed.'

    if (Test-Path -LiteralPath $requestFile) {{
        Remove-Item -LiteralPath $requestFile -Force
    }}

    Write-UpdateLog 'Starting the Windows installer.'

    $process = Start-Process `
        -FilePath $installer `
        -ArgumentList @(
            '/UPDATE',
            '/VERYSILENT',
            '/SUPPRESSMSGBOXES',
            '/NORESTART'
        ) `
        -WorkingDirectory (Split-Path -Parent $installer) `
        -Wait `
        -PassThru

    Write-UpdateLog ("Installer finished with exit code: " + $process.ExitCode)

    if ($process.ExitCode -ne 0) {{
        throw "Installer failed with exit code $($process.ExitCode)."
    }}

    Write-UpdateLog 'Update installation completed.'

}}
catch {{
    Write-UpdateLog ("ERROR: " + $_.Exception.Message)

    if (Test-Path -LiteralPath $requestFile) {{
        Remove-Item -LiteralPath $requestFile -Force -ErrorAction SilentlyContinue
    }}

    exit 1
}}
"""

    try:
        COORDINATOR_PATH.write_text(
            script,
            encoding="utf-8-sig",
        )
    except OSError as exc:
        raise UpdateError(
            f"Could not prepare the update coordinator: {exc}"
        ) from exc

    return COORDINATOR_PATH


def launch_prepared_update(installer_path):
    """Launch the coordinator after the manager window has closed.

    The coordinator waits for all three desktop lock files to disappear.
    It then starts the verified installer in silent update mode.
    """

    if os.name != "nt":
        raise UpdateError(
            "Automatic installation is currently supported on Windows only."
        )

    installer_path = Path(installer_path).resolve()

    if not installer_path.is_file():
        raise UpdateError(
            "The downloaded installer could not be found."
        )

    coordinator = _build_coordinator(installer_path)

    powershell = os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"),
        "System32",
        "WindowsPowerShell",
        "v1.0",
        "powershell.exe",
    )

    if not os.path.isfile(powershell):
        raise UpdateError(
            "Windows PowerShell could not be found."
        )

    command = [
        powershell,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
        str(coordinator),
    ]

    try:
        subprocess.Popen(
            command,
            cwd=str(UPDATE_DIRECTORY),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=(
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            ),
        )

    except Exception as exc:
        raise UpdateError(
            f"Could not start the update coordinator: {exc}"
        ) from exc

    return installer_path


def start_update(installer_url, expected_sha256):
    """Backward-compatible download and coordinated update entry point.

    The caller must close its desktop window after this function succeeds.
    """

    installer_path = prepare_update(
        installer_url,
        expected_sha256,
    )

    launch_prepared_update(installer_path)

    return installer_path
