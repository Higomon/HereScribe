# 小型ICレコーダーを服に留めるクリップ

[READMEに戻る](../../README.md) ・ [レコーダーの使い方](../../docs/recorder.md)

QZT社の[小型ICレコーダー（Amazon）](https://www.amazon.co.jp/dp/B0H14DMMRG)を、Yシャツや仕事着に留めて使うためのクリップ。レコーダーを差し込んで、服やポケットに挟む。Yシャツのような薄い生地にも挟めるように設計。本体と押さえ棒の2部品。3Dプリンター用のデータで、参考情報として公開。

<img src="QZT-IC-recorder-clip-holder.png" width="828" alt="レコーダーを服に留めるクリップを、クリップの側と、レコーダーを入れる側から見た図。黄色が押さえ棒">

黄色が押さえ棒。クリップの先がここに当たり、薄い生地も押さえる。

## データ

| ファイル | 用途 |
|---|---|
| [QZT-IC-recorder-clip-holder.stl](QZT-IC-recorder-clip-holder.stl) | 本体の形のデータ。ほかの3Dプリンターで使うとき用。GitHubの画面で、回して見られる |
| [QZT-IC-recorder-clip-holder_rib.stl](QZT-IC-recorder-clip-holder_rib.stl) | 押さえ棒の形のデータ。本体と1つずつ必要 |
| [QZT-IC-recorder-clip-holder_BambuLab-A1_PETG.3mf](QZT-IC-recorder-clip-holder_BambuLab-A1_PETG.3mf) | Bambu Lab A1で、PETGを使って印刷するための設定入りデータ。本体と押さえ棒の両方入り |

## 印刷の設定

| 項目 | 値 |
|---|---|
| 大きさ | 本体 約 45 × 19 × 35 mm、押さえ棒 約 33 × 9 × 3 mm |
| 材料 | PETG |
| ノズル | 0.4 mm |
| 積層の高さ | 0.2 mm |
| 壁 | 4 周 |
| 中の詰まり具合 | 25% |
| サポート | なし |
| ブリム | 外側だけ |

本体は上の画像と同じ向きに、立てたまま印刷。押さえ棒は、平らな面を下にして寝かせて印刷。

## 組み立て

<img src="QZT-IC-recorder-clip-holder_assembly.png" width="828" alt="押さえ棒を、本体の溝に上から差し込む途中と、差し込み終わった図">

押さえ棒の平らな面を本体側に向けて、溝の開いている端から、奥まで差し込む。

- 対象は、上のリンクのレコーダーだけ。似た形の別の製品に合うかは未確認
- 設計は、HereScribeの作者の指示のもとで、AI（OpenAI CodexのGPT-6.3 Astra）が作成
- HereScribeは、レコーダーの販売元とは無関係
- ライセンスはHereScribeと同じ [Apache License 2.0](../../LICENSE)
