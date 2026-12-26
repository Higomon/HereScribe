# HereScribe

**日本語** | [English](README.en.md)

**ひとりで使う、外に出さない文字起こし。** 録音から議事録まで、自分のMacやPCの中で完結。

有料の文字起こしサービス [Rimo](https://rimo.app/) を意識し、同じような作業を手元だけで行うために開発。Rimo社とは無関係で、性能の比較は未実施。

**ベータ版（0.1.0）**：文字起こしから文書作成まで動作。長時間の実際の会議とメモリの少ないPCでは検証が不足。

![HereScribeの画面。文字起こしと話者](docs/images/ja-note.png)

## 特徴

| | |
|---|---|
| **外部送信なし** | 録音も文字も、クラウドのAIに送信なし。医療・法律・相談など、守秘義務のある仕事向け |
| **外出先から自宅へ** | スマホの録音を、[Tailscale](https://tailscale.com/)の暗号化通信で自宅や職場のMac・PCへ |
| **高い精度** | 最大3つの音声認識の結果を、AIが突き合わせて校正 |
| **選んだ所だけやり直し** | 用語辞書に言葉を登録 → 間違った区間だけ再文字起こし → **変わった箇所を色で表示** → 採用する区間を選択 |
| **話者の区別** | 誰の発言かを推定。音声と同期し、その場で聞き直し |
| **文書の作成** | 要約・議事録・報告書など。自分の書式も登録可能 |
| **自動の取り込み** | ボイスレコーダー、AirDrop、決めたフォルダ |
| **完了のメール通知** | 自動で取り込んだ録音の処理が終わるとGmailでお知らせ。ノートを開くリンク付きも可。録音と本文は送信なし |
| **AIの切り替え** | [Ollama](https://ollama.com/)のモデルを画面で選択 |
| **一人用** | 自分のMac・PC 1台と、自分の端末だけ。共有や利用者の管理はなし |
| **無料** | 利用者登録も月額料金もなし |
| **日本語と英語** | 録音も画面も対応 |

## 画面

| 辞書を登録して、選んだ区間だけやり直し | 議事録 |
|---|---|
| ![変わった箇所を色で表示](docs/images/ja-redo.png) | ![議事録](docs/images/ja-minutes.png) |

画面の内容は架空の会議。

## 処理の流れ

| 使う場面 | 自分の操作 | あとは自動 |
|---|---|---|
| **外出先** | スマホの画面で録音を選んで送信 | Tailscaleで自宅のMacへ → 文字起こし・校正 → スマホで結果を閲覧 |
| **ボイスレコーダー** | MacにUSBで接続 | 新しい録音を取り込み → 文字起こし・校正 → 議事録など → **メールで通知** |
| **iPhoneが手元** | AirDropでMacに送信 | 文字起こし・校正 → 議事録など → **メールで通知** |
| **Macの前** | 音声や動画を画面にドロップ | 文字起こし・校正 → 画面で確認 |

文書の自動作成とメール通知は、「設定」→「自動化」でオンにしたときだけ。レコーダーは初回に登録が必要。

録音1件の中身：

```mermaid
flowchart LR
  A[録音] --> B[音声認識 最大3つ] --> C[AIが突き合わせて校正] --> D[話者を区別] --> E[ノート] --> F[要約・議事録]
  E --> G[辞書を登録] --> H[選んだ区間だけやり直し] --> E
```

## 導入

ダウンロードは10〜30GB。回線により数分〜数時間。

### Mac

1. 「ターミナル」を開く（`⌘`+スペースで「ターミナル」と検索）
2. 次の1行を貼り付けて Enter

   ```bash
   curl -fsSL https://github.com/Higomon/HereScribe/releases/latest/download/install-mac.sh | bash
   ```

3. 終わると画面が開く。次からはデスクトップの「HereScribe」

<details><summary>ターミナルを使わない方法（dmg）</summary>

1. [HereScribe.dmg](https://github.com/Higomon/HereScribe/releases/latest/download/HereScribe.dmg) をダウンロードして開き、「Install HereScribe」をダブルクリック
2. 警告が出たら「完了」。「システム設定」→「プライバシーとセキュリティ」→下のほうの「このまま開く」
3. もう一度「このまま開く」。終わると画面が開く

警告の理由は、Appleの有料の開発者登録をしていないため。

</details>

### Windows（試験版）

1. [HereScribe-Setup.exe](https://github.com/Higomon/HereScribe/releases/latest/download/HereScribe-Setup.exe) をダウンロードして開く
2. 青い警告が出たら「詳細情報」→「実行」
3. 「始める」を押す。終わると画面が開く

警告の理由は、有料の署名を付けていないため。くわしくは [docs/windows.md](docs/windows.md)。

### AIエージェントに任せる

Claude Code や Codex に、このページのURLと「これをインストールして」。手順は [AGENTS.md](AGENTS.md)。

### 更新

新しい版が出ると、画面の上にお知らせ。「更新」を押すだけ。ノートと設定はそのまま。

## おすすめのPC

| | おすすめ | 最低限 |
|---|---|---|
| **Mac** | Appleシリコン、メモリ64GB | Appleシリコン、メモリ16GB、macOS 14 |
| **Windows** | NVIDIAのGPU（GPUメモリ24GB） | NVIDIAのGPU（GPUメモリ8GB）、メモリ16GB、Windows 10（22H2） |
| **空き容量** | 50GB | Mac 約30GB、Windows 約32GB |

- 「おすすめ」は動作を確認した構成。「最低限」は計算上の目安で、実機では未確認
- メモリが少ないほど校正のAIが小さくなり、誤りが増加

## 使っているモデル

すべて自分のMac・PCの中で動作。

| 役割 | 初めの設定 | 変更 |
|---|---|---|
| 音声認識 1 | Whisper large-v3 | 固定 |
| 音声認識 2 | Qwen3-ASR 1.7B | 固定 |
| 音声認識 3（日本語のみ） | Parakeet TDT-CTC 0.6B ja | 固定 |
| 話者の区別 | pyannote segmentation 3.0 ＋ 3D-Speaker CAM++ | 固定 |
| **校正・要約・議事録** | **Ollama の Gemma 4**（下の表） | **自由** |

| メモリ | 初めに入る Gemma 4 | 大きさ |
|---|---|---|
| Mac 34GB以上 | `gemma4:31b-nvfp4` | 約20GB |
| Mac 16〜33GB | `gemma4:e4b-nvfp4` | 約10GB |
| Windows GPU 12GB以上 | `gemma4:12b` | 約8GB |
| Windows GPU 8GB | `gemma4:e4b` | 約7GB |

- **AIの変更**：「設定」→「校正・文書のAI」。一覧から選ぶと自動でダウンロード
- **一覧にないモデル**：Ollama のモデル名を入力して追加
- **録音ごと・文書ごと**の使い分けも可能
- Ollama のクラウドモデルは使用不可（外部送信を防ぐため）
- モデルごとの誤り率と速さの比較は [docs/accuracy.md](docs/accuracy.md)

## 実測した性能

| 検証した環境 | 1時間の録音の処理時間 | 誤り率（日本語） | 誤り率（英語） |
|---|---|---|---|
| Mac Studio M5 Max、メモリ64GB | **約6分** | **3.0%** | **4.3%** |
| Mac Studio M3 Ultra、メモリ256GB | 約12分 | 未測定（M5 Maxと同じAI） | 未測定（同左） |
| Windows 11、RTX A5000（24GB）、メモリ47GB | 約8分（28分の録音から換算） | 4.1% | 5.9% |

- 誤り率は低いほど正確。3.0%なら100文字に3文字
- 公開の朗読音声（FLEURS）、日本語120文。英語はMacが120文、Windowsが40本。MacとWindowsは測り方と校正のAIが違うため、直接の比較は不可
- **実際の会議では誤りが増加。** 参考値は会議2件で19%と33%
- 同じ音声での比較：Whisper large-v3だけなら日本語5.1%、英語5.9%

測り方と限界は [docs/accuracy.md](docs/accuracy.md)。

## 外出先から使う

1. Mac・PCとスマホに [Tailscale](https://tailscale.com/download) を入れ、同じアカウントでログイン
2. 「設定」→「スマホ・PC」→「端末を追加」でQRコードを表示
3. スマホで読み取り、Macに出る4桁の番号を入力

- 通信は端末の間で暗号化。使えるのは、自分のアカウントの登録した端末だけ
- インターネットへの公開もルーターの設定も不要

## 使う前に

- **結果には誤りあり**：大事な箇所は録音で確認
- **保存データは暗号化なし**：MacはFileVault、WindowsはBitLockerで保護可能
- **守秘義務**：録音とソフトの利用が、職場の決まりや相手の同意に合うかを確認
- **ネットを使う場面**：導入、更新の確認、AIの取り寄せ、スマホとの接続、完了メール（オンのときだけ）

## ほかのソフトが向く場合

| したいこと | おすすめ |
|---|---|
| 話した言葉をその場で入力（音声入力） | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** |
| 会議中にその場で文字を表示 | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)**、[Meetily](https://github.com/Zackriya-Solutions/meetily) |
| Linux、NVIDIAのGPUがないWindows | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)**、[Vibe](https://github.com/thewh1teagle/vibe) |
| 複数人での利用と共有 | [Speakr](https://github.com/murtaza-nasir/speakr) |
| 日本語と英語以外の録音 | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)**、[TranscriptionSuite](https://github.com/homelab-00/TranscriptionSuite) |

クラウドのAIも選べるソフトあり。外に出せない録音では設定の確認が必要。

## もっとくわしく

- [使い方・設定・困ったとき・アンインストール](docs/guide.md)
- [安全のしくみ](docs/SECURITY.md)

## ライセンス

[Apache License 2.0](LICENSE)。もとにしたコードとモデルのライセンスは [NOTICE](NOTICE)。
