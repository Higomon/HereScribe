# HereScribe-Setup-版.exe を作る（Windows で実行）。Windows に入っているコンパイラだけを使う。
#   powershell -ExecutionPolicy Bypass -File tools\make_setup.ps1 <release.py の出力先>
param([Parameter(Mandatory)][string]$Out)
$ErrorActionPreference = 'Stop'
$Out = (Resolve-Path $Out).Path
$Archive = (Get-ChildItem $Out -Filter 'HereScribe-*.zip' | Select-Object -First 1)
$Version = $Archive.BaseName -replace '^HereScribe-'
$Work = Join-Path $env:TEMP ('herescribe-build-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $Work | Out-Null
try {
    $Code = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'setup.cs'), [Text.Encoding]::UTF8).Replace('@VERSION@', $Version)
    [IO.File]::WriteAllText("$Work\setup.cs", $Code, (New-Object Text.UTF8Encoding $true))
    # PNG を 1 枚だけ入れた、アイコンの形式
    $Png = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot '..\app\app-icon.png'))
    $Head = [byte[]](0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 1, 0, 32, 0) + [BitConverter]::GetBytes([int]$Png.Length) + [BitConverter]::GetBytes([int]22)
    [IO.File]::WriteAllBytes("$Work\icon.ico", $Head + $Png)
    & "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /optimize "/out:$Out\HereScribe-Setup-$Version.exe" "/win32icon:$Work\icon.ico" `
        "/resource:$($Archive.FullName),program.zip" "/resource:$Out\install-windows.ps1,install-windows.ps1" /r:System.Windows.Forms.dll /r:System.Drawing.dll "$Work\setup.cs"
    if ($LASTEXITCODE) { exit 1 }
    "$Out\HereScribe-Setup-$Version.exe"
} finally { Remove-Item -Recurse -Force $Work }
