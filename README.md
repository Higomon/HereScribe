# HereScribe

**日本語** | [English](README.en.md)

**録音から文字起こし、議事録まで。すべて自分のパソコンの中だけで。**

![スマホの録音が、暗号化された通信で自宅のパソコンに届き、文字起こしと議事録になる流れ](docs/images/ja-flow-phone.png)

![ボイスレコーダーをパソコンにつなぐと、自動で文字起こしされ、完了のメールが届く流れ](docs/images/ja-flow-recorder.png)

## 特徴

| 特徴 | 内容 |
|:--|:--|
| 🔒 **外に出さない** | 録音も文字もクラウドのAIに送信なし。守秘義務のある仕事向け |
| 👆 **かんたん** | 録音を送るか、レコーダーをつなぐだけ。終わればメールでお知らせ |
| 🎯 **正確** | 朗読の実測で、誤りは100文字に約3文字。広く使われる音声認識AI「Whisper」だけの場合より約4割少ない |
| ✏️ **直しも楽** | 言葉を辞書に登録し、選んだ所だけやり直し。変わった箇所は色で表示 |
| 🎁 **無料** | 利用者登録も月額料金もなし |

| 変わった箇所が色で分かる | そのまま議事録に |
|---|---|
| ![元の文は赤い取り消し線、新しい文は黄色で表示](docs/images/ja-redo.png) | ![議事録の例](docs/images/ja-minutes.png) |

## はじめる

| Mac | Windows（試験版） |
|---|---|
| **[ダウンロード](https://github.com/Higomon/HereScribe/releases/latest/download/HereScribe.dmg)** | **[ダウンロード](https://github.com/Higomon/HereScribe/releases/latest/download/HereScribe-Setup.exe)** |
| Mシリーズのチップ、メモリ16GB以上（おすすめは64GB） | NVIDIA製のグラフィックボード（専用メモリ8GB以上） |

開いて待つだけで、必要なものがすべて入る。警告が出たときは [インストールの手順](docs/details.md#インストール) へ。

## もっと詳しく

| 知りたいこと | ページ |
|---|---|
| 使い方の全体、必要なパソコン、使う前の注意 | [HereScribeをもっと詳しく](docs/details.md) |
| 設定、困ったとき、アンインストール | [使い方と設定](docs/guide.md) |
| 使っているAIと変え方 | [AIの種類と変更方法](docs/models.md) |
| 正確さと速さの測り方。実際の会議での結果 | [精度の測り方](docs/accuracy.md) |
| 録音と文字の守り方 | [安全の仕組み](docs/SECURITY.md) |

話した言葉をその場で文字にしたいなら、[OpenWhispr](https://github.com/OpenWhispr/openwhispr) がおすすめ。

[Apache License 2.0](LICENSE) ・ [使用したコードとモデル](NOTICE)
