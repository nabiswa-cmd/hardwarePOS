```powershell
<#
 Builds the Windows installer.

 Run:
 powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Version 1.0.1

 Output:
 dist\installer\WinesPOS-Setup-<version>.exe
#>

param(
    [string]$Version = "1.0.0",
    [switch]$SkipTests
)

$ErrorActionPreference = "Continue"
Set-Location (Split-Path $PSScriptRoot)

# ---------------------------------------------------------
# 1. Find or create a supported 64-bit Python environment
# ---------------------------------------------------------

if (-not (Test-Path ".build-venv\Scripts\python.exe")) {

    function Test-Py([string]$exe, [string[]]$prefix) {
        $old = $ErrorActionPreference
        $ErrorActionPreference = "Continue"

        try {
            $out = & $exe @prefix -c "import sys; print(sys.version_info[0]*100+sys.version_info[1], sys.maxsize > 2**32)" 2>$null

            if ($LASTEXITCODE -ne 0 -or -not $out) {
                return $false
            }

            $parts = ("$out").Trim().Split(" ")

            return (
                [int]$parts[0] -ge 312 -and
                $parts[1] -eq "True"
            )
        }
        catch {
            return $false
        }
        finally {
            $ErrorActionPreference = $old
        }
    }

    $pyExe = $null
    $pyPrefix = @()

    foreach ($v in "3.14", "3.13", "3.12") {
        if (
            (Get-Command py -ErrorAction SilentlyContinue) -and
            (Test-Py "py" @("-$v"))
        ) {
            $pyExe = "py"
            $pyPrefix = @("-$v")
            break
        }
    }

    if (
        -not $pyExe -and
        (Get-Command python -ErrorAction SilentlyContinue) -and
        (Test-Py "python" @())
    ) {
        $pyExe = "python"
    }

    if (-not $pyExe) {
        throw "Python 3.12 or newer (64-bit) was not found."
    }

    Write-Host "Creating build environment using $pyExe $($pyPrefix -join ' ')"

    & $pyExe @pyPrefix -m venv .build-venv

    if ($LASTEXITCODE -ne 0) {
        throw "Could not create the build environment."
    }
}

$py = ".\.build-venv\Scripts\python.exe"

if (-not (Test-Path $py)) {
    throw "Build Python environment is missing: $py"
}

# ---------------------------------------------------------
# 2. Install build dependencies
# ---------------------------------------------------------

Write-Host ""
Write-Host "Installing build dependencies..."

& $py -m pip install --upgrade pip

if ($LASTEXITCODE -ne 0) {
    throw "pip upgrade failed."
}

& $py -m pip install -r requirements.txt pyinstaller

if ($LASTEXITCODE -ne 0) {
    throw "Installing requirements failed."
}

# ---------------------------------------------------------
# 3. Configure build-time Django settings
# ---------------------------------------------------------

$env:DJANGO_SECRET_KEY = "build-only-not-used-by-the-shop"
$env:DB_ENGINE = "sqlite"
$env:DJANGO_DEBUG = "false"

# ---------------------------------------------------------
# 4. Collect static files BEFORE tests
# ---------------------------------------------------------

Write-Host ""
Write-Host "Collecting Django static files..."

& $py manage.py collectstatic --noinput

if ($LASTEXITCODE -ne 0) {
    throw "collectstatic failed."
}

# ---------------------------------------------------------
# 5. Run automated tests
# ---------------------------------------------------------

if (-not $SkipTests) {

    Write-Host ""
    Write-Host "Running pure Python tests..."

    $env:DJANGO_DEBUG = "true"

    & $py -m unittest discover -s tills\tests_pure -t .

    if ($LASTEXITCODE -ne 0) {
        throw "Pure Python unit tests failed. Fix the errors before building."
    }

    Write-Host ""
    Write-Host "Running Django application tests..."

    & $py manage.py test

    if ($LASTEXITCODE -ne 0) {
        throw "Django tests failed. Fix the errors before building."
    }

    $env:DJANGO_DEBUG = "false"
}
else {
    Write-Host ""
    Write-Host "WARNING: Automated tests were skipped."
}

# ---------------------------------------------------------
# 6. Build the Windows application using PyInstaller
# ---------------------------------------------------------

Write-Host ""
Write-Host "Building Windows application..."

& $py -m PyInstaller --noconfirm --clean packaging\winespos.spec

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed."
}
# ---------------------------------------------------------
# 7. Locate Inno Setup compiler (versions 6 and 7)
# ---------------------------------------------------------

Write-Host ""
Write-Host "Locating Inno Setup compiler..."

$iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source

if (-not $iscc) {
    $possiblePaths = @(
        "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 7\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
    )

    foreach ($candidate in $possiblePaths) {
        if (Test-Path $candidate) {
            $iscc = $candidate
            break
        }
    }
}

if (-not $iscc) {
    throw "Inno Setup compiler not found. Install Inno Setup 7 or 6."
}

Write-Host "Using compiler: $iscc"

# ---------------------------------------------------------
# 8. Compile the installer
# ---------------------------------------------------------

Write-Host ""
Write-Host "Compiling Windows installer version $Version..."

& $iscc "/DAppVersion=$Version" "packaging\WinesPOS.iss"

if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compilation failed."
}

# ---------------------------------------------------------
# 9. Confirm output
# ---------------------------------------------------------

$installer = "dist\installer\WinesPOS-Setup-$Version.exe"

if (-not (Test-Path $installer)) {
    throw "Build finished but the expected installer was not found: $installer"
}

Write-Host ""
Write-Host "=============================================="
Write-Host "BUILD COMPLETED SUCCESSFULLY"
Write-Host "=============================================="
Write-Host "Version:   $Version"
Write-Host "Installer: $installer"
Write-Host ""