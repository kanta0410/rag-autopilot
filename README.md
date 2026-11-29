# rag-autopilot（下書き）

> **この README は下書きです。** コマンドは設計（`docs/DESIGN.md`）のとおりに書いてあります。実装（`docs/BUILD_TASKS.md`）が終わるまで動きません。数字は〔推定〕で、まだ測っていません。

自分の資料（PDF・Markdown・テキスト）を入れると、RAG が自動でできます。
要るのは Claude のサブスク 1つ（Claude Code の `claude` コマンド）だけ。API キーは使いません。

1. 資料を複数のエージェントが解析する（種類・構造・表・型番の書き方・別名・文書どうしの関係・矛盾）
2. チャンクの切り方の候補を作り、検索の点で選ぶ
3. 通常 RAG / エージェント RAG / 切り替え型 を数字で選ぶ
4. 評価用の質問を自動で作る（直す側に見せない質問を別に取っておく）
5. 改善サイクルを 1〜3日 回す（1か所直す → テスト → 評価 → 上がれば残す・下がれば戻す）
6. 終わったら、ターミナルで質問するだけ

## 先に読むこと（3つ）

- **資料の文は Claude（Anthropic）に送られます。** 質問・検索で取れた文・解析に使う抜き取りが送られます。入れてよい資料かを先に決めてください。設定に `send_to_claude: true` と自分で書くまで始まりません。
- **サブスクの利用枠を使います。** 標準の規模で、最初の質問に答えられるまで 約 1,500 回の呼び出し・約 1〜1.5時間〔推定〕。契約の枠によっては途中で枠が尽きます。**最初の 1回は速い設定（`--profile quick`・約 500 回〔推定〕）で通してください。** 枠が尽きたら自動で待ち、6時間を超えたら状態を保存して止まります（`resume` で続きから）。枠の実数と、自動で回してよいか（規約）は自分で確かめてください。
- **精度は、あなたの資料で測るまで分かりません。** 最後に出る `FINAL_REPORT.md` の数字を見てください。質問は自動で作られたものです。自分の質問を 10問足すと、数字の意味が上がります。

## 要るもの

- Python 3.11 以上・git
- Claude Code（`claude` コマンド・ログイン済み）
- ディスクの空き 10GB 以上を目安に（準備の前。torch・埋め込みモデル・候補の DB。〔推定・まだ測っていません〕）
- 対応する資料: 文字のある PDF・Markdown（`.md`）・テキスト（`.txt`）。スキャンした PDF・Word・Excel は未対応

## fork してから最初の質問まで

### 1. 自分の private リポジトリにする

GitHub の画面でこのリポジトリを fork（private のまま）し、手元に clone します。

Windows PowerShell:
```powershell
git clone https://github.com/<あなたのアカウント>/rag-autopilot.git C:\work\rag-autopilot
cd C:\work\rag-autopilot
```

macOS / Linux:
```bash
git clone https://github.com/<あなたのアカウント>/rag-autopilot.git ~/work/rag-autopilot
cd ~/work/rag-autopilot
```

Windows は、パスの浅い場所に置いてください（長いパスだと依存のインストールが失敗します）。

### 2. 準備（初回だけ・数分）

Windows PowerShell:
```powershell
powershell -File scripts\setup.ps1 -DownloadModel
```

macOS / Linux:
```bash
bash scripts/setup.sh --dry-run          # 先に、選ばれる Python（3.11 以上）と入れる順を見る
bash scripts/setup.sh --download-model
```

macOS / Linux での通しの確認は、まだしていません〔未確認〕。

### 3. まず架空の資料で動くか確かめる（Claude を呼ばない・約 5分〔推定〕）

Windows PowerShell:
```powershell
powershell -File scripts\ap.ps1 run --profile smoke
```

macOS / Linux:
```bash
bash scripts/ap.sh run --profile smoke
```

最後に「S8 done」と出れば、配線は動いています。

### 4. 自分の資料を入れる

資料を `data/docs/` に置きます（このフォルダは git に入りません）。

Windows PowerShell:
```powershell
New-Item -ItemType Directory -Force data\docs | Out-Null
Copy-Item C:\path\to\your\docs\* data\docs\ -Recurse
powershell -File scripts\ap.ps1 init
notepad autopilot.yaml        # consent の send_to_claude を true に。project_name を付ける
```

macOS / Linux:
```bash
mkdir -p data/docs
cp -R /path/to/your/docs/* data/docs/
bash scripts/ap.sh init
${EDITOR:-nano} autopilot.yaml  # consent の send_to_claude を true に。project_name を付ける
```

`.env`・鍵・`.secrets/` など、秘密らしい名前のファイルは読みません（外した一覧が出ます）。

### 5-A. すぐ質問したい（解析なし・数分〔推定〕）

Windows PowerShell:
```powershell
powershell -File scripts\ap.ps1 quickstart
powershell -File scripts\ap.ps1 ask "赤ランプが出た。最初に何を確認する？"
```

macOS / Linux:
```bash
bash scripts/ap.sh quickstart
bash scripts/ap.sh ask "赤ランプが出た。最初に何を確認する？"
```

既定の切り方で取り込むだけです。精度は測っていない状態です。

### 5-B. 自動で作り込む（本番）

最初の 1回は速い設定で（dev 30問・1回ずつ・改善 5周まで）。通ったら標準で回し直します。

Windows PowerShell:
```powershell
powershell -File scripts\ap.ps1 plan --profile quick     # 呼び出しの回数と時間の見積もりを見る
powershell -File scripts\ap.ps1 run --profile quick      # 見積もりを見て はい と答えると始まる
powershell -File scripts\ap.ps1 run                      # 標準（dev 60問・3回ずつ）。quick が通ってから
```

