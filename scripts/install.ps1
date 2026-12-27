# 必要なものをすべて取り寄せ、最後に動作を確かめる。Windows 用（Mac は install.sh）。
# 管理者の権限は使わない。途中で止まったら、同じコマンドをもう一度実行する。済んだ分はとばす。
#
#   powershell -ExecutionPolicy Bypass -File install.ps1              文字起こしだけ
#   powershell -ExecutionPolicy Bypass -File install.ps1 -WithOllama  AI による校正と文書作成も使えるようにする
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Check       この PC で使えるかを調べるだけ。何も入れない
param([switch]$WithOllama, [switch]$Check, [switch]$NoShortcut)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$Program = Split-Path $PSScriptRoot
Set-Location -LiteralPath $Program
$HomeDir = if ($env:HERESCRIBE_HOME) { $env:HERESCRIBE_HOME } else { Join-Path $env:LOCALAPPDATA 'HereScribe' }
$UvVersion = '0.12.19'
$UvSha = '6dbb02d79e419522f1c500f0adb1cddcff0cda7d59b0d66ea7f5e3b4a1b2f5f0'
$Security = 'セキュリティソフトが、通信を許可するかを聞いていないかも確かめてください。'

function Stop-Here([string]$Text) { [Console]::Error.WriteLine($Text); exit 1 }
function Invoke-Step([string]$Problem, [scriptblock]$Step) {
    & $Step
    if ($LASTEXITCODE) { Stop-Here $Problem }
}

# 取り寄せを始める前に、この PC で何ができるかを確かめる。
if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    Stop-Here '64 ビットの Windows（Intel か AMD の CPU）が必要です。'
}
if ([Environment]::OSVersion.Version.Build -lt 19045) { Stop-Here 'Windows 10（22H2）以降が必要です。' }
$OtherWay = 'この PC では処理できませんが、処理する Mac か PC がほかにあれば、この PC のブラウザから使えます。'
$Smi = Join-Path $env:SystemRoot 'System32\nvidia-smi.exe'
$Rows = @()
if (Test-Path $Smi) {
    $Rows = @(& $Smi '--query-gpu=memory.total,driver_version,name' '--format=csv,noheader,nounits' | Where-Object { $_ -match '^\d+,' })
}
if (-not $Rows) { Stop-Here "NVIDIA の GPU が見つかりません。GPU があるときは、NVIDIA のドライバーを入れてください。`n$OtherWay" }
$Gpu = $Rows | Sort-Object { [int]($_ -split ',')[0] } -Descending | Select-Object -First 1
$GpuMemory, $Driver, $GpuName = ($Gpu -split ',', 3).Trim()
$GpuGB = [math]::Round([int]$GpuMemory / 1024)
$RamGB = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
New-Item -ItemType Directory -Force (Join-Path $HomeDir 'bin') | Out-Null
$FreeGB = [math]::Floor((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot([IO.Path]::GetFullPath($HomeDir)))).AvailableFreeSpace / 1e9)
"この PC：$GpuName（GPU メモリ $GpuGB GB）、メモリ $RamGB GB、空き 約 $FreeGB GB"
if ([int]$GpuMemory -lt 7600) { Stop-Here "GPU のメモリが足りません。8 GB 以上が必要です。`n$OtherWay" }
if ([version]$Driver -lt [version]'528.33') { Stop-Here "NVIDIA のドライバーが古すぎます（$Driver）。新しくしてから、もう一度実行してください。" }
if ($RamGB -lt 15) { Stop-Here "メモリが足りません。16 GB 以上が必要です。`n$OtherWay" }
foreach ($File in 'msvcp140.dll', 'vcruntime140_1.dll') {
    if (-not (Test-Path (Join-Path $env:SystemRoot "System32\$File"))) {
        Stop-Here "Microsoft Visual C++ 再頒布可能パッケージ（x64）が必要です。次を実行してから、もう一度試してください。`nwinget install --id Microsoft.VCRedist.2015+.x64"
    }
}
$AiGB = if ([int]$GpuMemory -ge 11000) { 13 } else { 12 }
if ($AiGB -eq 13) { '・文字起こし、AI による校正、文書作成が使えます。' }
else { '・文字起こしが使えます。AI による校正と文書作成は、小さいモデルを使うので誤りが増えます。' }
if (-not (Test-Path (Join-Path $HomeDir 'models\ready'))) {
    $Need = 19
    if ($WithOllama) { $Need += $AiGB }
    if ($FreeGB -lt $Need) { Stop-Here "空き容量が足りません。約 $Need GB 必要です。不要なファイルを消してから、もう一度実行してください。" }
}
if ($Check) { 'この PC で使えます。'; exit 0 }

