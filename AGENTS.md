# AI エージェントへの手順

利用者に「この URL のソフトを入れて」と頼まれたら、次の順に最後まで進めること。途中で利用者に聞く必要があるのは、「止まってよい場合」に書いたことだけである。

利用者には、利用者の言葉で伝えること。コマンドの文は日本語なので、日本語を使わない利用者には訳す。画面は英語にも切り替わり、ボタンの英語名は `app/static/i18n.js` にある。

## 守ること

- **録音と文字起こしを読まない。** `~/Library/Application Support/HereScribe/jobs` と、音声の保存先（初めは「ダウンロード」の中の `HereScribe`。前の版では「文字起こし済み」）の中身を開いたり、表示したり、外部に送ったりしないこと。患者や顧客の情報が入っていることがあり、あなたが読むと、その内容があなたの提供元に送られる。不具合の調査でも同じである。動作の確認には `install.sh` が作る合成音声だけを使う。文字起こしを頼まれたら、MCP（`mcp.sh`）の道具で処理し、保存したファイルは開かず、場所だけを伝える。
- LAN やインターネットに公開しない。待ち受けを `127.0.0.1` から変えず、トンネルやプロキシも作らないこと。`tailscale serve` や `tailscale funnel` も自分で実行しない。外から使う経路は、「設定」の「スマホ・PC」だけである（このソフトが、動いている間だけ `tailscale serve` を使う）。
- `sudo` を使わない。Homebrew は不要である。

## 導入

Windows では、下の「Windows への導入」に進む。

1. 確かめる：Apple シリコン（`uname -m` が `arm64`）、メモリ 16 GB 以上（`sysctl -n hw.memsize`。8 GB は対象外なので、入れる前に利用者に伝えて止まる）、macOS 14 以降、空き容量。文字起こしだけで約 12 GB（作業中はさらに約 5 GB）、Ollama のモデルに 10〜20 GB が加わる。
2. 次を実行する。

   ```bash
   curl -fsSL https://github.com/Higomon/HereScribe/releases/latest/download/install-mac.sh | bash
   ```

   プログラムは `~/Library/Application Support/HereScribe/program` に入る。`git clone` したものから入れることもできるが、画面からの自動の更新は使えない。

   10 GB 以上を取り寄せるので、コマンドの時間制限を超えることがある。バックグラウンドで動かし、出力をファイルに残して、終わるまで見ること。途中で切れたら同じコマンドをもう一度実行する。済んだ分はとばす。
3. 終了コードが 0 で、最後に「導入が終わりました。」と出れば完了である。動作の確認もこの中で済み、画面が開く。

## Windows への導入（試験版）

NVIDIA の GPU（メモリ 8 GB 以上）がある PC だけが対象である。手順と違いは [docs/windows.md](docs/windows.md) にある。

1. PowerShell で次を、出力をファイルに残してバックグラウンドで動かす。始めに、使える PC かを調べる

   ```powershell
   curl.exe -fsSL -o "$env:TEMP\install-windows.ps1" https://github.com/Higomon/HereScribe/releases/latest/download/install-windows.ps1; powershell -ExecutionPolicy Bypass -File "$env:TEMP\install-windows.ps1"
   ```

2. 終了コードが 0 でなければ、出た理由をそのまま利用者に伝えて止まる
3. 終了コードが 0 で「導入が終わりました。」と出れば完了。画面が開く
4. 取り寄せが進まないときは、セキュリティソフトの確認画面が出ていないかを利用者に見てもらう。**セキュリティソフトの設定を自分で変えない**
5. デスクトップかスタートメニューの「HereScribe」で開く

この文書の `~/Library/Application Support/HereScribe` は、Windows では `%LOCALAPPDATA%\HereScribe` である。`jobs` の中を読まないことも、LAN やインターネットに公開しないことも同じである。

## スマホや PC から使いたいと言われたら

導入が終わってからの作業である。Mac とスマホに Tailscale が入っていて、同じアカウントで使えることが前提である。入っていなければ、先に利用者に入れてもらう（<https://tailscale.com/download>）。次のコマンドを実行すること。

```bash
"$HOME/Library/Application Support/HereScribe/program/scripts/connect-device.sh"
```

1 回で 1 段進み、JSON を 1 行出す。

- 終了コード 3：利用者の操作待ちである。`ask` の文をそのまま伝え、「できた」と返事をもらったら、同じコマンドをもう一度実行する
- 終了コード 0：つながった
- 終了コード 1：失敗である。`ask` の文に従う

ログイン、管理画面での設定、スマホの操作は、利用者本人にしかできない。ブラウザを代わりに操作しないこと。**QR コードの画面を撮ったり、読み取ったりしない。Mac に出た登録の番号を、利用者の代わりに読み取ったり、入力したり、「許可」を押したりしない。** Tailscale の auth key や API トークンも使わない。ここが途中でも、導入は完了している。

## AI エージェントから使えるようにする（MCP）

導入が終わったら、自分に登録するかを利用者に聞き、よければ実行する。聞くときに、クラウドの AI では、打ち込んだ言葉とエージェントが開いたファイルの中身が外部に送られるので、守秘義務のある録音には画面か、ローカル LLM のエージェントが向くことを伝える。使えるのは、次に開いた会話からである。

