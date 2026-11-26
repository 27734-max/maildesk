param(
    [switch]$NoInstall,
    [switch]$SkipClean
)

$ErrorActionPreference = "Continue"
$PSNativeCommandUseErrorActionPreference = $false
Set-Location $PSScriptRoot

$python = Join-Path $PSScriptRoot ".buildvenv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "Creating build environment..."
    python -m venv .buildvenv
}

if (-not $NoInstall) {
    & $python -m pip install --upgrade pip --quiet --disable-pip-version-check
    & $python -m pip install -r requirements-build.txt --quiet --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
}

if (-not $SkipClean) {
    if (Test-Path build) { Remove-Item -Recurse -Force build }
    if (Test-Path dist) { Remove-Item -Recurse -Force dist }
}

Write-Host "Building MailDesk.exe..."
& $python -m PyInstaller MailDesk.spec --noconfirm *>&1 | ForEach-Object { Write-Host $_ }
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$exe = Join-Path $PSScriptRoot "dist\MailDesk.exe"
if (-not (Test-Path $exe)) { throw "Build finished without dist\MailDesk.exe." }

Copy-Item $exe (Join-Path $PSScriptRoot "MailDesk.exe") -Force
Write-Host ""
Write-Host "Done: $exe"
Write-Host "Launch copy: $(Join-Path $PSScriptRoot 'MailDesk.exe')"
