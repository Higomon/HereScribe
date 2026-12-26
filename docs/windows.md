# Windows で使う（試験版）

NVIDIA の GPU がある Windows PC でも動きます。画面、機能、ノートの形式は Mac 版と同じで、録音も本文も PC の外に送りません。

**試験版です。** 確かめたのは 1 台（Windows 11、RTX A5000 24 GB、メモリ 47 GB）だけです。

## 必要なもの

- Windows 10（22H2）か 11、64 ビット
- **NVIDIA の GPU、GPU メモリ 8 GB 以上**（12 GB 以上をおすすめします）
- メモリ 16 GB 以上、空き容量 約 32 GB（入れたあとに使うのは約 23 GB）

| GPU のメモリ | AI による校正と文書作成 | 確認 |
|---|---|---|
| 24 GB | `gemma4:12b`（`gemma4:31b` も選べます） | 実機で確認 |
| 12〜16 GB | `gemma4:12b` | 使用量からの計算 |
| 8 GB | `gemma4:e4b`（誤りが増えます） | 使用量からの計算 |
| 8 GB 未満、NVIDIA 以外 | 使えません | 導入の前に止まります |

GPU のない PC は、処理する側にはなれません。処理する Mac か PC がほかにあれば、そこへ録音を送り、結果を見るのには使えます（[くわしい説明の「スマホから送る」](guide.md#スマホから送る)）。

## 導入

1. [HereScribe-Setup.exe](https://github.com/Higomon/HereScribe/releases/latest/download/HereScribe-Setup.exe) をダウンロードして開きます
2. 青い警告（SmartScreen）が出たら「詳細情報」→「実行」を押します。有料の署名を付けていないためです
3. 「始める」を押します。終わると画面が開きます

管理者の権限は要りません。PowerShell で入れるときは、次を実行します。

```powershell
curl.exe -fsSL -o "$env:TEMP\install-windows.ps1" https://github.com/Higomon/HereScribe/releases/latest/download/install-windows.ps1; powershell -ExecutionPolicy Bypass -File "$env:TEMP\install-windows.ps1"
```

- 始めに GPU、ドライバー、メモリ、空きを調べます。使えない PC では、何も取り寄せずに理由を出して止まります
- 途中で止まったら、もう一度開きます。済んだ分はとばします
- **進まないときは、セキュリティソフトを見てください。** 新しいプログラムの通信を、許可するまで止めるものがあります

## 使い方

デスクトップの「HereScribe」をダブルクリックします。消しても、録音と文字起こしは消えません。スタートメニューから開け、「設定」の「デスクトップのアイコン」で置き直せます。窓を出さずに裏で動くので、ブラウザを閉じても処理は続きます。終えるときは「設定」のいちばん下の「HereScribeを終了」を押します。

- 設定と保存先：`%LOCALAPPDATA%\HereScribe`
- AI エージェント（MCP）：`claude mcp add --scope user herescribe -- cmd /c "%LOCALAPPDATA%\HereScribe\program\scripts\mcp.cmd"`
- 消すとき：`%LOCALAPPDATA%\HereScribe`、スタートメニューとデスクトップの「HereScribe」を捨てます

## Mac 版との違い

- 認識の部品が違います（faster-whisper、qwen-asr、sherpa-onnx）。朗読での誤り率は Mac 版とほぼ同じです
- Ollama は `%LOCALAPPDATA%\HereScribe` の中だけに入れ、「HereScribe」を開いている間だけ動かします。すでに Ollama が動いていれば、それを使います
- 保存データは暗号化しません。Windows の BitLocker（デバイスの暗号化）で守れます

## まだ確かめていないこと

- GPU メモリ 12 GB と 8 GB の PC
- スマホの実機との接続と、USB のボイスレコーダー（別の Mac のブラウザからの接続は確認済み）
- 会議の録音での正確さ
