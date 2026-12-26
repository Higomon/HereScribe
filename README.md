# HereScribe

**日本語** | [English](README.en.md)

**ひとりで使う、外に出さない文字起こし。** 録音から議事録まで、自分のMacやPCの中で完結。

![HereScribeの画面。文字起こしと話者](docs/ja-note.png)

## 特徴

- **録音も文字も外部送信なし**：クラウドのAIは不使用。医療・法律・相談など、守秘義務のある仕事向け
- **外出先から自宅へ安全に送信**：スマホの録音を、[Tailscale](https://tailscale.com/)の暗号化通信で自宅や職場のMac・PCへ。処理はその中だけ
- **一人用のシンプルな設計**：自分のMac・PC 1台と、自分のスマホだけ。共有や利用者の管理はなし
- **高い精度**：最大3つの音声認識の結果を、AIが突き合わせて校正
- **話者の区別と音声の同期再生**：誰の発言かを推定。気になる箇所はその場で聞き直し
- **要約・議事録・報告書の作成**：自分の書式も登録可能
- **自動の取り込み**：AirDrop、ボイスレコーダー、決めたフォルダ
- **無料**：利用者登録も月額料金もなし
- **日本語と英語**：録音も画面も対応

| 一覧 | 議事録 |
|---|---|
| ![ノート一覧](docs/ja-home.png) | ![議事録](docs/ja-minutes.png) |

画面の内容は架空の会議。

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

警告の理由は、有料の署名を付けていないため。くわしくは [WINDOWS.md](WINDOWS.md)。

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

測り方と限界は [evaluation/RESULTS.md](evaluation/RESULTS.md)。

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

## もっとくわしく

- [使い方・設定・困ったとき・アンインストール](docs/guide.md)
- [安全のしくみ](SECURITY.md)

## ライセンス

[Apache License 2.0](LICENSE)。もとにしたコードとモデルのライセンスは [NOTICE](NOTICE)。