# 本人だけが読めるようにする。AppData も、ほかのソフトが作ったアカウントに開いていることがある。
# 本人の名前で許すので、管理者として入れても、ふだんの権限で開ける。前に入れたものも、同じ権限にそろえる。
$Me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
# 許す相手だけの一覧を作って、丸ごと置き換える。前に付いた、ほかの人への許可は残らない。
$Private = "$HomeDir を、本人だけが読める設定にできません。"
try {
    $Acl = New-Object Security.AccessControl.DirectorySecurity
    $Acl.SetAccessRuleProtection($true, $false)
    foreach ($Id in $Me, 'S-1-5-18', 'S-1-5-32-544') {
        $Who = New-Object Security.Principal.SecurityIdentifier $Id
        $Acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule $Who, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
    }
    [IO.Directory]::SetAccessControl($HomeDir, $Acl)
} catch { Stop-Here "$Private`n$_" }
$Jobs = Join-Path $HomeDir 'jobs'
if (Test-Path $Jobs) { Invoke-Step $Private { & icacls.exe $Jobs /reset /T /C /Q | Out-Null } }  # 録音と文字起こし。そろわなければ進まない
& icacls.exe (Join-Path $HomeDir '*') /reset /T /C /Q | Out-Null
if ($LASTEXITCODE) { "注意：$HomeDir の一部の部品を、本人だけが読める設定にできませんでした。" }
$Config = Join-Path $HomeDir 'config.toml'
if (-not (Test-Path $Config)) { Copy-Item app\config.example.toml $Config }

'[1/4] プログラムの部品（約 3 GB）'
$Uv = Join-Path $HomeDir 'bin\uv.exe'
if (-not (Test-Path $Uv) -or ((& $Uv --version) -split ' ')[1] -ne $UvVersion) {
    $Zip = Join-Path $HomeDir 'uv.zip'
    Invoke-Step "uv を取り寄せられません。通信を確かめてください。$Security" {
        & curl.exe -fsSL --retry 3 -o $Zip "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip"
    }
    if ((Get-FileHash $Zip -Algorithm SHA256).Hash -ne $UvSha) { Remove-Item $Zip; Stop-Here 'uv が想定と違うため、使わずに止めました。' }
    Expand-Archive $Zip (Join-Path $HomeDir 'bin') -Force
    Remove-Item $Zip
}
# Python も環境もこのフォルダの中に作り、PC に元からあるものには触れない。
$env:UV_PYTHON_INSTALL_DIR = Join-Path $HomeDir 'python'
$env:UV_PROJECT_ENVIRONMENT = Join-Path $HomeDir 'venv'
$env:UV_CACHE_DIR = Join-Path $HomeDir 'cache'
$env:UV_PYTHON_INSTALL_REGISTRY = '0'
$env:UV_PYTHON_INSTALL_BIN = '0'
$env:UV_HTTP_TIMEOUT = '120'
Invoke-Step "プログラムの部品を取り寄せられません。通信と空き容量を確かめて、もう一度実行してください。$Security" {
    & $Uv sync --quiet --frozen --no-dev --managed-python --compile-bytecode
}
New-Item -ItemType File -Force (Join-Path $env:UV_PROJECT_ENVIRONMENT 'compiled') | Out-Null
Remove-Item -Recurse -Force $env:UV_CACHE_DIR -ErrorAction SilentlyContinue
$Python = Join-Path $HomeDir 'venv\Scripts\python.exe'
function Invoke-App([string]$Name) {
    & $Python -X utf8 -IB "app\$Name" @args
    if ($LASTEXITCODE) { exit 1 }
}

'[2/4] 認識用のモデル（約 9 GB。回線によっては時間がかかります）'
Invoke-App 'fetch_models.py'

'[3/4] Ollama'
if ($WithOllama) { Invoke-App 'setup_ollama.py' }
else {
    Invoke-App 'setup_ollama.py' '--no-disk-cache'
    'とばしました。校正と文書作成も使うときは、-WithOllama を付けて実行します。'
}

'[4/4] 動作の確認'
Invoke-App 'selftest.py'
if (-not $NoShortcut) { Invoke-App 'make_launcher.py' $Program }
'導入が終わりました。'
