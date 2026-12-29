# HereScribe

**日本語** | [English](README.en.md)

[![公開中の版](https://img.shields.io/github/v/release/Higomon/HereScribe?label=version&color=ffe45c&labelColor=1d1d1f)](https://github.com/Higomon/HereScribe/releases/latest)

## 外に出せない録音のための、文字起こし

<img src="docs/images/ja-cloud-vs-home.png" width="828" alt="クラウド型の文字起こしは、録音が他社のサーバーへ飛んでいく。HereScribeは、レコーダーもパソコンも文字起こしも家の中で終わり、録音が外に出ない">

**録音も、文字も、議事録も、自分のパソコンの中だけ。** 守秘義務のある仕事に。

- **他社に送らない** — 文字起こしも議事録も、自分のパソコンの中のAIが作成
- **誰にも預けない** — 利用者登録なし。録音も文字も、開発者には届かない
- **ネットを切っても動く** — 入れたあとは、インターネットなしで文字起こしも校正もできる
- **確かめられる** — プログラムはすべて公開。[録音と文字の守り方](docs/SECURITY.md)

## ダウンロード

- [**Mac版をダウンロード**](https://github.com/Higomon/HereScribe/releases/download/v0.1.31/HereScribe-Mac-0.1.31.dmg) — Mシリーズのチップ、メモリ16GB以上（おすすめは64GB）
- [**Windows版をダウンロード**](https://github.com/Higomon/HereScribe/releases/download/v0.1.31/HereScribe-Windows-0.1.31.exe)（試験版） — NVIDIA製のグラフィックボード、専用メモリ8GB以上

### 入れ方

<details>
<summary><b>Macに入れる手順</b></summary>

1. [**Mac版をダウンロード**](https://github.com/Higomon/HereScribe/releases/download/v0.1.31/HereScribe-Mac-0.1.31.dmg)
2. 「ダウンロード」フォルダに入った **HereScribe-Mac** をダブルクリック
3. 出てきた **Install HereScribe** をダブルクリック
4. 警告が出たら「完了」を押し、「システム設定」→「プライバシーとセキュリティ」の下のほうにある「このまま開く」を押す。もう一度聞かれたら、同じく「このまま開く」
5. あとは待つだけ。終わると画面が開く

</details>

<details>
<summary><b>Windows（試験版）に入れる手順</b></summary>

1. [**Windows版をダウンロード**](https://github.com/Higomon/HereScribe/releases/download/v0.1.31/HereScribe-Windows-0.1.31.exe)
2. 「ダウンロード」フォルダに入った **HereScribe-Windows** をダブルクリック
3. 青い警告が出たら「詳細情報」→「実行」を押す
4. 「始める」を押して待つ。終わると画面が開く

</details>

必要なものはすべて自動で入る。10〜30GBを取り寄せるため、数分〜数時間かかる。

うまくいかないとき：[Mac](docs/guide.md#うまくいかないとき) ・ [Windows](docs/windows.md#導入)　／　[ほかの入れ方](docs/details.md#インストール)

## 使い方

録音する道具は、AでもBでも。両方でもよい。

<img src="docs/images/ja-way-voice-recorder.png" width="838" alt="A. レコーダーで録る。つなぐだけで、文字になる。1 録音、2 パソコンにつなぐ、3 自動で文字起こし、4 メールでお知らせ">

[レコーダーの登録のしかた](docs/details.md#自動でインポートするには)（最初の1回だけ）

<img src="docs/images/ja-way-phone.png" width="838" alt="B. スマホで録る。外出先から、自分のパソコンへ送る。1 スマホで録音、2 暗号化して送信、3 自宅のパソコンが受信、4 文字起こし・議事録">

[スマホとパソコンのつなぎ方](docs/phone.md)（最初の1回だけ。通信アプリの[Tailscale](https://tailscale.com/)を両方に入れる）

送り先は他社のサーバーではなく、自分のパソコン。中身を読めるのは自分のスマホとパソコンだけ。

<br>

## 特徴

<p>
<img src="docs/images/ja-feature-2.png" width="408" alt="つなぐだけ、送るだけ。レコーダーをつなぐか、スマホから送信。終わったらメールでお知らせ"> &nbsp;
<img src="docs/images/ja-feature-3.png" width="408" alt="誤りは100文字に約3文字。朗読での実測。音声認識AI「Whisper」だけの場合より約4割少ない">
</p>

<p>
<img src="docs/images/ja-feature-8.png" width="408" alt="小さな声も、聞き取りやすく。走行音などの雑音を抑え、声を強調。元の録音もそのまま聞ける"> &nbsp;
<img src="docs/images/ja-feature-4.png" width="408" alt="間違いは、そこだけやり直し。言葉を辞書に登録して再文字起こし。変わった箇所は色で表示">
</p>

<p>
<img src="docs/images/ja-feature-5.png" width="408" alt="書式は自由自在。議事録、報告書、カルテの下書き。自分のテンプレートも登録"> &nbsp;
<img src="docs/images/ja-feature-6.png" width="408" alt="丸ごとバックアップ。録音・文字・議事録を1つのファイルに。あとから読み込んで復元">
</p>

<p>
<img src="docs/images/ja-feature-7.png" width="828" alt="無料。利用者登録なし。月額料金なし。文字起こしの時間制限もなし">
</p>

## 実際の画面

<p>
<img src="docs/images/ja-home.png" width="828" alt="最初の画面。録音を入れる黄色い枠、パソコンとレコーダーの空き容量、ノート一覧">
</p>

<p>
<img src="docs/images/ja-step1.png" width="408" alt="1. 録音を入れる。「文字起こしを開始」を押す画面"> &nbsp;
<img src="docs/images/ja-step2.png" width="408" alt="2. 待つ。進み具合と終了予定の時刻が出る画面">
</p>

<p>
<img src="docs/images/ja-step3.png" width="408" alt="3. 誰が何を話したか分かる。話者ごとに分かれた文字起こし"> &nbsp;
<img src="docs/images/ja-step4.png" width="408" alt="4. 議事録になる。決定事項、担当と期限の例">
</p>

<p>
<img src="docs/images/ja-card-redo.png" width="408" alt="間違いは、選んだ所だけやり直し。元の文は赤い取り消し線、新しい文は黄色で表示"> &nbsp;
<img src="docs/images/ja-card-format.png" width="408" alt="カルテなど、自分の書式も作れる。カルテの下書きの書式を作る画面">
</p>

## AIエージェントから使う（MCP）

言葉で頼んで、HereScribeを動かすための入口。文字起こし、校正、議事録は、どのエージェントから頼んでも**自分のパソコンの中のAI**が作る。

違いは、指示を受けるエージェントがどこで動くか。

| 使い方 | 頼むときに外に出るもの | 守秘義務のある録音 |
|---|---|---|
| HereScribeの画面 | なし | ○ |
| ローカルLLMで動くエージェント | なし（外部の検索などをつながない場合） | ○ |
| Claude Code、Codexなど、クラウドのAI | 打ち込んだ言葉、HereScribeの返事（件数、保存した場所など）、エージェントが開いたファイルの中身 | × |

- **本文は返さない** — HereScribeがエージェントに返すのは、進み具合や件数、保存した場所など。録音、文字起こし、議事録、題名、録音のファイル名は返さない。ただし、エージェントが自分でファイルを開くことまでは止められない
- **別に設定した送り先** — 完了のメールや、Dropboxなどのフォルダへの保存は、どの使い方でも設定したとおりに外へ出る
- **画面の操作のほとんどに対応** — ノートの編集、声を強調した音声の保存、インポートと保存、テンプレート、用語辞書、自動化、設定、バックアップ
- **消す前に確認** — ノートの削除や手直しの破棄などは一度断り、消えるものをエージェントに伝える

[登録のしかたと、頼めることの一覧](docs/guide.md#ai-エージェントから使うmcp)

## もっと詳しく

- [HereScribeをもっと詳しく](docs/details.md) — 使い方の全体、必要なパソコン、処理時間の目安
- [技術詳細](docs/technology.md) — 処理の流れ、AIの組み合わせ、ソフトの構成。日本語を強化したAI「[GPT-OSS Swallow](docs/technology.md#10-試して採用しなかった-ai)」の検証結果
- [使い方と設定](docs/guide.md) — [困ったとき](docs/guide.md#うまくいかないとき)、アンインストール（[Mac](docs/guide.md#アンインストール) ・ [Windows](docs/windows.md#使い方)）
- [AIの種類と変更方法](docs/models.md) — 使っているAIと変え方
- [精度の測り方](docs/accuracy.md) — 正確さと速さの測り方。実際の会議での結果
- [安全の仕組み](docs/SECURITY.md) — 録音と文字の守り方

話した言葉をその場で文字にしたいなら、[OpenWhispr](https://github.com/OpenWhispr/openwhispr) がおすすめ。

## 参考：レコーダーの例

**[QZT社の小型ICレコーダー（Amazon）](https://www.amazon.co.jp/dp/B0H14DMMRG)**

USBでつなぐと、パソコンにディスクとして現れる機種。同じように現れるレコーダーなら、ほかの製品でもよい。

**録音の日時を合わせるには**

1. HereScribeを起動し、レコーダーをUSBでつなぐ。初回は「設定」→「自動化」→「録音の文字起こし」でレコーダーを登録し、「レコーダーの時計合わせ」がオンか確認する。
2. パソコンで「取り出す」を選び、**USBを抜いたらすぐにレコーダーの電源を入れる。** その後は電源を切ってもよい。

**服に留めて使うとき**

<a href="extras/recorder-holder/README.md"><img src="extras/recorder-holder/QZT-IC-recorder-clip-holder.png" width="408" alt="上のレコーダーを、Yシャツや仕事着に留めるクリップ"></a>

上のレコーダーをYシャツや仕事着に留めるクリップ。3Dプリンターで作れる：[データと印刷の設定](extras/recorder-holder/README.md)

---

[Apache License 2.0（英語）](LICENSE) ・ [使用したコードとモデル](NOTICE)
