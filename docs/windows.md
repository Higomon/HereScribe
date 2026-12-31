# Windows で使う（試験版）

NVIDIA の GPU がある Windows PC でも動く。画面、機能、ノートの形式は Mac 版と同じで、録音も本文も PC の外に送らない。

**試験版である。** 確かめたのは 1 台（Windows 11、RTX A5000 24 GB、メモリ約 47 GiB）だけである。[実録音 10 本の処理時間と保存の確認結果](accuracy.md#windows-で実録音を-10-本連続処理した結果)

## 必要なもの

- Windows 10（22H2）か 11、64 ビット
- **NVIDIA の GPU、GPU メモリ 8 GB 以上**（12 GB 以上をおすすめする）
- メモリ 16 GB 以上、空き容量 約 32 GB（入れたあとに使うのは約 23 GB）

| GPU のメモリ | AI による校正と文書作成 | 確認 |
|---|---|---|
| 24 GB | `gemma4:12b`（`gemma4:31b` も選べる） | 実機で確認 |
| 12〜16 GB | `gemma4:12b` | 使用量からの計算 |
| 8 GB | `gemma4:e4b`（誤りが増える） | 使用量からの計算 |
| 8 GB 未満、NVIDIA 以外 | 使えない | 導入の前に止まる |

GPU のない PC は、処理する側にはなれない。処理する Mac か PC がほかにあれば、そこへ録音を送り、結果を見るのには使える。つなぎ方はスマホと同じで、[「スマホから送る」の手順 3](guide.md#スマホから送る) に PC の場合も書いてある。

## 導入

1. [Windows版をダウンロード](https://github.com/Higomon/HereScribe/releases/download/v0.1.35/HereScribe-Windows-0.1.35.exe)し、「HereScribe-Windows」を開く
2. 青い警告（SmartScreen）が出たら「詳細情報」→「実行」を押す。有料の署名を付けていないためである
3. 「始める」を押す。終わると画面が開く

管理者の権限は要らない。PowerShell で入れるときは、次を実行する。

```powershell
curl.exe -fsSL -o "$env:TEMP\install-windows.ps1" https://github.com/Higomon/HereScribe/releases/latest/download/install-windows.ps1; powershell -ExecutionPolicy Bypass -File "$env:TEMP\install-windows.ps1"
```

- 始めに GPU、ドライバー、メモリ、空きを調べる。使えない PC では、何も取り寄せずに理由を出して止まる
- 途中で止まったら、もう一度開く。済んだ分はとばす
- **進まないときは、セキュリティソフトを見ること。** 新しいプログラムの通信を、許可するまで止めるものがある

## 使い方

デスクトップの「HereScribe」をダブルクリックする。消しても、録音と文字起こしは消えない。スタートメニューから開け、「設定」の「デスクトップのアイコン」で置き直せる。窓を出さずに裏で動くので、ブラウザを閉じても処理は続く。終えるときは「設定」のいちばん下の「HereScribeを終了」を押す。

- ログインしたら自動で始める：「設定」→「起動」の「ログイン時に起動」（初めはオフ）。スタートアップのフォルダに「HereScribe」を置く
- 設定と保存先：`%LOCALAPPDATA%\HereScribe`
- [会議資料](guide.md#会議資料を使う)の写し・文字・用語は `%LOCALAPPDATA%\HereScribe\jobs\<番号>\materials\` に保存。ノートと一緒に消え、音声だけを消したときは残る
- AI エージェント（MCP）：登録のしかたは [guide.md](guide.md#ai-エージェントから使うmcp) にある
- 消すとき：Windows の「設定」→「アプリ」→「インストールされているアプリ」→「HereScribe」→「アンインストール」。ノートと音声は、選ばなければ残る（[消えるもの](guide.md#アンインストール)）

## Mac 版との違い

- 認識の部品が違う（faster-whisper、qwen-asr、sherpa-onnx）。朗読での誤り率は[精度の測り方](accuracy.md)にある。Mac 版とは試験の音声が違うので、直接は比べられない
- Ollama は `%LOCALAPPDATA%\HereScribe` の中だけに入れ、「HereScribe」を開いている間だけ動かす。すでに Ollama が動いていれば、それを使う
- 保存データは暗号化しない。Windows の BitLocker（デバイスの暗号化）で守れる

## まだ確かめていないこと

- GPU メモリ 12 GB と 8 GB の PC
- スマホの実機との接続と、USB のボイスレコーダー（別の Mac のブラウザからの接続は確認済み）
- 会議の録音での正確さ
