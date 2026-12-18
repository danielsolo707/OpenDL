# Install OpenDL for the current user. Review before running.
$Python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
& $Python -m pip install --user --upgrade opendl
& $Python -m opendl doctor
Write-Host "OpenDL installed. Try: opendl web"
