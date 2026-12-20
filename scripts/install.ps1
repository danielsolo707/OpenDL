# Install OpenDL for the current user on Windows. Review before running.
param(
    [switch]$Full,
    [switch]$NoPathUpdate
)
$ErrorActionPreference = "Stop"

$Python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
if (-not (Get-Command $Python -ErrorAction SilentlyContinue)) {
    Write-Error "Python 3.10+ was not found on PATH. Install Python from https://www.python.org/downloads/ (check 'Add Python to PATH') or download the portable zip from GitHub Releases."
    exit 1
}

$VerOk = & $Python -c "import sys; print(1 if sys.version_info >= (3, 10) else 0)"
if ($LASTEXITCODE -ne 0 -or $VerOk.Trim() -ne "1") {
    $VerStr = & $Python --version 2>&1
    Write-Error "OpenDL requires Python 3.10 or newer (found: $VerStr)."
    exit 1
}

$PkgSpec = if ($Full) { "opendl-cli[all]" } else { "opendl-cli" }

if (Get-Command pipx -ErrorAction SilentlyContinue) {
    pipx install --force $PkgSpec
} else {
    & $Python -m pip install --user --upgrade $PkgSpec
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Installation failed. Try again or download the portable Windows zip from GitHub Releases."
        exit $LASTEXITCODE
    }
    $UserScripts = (& $Python -c "import sysconfig; print(sysconfig.get_path('scripts', 'nt_user') or '')" 2>$null).Trim()
    if ($UserScripts -and (Test-Path $UserScripts)) {
        $CurrentUserPath = [Environment]::GetEnvironmentVariable("Path", "User")
        $Entries = @()
        if ($CurrentUserPath) {
            $Entries = $CurrentUserPath -split ";" | Where-Object { $_.Trim() -ne "" }
        }
        $AlreadyPresent = $false
        foreach ($e in $Entries) {
            if ($e.TrimEnd("\").ToLowerInvariant() -eq $UserScripts.TrimEnd("\").ToLowerInvariant()) {
                $AlreadyPresent = $true
                break
            }
        }
        if (-not $AlreadyPresent) {
            if ($NoPathUpdate) {
                Write-Warning "'opendl' scripts folder is not on your User PATH: $UserScripts"
                Write-Host "Run 'python -m opendl web', or add that folder to your PATH."
            } else {
                $NewUserPath = if ($CurrentUserPath) { "$CurrentUserPath;$UserScripts" } else { $UserScripts }
                [Environment]::SetEnvironmentVariable("Path", $NewUserPath, "User")
                $env:Path = "$env:Path;$UserScripts"
                Write-Host "Added $UserScripts to your User PATH. Restart open terminals so 'opendl' is recognized everywhere."
            }
        }
    }
}

$OpendlCmd = Get-Command opendl -ErrorAction SilentlyContinue
if ($OpendlCmd) {
    & $OpendlCmd.Source setup
    & $OpendlCmd.Source doctor
} else {
    Write-Warning "'opendl' is not yet on PATH in this session. Running via 'python -m opendl':"
    & $Python -m opendl setup
    & $Python -m opendl doctor
}
Write-Host ""
Write-Host "OpenDL installed & browser auto-wake configured! Click any download link in Chrome/Edge/Firefox or run: opendl web"