macOS / Linux:
```bash
bash scripts/ap.sh plan --profile quick
bash scripts/ap.sh run --profile quick
bash scripts/ap.sh run
```

流れ: 準備 → 取り込み → 解析 → 質問づくり → チャンク選び → 型選び → 基準の評価 → 改善サイクル → 仕上げ。
基準の評価（S6）が終わった時点で、もう `ask` が使えます。改善サイクルはそのまま裏で続きます。

### 6. 質問する

Windows PowerShell:
```powershell
powershell -File scripts\ap.ps1 ask "F-205 が 3回続けて出たらどうする？"
powershell -File scripts\ap.ps1 ask          # 続けて聞く（空行で終わり）
```

macOS / Linux:
```bash
bash scripts/ap.sh ask "F-205 が 3回続けて出たらどうする？"
bash scripts/ap.sh ask
```

答えには出典（文書名・ページ）が付きます。資料に無いことは「資料からは判断できません。」と断ります。

## 途中で止める・続きから・様子を見る

| やりたいこと | Windows PowerShell | macOS / Linux |
|---|---|---|
| 今の様子（段・周・点・呼び出しの数） | `powershell -File scripts\ap.ps1 status` | `bash scripts/ap.sh status` |
| きりの良い所で止める | `powershell -File scripts\ap.ps1 stop` | `bash scripts/ap.sh stop` |
| 続きから | `powershell -File scripts\ap.ps1 resume` | `bash scripts/ap.sh resume` |
| 最終レポートを開く | `powershell -File scripts\ap.ps1 report` | `bash scripts/ap.sh report` |

PC を閉じても、電源が落ちても、`resume` で続きから行けます。利用枠が切れたときは、自動で待ってから続けます。

## 規模を選ぶ

`autopilot.yaml` の `profile`。数字は〔初期値〕で、設定で変えられます。

| profile | dev の質問 | 直す側に見せない質問 | 同じ質問を答える回数 | 改善の周の上限 | 向き |
|---|---|---|---|---|---|
| `quick` | 30 | 15 | 1（上がったときだけ確かめ直す） | 5 | まず試す |
| `standard` | 60 | 30 | 3 | 60 | ふつう |
| `deep` | 100 | 40 | 3 | 150（72時間まで） | 1〜3日かけて作り込む |

## 自分の質問を足す（おすすめ）

`eval/questions.user.jsonl` に 1行 1問で書くと、自動の質問に混ざります（形は `eval/questions.example.jsonl`）。

```json
{"q": "赤ランプが出た。原因は？", "answer": "吸込み圧の低下。", "keywords": ["吸込み"], "gold": [{"file": "pump_guide.pdf", "page": 2, "quote": "F-101（赤ランプ）は吸込み圧の低下を示す"}], "expect_refuse": false}
```

## できたものの場所

| もの | 場所 | git |
|---|---|---|
| 最終レポート（点・フェーズ別・区間・届かなかった目標・やっていないこと） | `.autopilot/reports/FINAL_REPORT.md` | 入らない |
| 資料の理解（種類・コードの書き方・別名・関係・矛盾） | `.autopilot/corpus_profile.json` | 入らない |
| 自分用の設定（コード・別名・切り方・型） | `domain/domain.yaml`・`domain/chunking.yaml`・`domain/runtime.yaml` | 入らない |
| 改善サイクルの記録（1周 1行） | `.autopilot/cycles.jsonl` | 入らない |
| 直ったコード | `src/ragkit/`（自分で見てから commit） | 自分で決める |
| 直す側に見せない質問 | リポジトリの外（ホームの下の保管庫） | 入らない |

このキットは `git push` をしません。資料・DB・質問・設定は `.gitignore` で git の外です。

## 作り直せないもの（控えを取る）

`domain/*.yaml`・`eval/questions.user.jsonl`・`.autopilot/reports/`・ホームの下の保管庫。
DB は資料から作り直せます。

## テスト

Windows PowerShell:
```powershell
.venv\Scripts\python.exe -m pytest
```

macOS / Linux:
```bash
.venv/bin/python -m pytest
```

テストは Claude も API も呼びません。

## しくみを読む

- 全体の設計: [`docs/DESIGN.md`](docs/DESIGN.md)
- エージェントの役割: [`docs/AGENTS_PLAN.md`](docs/AGENTS_PLAN.md)
- Cloudflare に載せるなら・規模を伸ばすなら: [`docs/CLOUDFLARE_AND_SCALE.md`](docs/CLOUDFLARE_AND_SCALE.md)
- 答える側（検索・ゲート・エージェント）の図: `docs/ragkit/ARCHITECTURE.md`（取り込み後にできます）

## ライセンス

買った本人の個人利用と、買った人の社内での利用だけができます。**再配布・再販売・公開はできません。** 全文は [`LICENSE`](LICENSE)。
この文は短い独自のもので、法的な確認は配る人（持ち主）が別に行います。依存しているソフトのライセンスは [`THIRD_PARTY.md`](THIRD_PARTY.md)。
fork は private のままにしてください。

## 決まり

- API キーを使いません。子プロセスの `claude -p` では、名前が `_API_KEY` で終わる環境変数を外します（サブスクで動かすため）。
- 購入・登録・公開・push をするコードはありません。
- 改善役のエージェントは、ファイルを読む・直すだけです。コマンドは実行しません。書いたコードは、検査を通ってからキットが動かします。
- 1人が 1台の PC で使う前提です。複数人で使う・機密の資料を常用するときは `docs/CLOUDFLARE_AND_SCALE.md` の 4章を先に読んでください。
