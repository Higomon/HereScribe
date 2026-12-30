# HereScribe を消す。Windows 用（Mac は uninstall.sh）。「設定」の「インストールされているアプリ」から動く。
#
#   uninstall.ps1                 窓を出し、選んでもらってから消す
#   uninstall.ps1 -Show           何が消えるかを出すだけ
#   uninstall.ps1 -Quiet          窓を出さずに消す。ノート、音声、設定は残す
#   uninstall.ps1 -Quiet -Notes   ノートと音声もごみ箱へ。設定も消す
#
# 名前の分かっているものだけを消す。知らないファイルが残っていれば、フォルダごと残す。
param([switch]$Show, [switch]$Quiet, [switch]$Notes)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Set-Location -LiteralPath $env:SystemRoot  # 消すフォルダを作業場所にしない
$HomeDir = if ($env:HERESCRIBE_HOME) { $env:HERESCRIBE_HOME } else { Join-Path $env:LOCALAPPDATA 'HereScribe' }
$HomeDir = [IO.Path]::GetFullPath($HomeDir).TrimEnd('\')
$Test = [bool]$env:UNINSTALL_TEST  # 試験では、偽の場所だけを使う
$Key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\HereScribe'
$Left = New-Object Collections.Generic.List[string]

# 取り違えた場所を消さない。HereScribe が入っていた跡がある、専用のフォルダだけを扱う。
$Known = @($env:USERPROFILE, $env:LOCALAPPDATA, $env:APPDATA, $env:SystemRoot, $env:ProgramFiles) | ForEach-Object { "$_".TrimEnd('\') }
$Marks = 'program\app\server.py', 'venv\compiled', 'config.toml' | Where-Object { Test-Path -LiteralPath (Join-Path $HomeDir $_) }
if ($HomeDir.Length -le 3 -or $Known -contains $HomeDir -or ((Test-Path -LiteralPath $HomeDir) -and -not $Marks -and (Get-ChildItem -LiteralPath $HomeDir -Force))) {
    [Console]::Error.WriteLine("HereScribe のフォルダではありません: $HomeDir")
    exit 2
}

function Read-Setting([string]$Name) {  # config.toml の 1 行。読めなければ ?
    $File = Join-Path $HomeDir 'config.toml'
    if (-not (Test-Path -LiteralPath $File)) { return '' }
    $Line = [IO.File]::ReadAllLines($File) | Where-Object { $_ -match "^\s*$Name\s*=" } | Select-Object -Last 1
    if (-not $Line) { return '' }
    if ($Line -match "^[^=]*=\s*'([^']*)'\s*(#.*)?$") { $Value = $Matches[1] }
    elseif ($Line -match '^[^=]*=\s*"((?:[^"\\]|\\\\)*)"\s*(#.*)?$') { $Value = $Matches[1].Replace('\\', '\') }
    else { return '?' }
    if ($Value -match '^~[\\/]') { $Value = Join-Path $env:USERPROFILE $Value.Substring(2) }
    $Value
}
function Get-Place([string]$Setting, [string]$Name) {
    $Chosen = Read-Setting $Setting
    if (-not $Chosen) { return Join-Path $HomeDir $Name }
    if ($Chosen -notmatch '^([A-Za-z]:[\\/]|\\\\)') { return '?' }
    Join-Path $Chosen "HereScribe-$Name"
}
function Read-Json([string]$Name, [string]$Field) {
    try { "$(([IO.File]::ReadAllText((Join-Path $HomeDir $Name)) | ConvertFrom-Json).$Field)" } catch { '' }
}
function Get-GB([string[]]$Places) {
    $Sum = 0
    foreach ($P in $Places) {
        if (Test-Path -LiteralPath $P) { $Sum += (Get-ChildItem -LiteralPath $P -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum }
    }
    [math]::Round($Sum / 1GB)
}
$Data = Get-Place 'data_dir' 'jobs'
$Models = Get-Place 'models_dir' 'models'
$Audio = Read-Json 'audio.json' 'folder'
$Inside = 'program', 'program.new', 'program.old', 'venv', 'venv.new', 'venv.old', 'python', 'cache', 'ollama', 'ollama.new', 'ollama.old',
    'bin\uv.exe', 'bin\uvx.exe', 'bin\uvw.exe', 'uv.zip', 'program.zip', 'ollama.zip', 'lock', 'login', 'running', 'switching', 'update-failed',
    'update.json', 'open.html', 'server.log', 'ollama.log', 'icon.ico', 'manifest.json'
$Settings = 'config.toml', 'audio.json', 'auto.json', 'dictionary.json', 'formats.json', 'keep.json', 'llm.json', 'llm.txt', 'mail.json', 'remote.json'
$Count = if ($Data -ne '?' -and (Test-Path -LiteralPath $Data)) { @(Get-ChildItem -LiteralPath $Data -Directory | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'meta.json') }).Count } else { 0 }

if ($Show) {
    "size=$(Get-GB (@('program', 'venv', 'python', 'ollama' | ForEach-Object { Join-Path $HomeDir $_ }) + $Models))"
    "notes=$Count"; "data=$Data"; "audio=$Audio"
    exit 0
}

function Test-There([string]$P) { [IO.File]::Exists($P) -or [IO.Directory]::Exists($P) }
function Remove-Now([string]$P) {  # 戻せない消し方。ノートと音声には使わない
    for ($I = 0; $I -lt 10 -and (Test-There $P); $I++) {
        if ($I) { Start-Sleep -Milliseconds 700 }  # 終えた直後は、まだ開いていることがある
        # rd は、つないだ先（ジャンクション）の中身を消さず、長いパスも消せる
        if ([IO.Directory]::Exists($P)) { $env:HS_GONE = "\\?\$P"; & "$env:SystemRoot\System32\cmd.exe" /v:on /d /c 'rd /s /q "!HS_GONE!"' 2>$null | Out-Null }
        else { try { [IO.File]::Delete($P) } catch { } }
    }
    if (Test-There $P) { $Left.Add($P) }
}
function Move-ToBin([string]$P) {  # ごみ箱に入れられなければ、消さずに残す
    if (-not (Test-There $P)) { return }
    if ($Test) { if ($env:UNINSTALL_BIN) { Move-Item -LiteralPath $P $env:UNINSTALL_BIN } }
    else {
        Add-Type -AssemblyName Microsoft.VisualBasic
        try { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($P, 'OnlyErrorDialogs', 'SendToRecycleBin') } catch { }
    }
    if (Test-There $P) { $Left.Add($P) }
}
function Clear-Empty([string]$P) { try { [IO.Directory]::Delete($P) } catch { } }

function Stop-App {
    # 画面の「終了」と同じ頼み方をし、書きかけを残さない
    try {
        $Page = [IO.File]::ReadAllText((Join-Path $HomeDir 'open.html'))
        if ($Page -match '(http://127\.0\.0\.1:\d+)/#([a-f0-9]{64})') {
            $At = $Matches[1]; $Secret = $Matches[2]; $Head = @{ Origin = $At; 'X-Voice' = '1' }
            Invoke-WebRequest -UseBasicParsing "$At/session" -Method Post -Headers $Head -Body "{`"key`":`"$Secret`"}" -SessionVariable Web -TimeoutSec 5 | Out-Null
            Invoke-WebRequest -UseBasicParsing "$At/quit" -Method Post -Headers $Head -Body '{}' -WebSession $Web -TimeoutSec 5 | Out-Null
            for ($I = 0; $I -lt 40 -and (Test-Path -LiteralPath (Join-Path $HomeDir 'open.html')); $I++) { Start-Sleep -Milliseconds 500 }
            Start-Sleep 1
        }
    } catch { }
    Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith("$HomeDir\", 'OrdinalIgnoreCase') -and $_.ProcessId -ne $PID } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Remove-App([bool]$WithNotes) {
    Stop-App
    $Links = if ($Test) { @($env:UNINSTALL_LINKS) } else { @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Startup')) }
    foreach ($Folder in $Links) { if ($Folder) { Remove-Now (Join-Path $Folder 'HereScribe.lnk') } }
    if (-not $Test) {
        $Account = Read-Json 'mail.json' 'account'
        if ($Account) { & "$env:SystemRoot\System32\cmdkey.exe" "/delete:local-transcribe-mail:$Account" 2>$null | Out-Null }
        if ([Environment]::GetEnvironmentVariable('OLLAMA_KV_CACHE_DISK_SIZE', 'User') -eq '0') { [Environment]::SetEnvironmentVariable('OLLAMA_KV_CACHE_DISK_SIZE', $null, 'User') }
    }
    if ($WithNotes) {
        if ($Data -eq '?') { $Left.Add('config.toml: data_dir') } else { Move-ToBin $Data }
        if ($Audio) {
            $Root = Split-Path $Audio
            $Leaf = Split-Path $Audio -Leaf
            if ('2_処理済', '2_Processed' -contains $Leaf -and (Split-Path $Root -Leaf) -eq 'HereScribe') {
                foreach ($N in '2_処理済', '1_未処理', '2_Processed', '1_Unprocessed') { Move-ToBin (Join-Path $Root $N) }
                Clear-Empty $Root
            } elseif ('文字起こし済み', '音声ノート' -contains $Leaf) { Move-ToBin $Audio }
        }
    }
    if ($Models -eq '?') { $Left.Add('config.toml: models_dir') } else { Remove-Now $Models }
    foreach ($N in $Inside) { Remove-Now (Join-Path $HomeDir $N) }
    Clear-Empty (Join-Path $HomeDir 'bin')
    if ($WithNotes -and -not $Left.Count) { foreach ($N in $Settings) { Remove-Now (Join-Path $HomeDir $N) } }
    Clear-Empty $HomeDir
    # 残ったものがあれば、一覧にも残して、やり直せるようにする
    if (-not $Test -and -not (Test-Path -LiteralPath (Join-Path $HomeDir 'program'))) { Remove-Item $Key -Recurse -ErrorAction SilentlyContinue }
}

if ($Quiet) {
    Remove-App $Notes
    $Left | ForEach-Object { "left=$_" }
    exit [int][bool]$Left.Count
}

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace HereScribe -Name Screen -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'
[HereScribe.Screen]::SetProcessDPIAware() | Out-Null
[Windows.Forms.Application]::EnableVisualStyles()
$Ja = [Globalization.CultureInfo]::CurrentUICulture.Name.StartsWith('ja')
function T([string]$A, [string]$B) { if ($Ja) { $A } else { $B } }
$Box = New-Object Windows.Forms.Form
$Box.Text = T 'HereScribeをアンインストール' 'Uninstall HereScribe'
$Box.Font = New-Object Drawing.Font $(if ($Ja) { 'Yu Gothic UI' } else { 'Segoe UI' }), 10
$Box.FormBorderStyle = 'FixedSingle'; $Box.MaximizeBox = $false; $Box.StartPosition = 'CenterScreen'; $Box.BackColor = 'White'
$U = $Box.Font.Height
$Picture = Join-Path $HomeDir 'program\app\uninstall-icon.png'
if (Test-Path -LiteralPath $Picture) {  # 絵のファイルを開いたままにしない
    $Bitmap = New-Object Drawing.Bitmap (New-Object IO.MemoryStream (, [IO.File]::ReadAllBytes($Picture)))
    $Box.Icon = [Drawing.Icon]::FromHandle((New-Object Drawing.Bitmap $Bitmap, 64, 64).GetHicon())
    $Face = New-Object Windows.Forms.PictureBox
    $Face.Image = $Bitmap; $Face.SizeMode = 'Zoom'; $Face.SetBounds($U * 2, $U * 2 - 4, $U * 3, $U * 3)
    $Box.Controls.Add($Face)
}
function New-Text([string]$Text, [int]$X, [int]$Y, [int]$W, [int]$H) {
    $L = New-Object Windows.Forms.Label
    $L.Text = $Text; $L.SetBounds($X, $Y, $W, $H); $L.UseMnemonic = $false
    $Box.Controls.Add($L); $L
}
$Title = New-Text $Box.Text ($U * 6) ($U * 2 - 4) ($U * 20) ($U * 2)
$Title.Font = New-Object Drawing.Font $Box.Font.FontFamily, 13, ([Drawing.FontStyle]::Bold)
$Detail = New-Text (T 'プログラム、音声認識のモデル、校正・文書のAIを消去' 'Removes the program, speech models and AI model') ($U * 6) ($U * 4 - 4) ($U * 20) ($U * 2)
$Tick = New-Object Windows.Forms.CheckBox
$Where = @($Data); if ($Audio) { $Where += Split-Path $Audio }
$Y = $U * 6 + 8
if ($Count -or $Audio) {
    $Tick.Text = T "ノート${Count}件と音声もごみ箱へ" "Also move $Count notes and the audio to the Recycle Bin"
    $Tick.SetBounds($U * 6, $Y, $U * 20, $U + 10); $Box.Controls.Add($Tick)
    $Small = New-Text ($Where -join "`n") ($U * 6 + 18) ($Y + $U + 12) ($U * 20) ($U * 2 + 6)
    $Small.ForeColor = 'DimGray'; $Small.Font = New-Object Drawing.Font $Box.Font.FontFamily, 8.5; $Small.AutoEllipsis = $true
    $Y += $U * 4
}
$Bar = New-Object Windows.Forms.ProgressBar
$Bar.Style = 'Marquee'; $Bar.Visible = $false; $Bar.SetBounds($U * 6, $U * 6 + 8, $U * 20, [int]($U / 2)); $Box.Controls.Add($Bar)
$Go = New-Object Windows.Forms.Button; $Stop = New-Object Windows.Forms.Button
$Go.Text = T 'アンインストール' 'Uninstall'; $Stop.Text = T 'キャンセル' 'Cancel'
$Stop.SetBounds($U * 13, $Y + 10, $U * 6, $U * 2 - 4); $Go.SetBounds($U * 19 + 10, $Y + 10, $U * 7 - 10, $U * 2 - 4)
$Go.FlatStyle = 'System'; $Stop.FlatStyle = 'System'
$Box.Controls.AddRange(@($Stop, $Go)); $Box.ClientSize = New-Object Drawing.Size ($U * 28), ($Y + $U * 3 + 10)
$Box.AcceptButton = $Stop; $Box.CancelButton = $Stop; $Box.ActiveControl = $Stop  # Enter キーでは消さない
$script:Busy = $false
$Stop.Add_Click({ $Box.Close() })
$Box.Add_FormClosing({ if ($script:Busy) { $_.Cancel = $true } })
$Go.Add_Click({
    $script:Busy = $true
    $Chosen = $Tick.Checked
    $Go.Visible = $false; $Stop.Enabled = $false; $Tick.Visible = $false; if ($Small) { $Small.Visible = $false }
    $Title.Text = T 'アンインストール中' 'Uninstalling'; $Detail.Text = ''; $Bar.Visible = $true
    $Box.Refresh(); [Windows.Forms.Application]::DoEvents()
    Remove-App $Chosen
    $script:Busy = $false
    $Bar.Visible = $false; $Stop.Enabled = $true; $Stop.Text = T '閉じる' 'Close'
    if ($Left.Count) { $Title.Text = T '一部が残りました' 'Some items remain'; $Text = $Left -join "`n" }
    else {
        $Title.Text = T 'アンインストール完了' 'Uninstalled'
        $Text = if ($Chosen) { T 'ノートと音声はごみ箱の中' 'Notes and audio are in the Recycle Bin.' } elseif ($Count) { (T '残したノート：' 'Notes kept in: ') + $Data } else { '' }
    }
    $Detail.SetBounds($U * 6, $U * 4 - 4, $U * 20, $U * 5); $Detail.Text = $Text
})
[void]$Box.ShowDialog()
exit [int][bool]$Left.Count
