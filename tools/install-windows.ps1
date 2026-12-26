# Installs HereScribe, or renews it in the same place. Notes and settings are not touched.
# ASCII only: Windows PowerShell 5.1 misreads other characters. tools/release.py fills in the version and SHA-256.
param([string]$Zip)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Version = '@VERSION@'
$Sha = '@SHA256@'
$HomeDir = if ($env:HERESCRIBE_HOME) { $env:HERESCRIBE_HOME } else { Join-Path $env:LOCALAPPDATA 'HereScribe' }
function Stop-Here([string]$Text) { [Console]::Error.WriteLine($Text); exit 1 }
if (Test-Path (Join-Path $HomeDir 'open.html')) {
    if (Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match 'app\\server\.py' }) {
        Stop-Here 'HereScribe is running. Quit it (Settings, last button) and try again.'
    }
}
New-Item -ItemType Directory -Force $HomeDir | Out-Null
$Own = -not $Zip
if ($Own) {
    $Zip = Join-Path $HomeDir 'program.zip'
    & curl.exe -fsSL --retry 3 -o $Zip "https://github.com/Higomon/HereScribe/releases/download/v$Version/HereScribe-$Version.zip"
    if ($LASTEXITCODE) { Stop-Here 'Download failed. Check your internet connection and security software.' }
}
if ((Get-FileHash $Zip -Algorithm SHA256).Hash -ne $Sha) { Stop-Here 'The file does not match the release, so it was not used.' }
$Program = Join-Path $HomeDir 'program'
foreach ($Name in "$Program.new", "$Program.old") { if (Test-Path $Name) { Remove-Item -Recurse -Force $Name } }
Expand-Archive $Zip "$Program.new"
if ($Own) { Remove-Item $Zip }
if (Test-Path $Program) { Rename-Item $Program 'program.old' }
Rename-Item "$Program.new" 'program'
if (Test-Path "$Program.old") { Remove-Item -Recurse -Force "$Program.old" }
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Program 'scripts\install.ps1') -WithOllama
if ($LASTEXITCODE) { exit 1 }
if (-not $env:HERESCRIBE_NO_OPEN) { & explorer.exe (Join-Path $Program 'scripts\start.cmd') }
exit 0