```bash
claude mcp add --scope user herescribe -- "$HOME/Library/Application Support/HereScribe/program/scripts/mcp.sh"   # Claude Code
codex mcp add herescribe -- "$HOME/Library/Application Support/HereScribe/program/scripts/mcp.sh"                 # Codex
```

Windows では、PowerShell で次を実行する。

```powershell
$h = "$env:LOCALAPPDATA\HereScribe"
claude mcp add --scope user herescribe -- "$h\venv\Scripts\python.exe" -X utf8 -IB "$h\program\app\mcp.py"   # Claude Code
codex mcp add herescribe -- "$h\venv\Scripts\python.exe" -X utf8 -IB "$h\program\app\mcp.py"                 # Codex
```

画面でできる操作のほとんどを、この道具で行える（一覧は `docs/guide.md`）。元に戻せない操作は、初めは断られ、何が失われるかと合い言葉が返る。それを利用者に伝え、了解を得たときだけ、合い言葉を `confirm` に入れて頼み直す。自分の判断で入れない。

## 終わったら利用者に伝えること

- 次からはデスクトップの「HereScribe」をダブルクリックして開く。消したときは Spotlight で「HereScribe」を検索して開き、「設定」の「デスクトップのアイコン」で置き直せる。窓を出さずに裏で動くので、ブラウザを閉じても処理は続く。終えるときは「設定」のいちばん下の「HereScribeを終了」
- 「設定」→「起動」の「ログイン時に起動」をオンにすると、ログインのたびに裏で始まる（初めはオフ。画面は開かない）
- AI による校正と文書作成が使えるか（`install.sh` の出力にある）
- 音声と文字起こしは、自分で削除するまで残る。画面の「設定」→「自動化」→「音声・ノートの削除」で、30 日で消す、容量の上限を超えたら古い順に消す、などに変えられる
- 音声は「ダウンロード」の中の `HereScribe/1_未処理`（英語では `1_Unprocessed`）に入り、終わると `2_処理済`（`2_Processed`）に移る。画面の「設定」→「音声の保存先」で変えられる。macOS が「ダウンロード」へのアクセスを聞いたら、許可してもらう（断ったときは、音声は `~/Library/Application Support/HereScribe/jobs` に残る）
- 保存データは暗号化されない。Mac の FileVault で守れることを 1 回だけ伝える。有効にするかは利用者が決めることなので、設定を変えたり、繰り返し勧めたりしない
- Ollama を、途中のデータをディスクに残さない設定にした。同じ Mac で Ollama を使うほかのソフトにも効く
- 新しい版が出ると、画面の上に知らせが出る。「更新」を押すと入れ替わり、ノートと設定はそのまま残る。確認は起動時と 1 日 1 回で、「設定」の「アップデート」で止められる
- 結果には誤りが残る。大事な箇所は録音で確かめる

## 止まってよい場合

- Mac の条件や空き容量が足りない
- macOS の確認画面など、利用者本人の操作が要る。「デスクトップ」へのアクセスを聞かれたら、アイコンを置くためだと伝える（断っても、導入は終わる）。Ollama を新しく入れると、初回にパスワードの確認画面が出る。利用者に許可してもらってから、同じコマンドをもう一度実行する
- 同じコマンドを 2 回実行しても同じ所で失敗する。出力をそのまま見せること

## コードを変えるとき

構成は `app/server.py`（受付）→ `app/jobs.py`（順番と受信。記録の保管は `job_store.py`）→ `app/worker.py`（処理）である。ノートの読み書きは `note_service.py`、自動の取り込みは `auto.py`（部品の一覧は、その先頭）がまとめる。聞くための「声を強調」した音は `listening.py` が順番に頼み、`clear_voice.py` が作る。音声の置き場所は、文字起こし前が `waiting_place.py`、済みが `audio_place.py` である。状態は、それを守るロックと一緒に、クラスが 1 か所で持つ。ほかのファイルから中身を直接変えない。スマホからの通信は Mac の Tailscale（`tailscale serve`）が受けて渡し、`app/remote.py` が管理する（端末の登録は `remote_devices.py`）。証明書は使わない（名前が公開の記録に残るため）。OS ごとに違う処理は `system_*.py`、`engines_*.py`、`ollama_*.py` に分け、ほかのファイルでは OS を見分けない。MCP は `mcp.py` が通信の規約だけを受け持ち、道具は `agent_*.py` に種類ごとに分ける（共通の部品は `agent_base.py`）。道具は受付に頼むだけにし、業務の決まりは受付の先に置いて画面と共用する。画面に操作を足したら、道具も足す。録音の名前、題名、本文、辞書の言葉を返事に含めない。テストは `docs/guide.md` の「開発」にある。外部と通信してよいのは導入用の `fetch_models.py` と `setup_ollama.py`（取り寄せの部品は `download.py`）と、利用者がオンにしたときだけ決めた文面を送る `mail.py`、それに新しい版を確認して取り寄せる `update.py` だけである。`update.py` は GitHub の配布ページからファイルを受け取るだけで、何も送らない。`mail.py` に、録音や本文を渡さないこと。「設定」の「校正・文書のAI」（`app/llm.py`）は、同じ Mac の Ollama にモデルの取り寄せを頼み、Ollama がなければ `setup_ollama.py` で入れる。
