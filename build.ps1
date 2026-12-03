param(
    [switch]$NoInstall,
    [switch]$SkipClean
)

$ErrorActionPreference = "Continue"
$PSNativeCommandUseErrorActionPreference = $false
Set-Location $PSScriptRoot

$initText = Get-Content -Raw -Encoding UTF8 (Join-Path $PSScriptRoot "app\__init__.py")
if ($initText -notmatch '__version__\s*=\s*"(\d+)\.(\d+)\.(\d+)"') {
    throw "Could not parse __version__ from app\__init__.py."
}
$verMajor = $Matches[1]
$verMinor = $Matches[2]
$verPatch = $Matches[3]
$verStr = "$verMajor.$verMinor.$verPatch"
$verTuple = "($verMajor, $verMinor, $verPatch, 0)"
$verInfoPath = Join-Path $PSScriptRoot "assets\version_info.txt"
if (Test-Path $verInfoPath) {
    $verInfo = Get-Content -Raw -Encoding UTF8 $verInfoPath
    $synced = $verInfo `
        -replace 'filevers=\(\d+,\s*\d+,\s*\d+,\s*\d+\)', "filevers=$verTuple" `
        -replace 'prodvers=\(\d+,\s*\d+,\s*\d+,\s*\d+\)', "prodvers=$verTuple" `
        -replace "StringStruct\('FileVersion',\s*'[^']+'\)", "StringStruct('FileVersion', '$verStr')" `
        -replace "StringStruct\('ProductVersion',\s*'[^']+'\)", "StringStruct('ProductVersion', '$verStr')"
    if ($synced -ne $verInfo) {
        Write-Host "Syncing assets\version_info.txt to version $verStr..."
        Set-Content -Path $verInfoPath -Value $synced -Encoding UTF8 -NoNewline
    }
}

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
