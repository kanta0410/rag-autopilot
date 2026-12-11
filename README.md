# rag-autopilot

> **PC と AI 環境のセットアップ(Auto PC Setup)は [START.md](START.md) から。** 上から順にコピペするだけ。全体は [docs/AUTO_PC_SETUP.md](docs/AUTO_PC_SETUP.md)。

自分の資料（PDF・Markdown・テキスト）を入れると、RAG が自動でできます。
要るのは Claude のサブスク 1つ（Claude Code の `claude` コマンド）だけ。**API キーは使いません。**

1. 資料を複数のエージェントが解析する（種類・構造・表・型番の書き方・別名・文書どうしの関係・矛盾）
2. チャンクの切り方の候補を作り、検索の点で選ぶ
3. 通常 RAG / エージェント RAG / 切り替え型 を数字で選ぶ
4. 評価用の質問を自動で作る（直す側に見せない質問を別に取っておく）
5. 改善サイクルを回す（1か所直す → テスト → 評価 → 上がれば残す・下がれば戻す）
6. 終わったら、ターミナルで質問するだけ（答えには出典が付く。資料に無いことは断る）

## 先に読むこと（3つ）

- **資料の文は Claude（Anthropic）に送られます。** 質問・検索で取れた文・解析に使う抜き取りが送られます。入れてよい資料かを先に決めてください。設定に `send_to_claude: true` と自分で書くまで、LLM を 1回も呼びません。
- **サブスクの利用枠を使います。費用の請求はこの道具からは出ませんが、枠は減ります。** 最初の 1回は速い設定（`profile: quick`）で通してください。実測は下の表（資料 2件・22 チャンク・quick で、呼び出し 約 410 回・実働 約 31 分）。枠が尽きたら自動で待ち、6時間を超えたら状態を保存して止まります（`resume` で続きから）。枠の実数と、自動で回してよいか（規約）は自分で確かめてください。
- **精度は、あなたの資料で測るまで分かりません。** 最後に出る `FINAL_REPORT.md` の数字を見てください。質問は自動で作られたものです。自分の質問を 10問足すと、数字の意味が上がります。

## 要るもの

- Python 3.11 以上・git・Claude Code（`claude` コマンド・ログイン済み）
- ディスクの空き 10GB 以上を目安に（準備の前。torch・埋め込みモデル・候補の DB）
- 対応する資料: 文字のある PDF・Markdown（`.md`）・テキスト（`.txt`）。スキャンした PDF・Word・Excel は未対応
- Windows は、パスの浅い場所に置く（長いパスだと依存のインストールが失敗します）

## fork → 準備 → quickstart → ask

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

### 2. 準備（初回だけ）

Windows PowerShell:
```powershell
powershell -File scripts\setup.ps1 -DownloadModel
```

macOS / Linux:
```bash
bash scripts/setup.sh --dry-run          # 先に、選ばれる Python（3.11 以上）と入れる順を見る
bash scripts/setup.sh --download-model
```

動くかだけ確かめる（Claude も API も呼びません）:

```powershell
.venv\Scripts\python.exe -m pytest -q     # macOS / Linux: .venv/bin/python -m pytest -q
```

### 3. 資料と設定

資料を `data/docs/` に置きます（このフォルダは git に入りません）。`.env`・鍵・`.secrets/` など、秘密らしい名前のファイルは読みません（外した一覧が出ます）。

Windows PowerShell:
```powershell
Copy-Item C:\path\to\your\docs\* data\docs\ -Recurse
powershell -File scripts\ap.ps1 init
notepad autopilot.yaml        # consent の send_to_claude を true に。profile を quick に
```

macOS / Linux:
```bash
cp -R /path/to/your/docs/* data/docs/
bash scripts/ap.sh init
${EDITOR:-nano} autopilot.yaml  # consent の send_to_claude を true に。profile を quick に
```

### 4. quickstart → ask（解析なし。LLM を呼ぶのは答えるときだけ）

既定の切り方で取り込むだけです。精度は測っていない状態です。

Windows PowerShell:
```powershell
powershell -File scripts\ap.ps1 quickstart
powershell -File scripts\ap.ps1 ask "資料にある質問をここに書く"
powershell -File scripts\ap.ps1 ask          # 続けて聞く（空行で終わり）
```

macOS / Linux:
```bash
bash scripts/ap.sh quickstart
bash scripts/ap.sh ask "資料にある質問をここに書く"
bash scripts/ap.sh ask
```

答えには出典（文書名・ページ）が付きます。資料に無いことは「資料からは判断できません。」と断ります。

### 5. 自動で作り込む（本番）

最初の 1回は速い設定で。`autopilot.yaml` の `profile: quick`（dev 30問・直す側に見せない質問 15問・1回ずつ・改善 5周まで）。通ったら `profile: standard` に直して回し直します。

Windows PowerShell:
```powershell
powershell -File scripts\ap.ps1 plan            # 呼び出しの回数と時間の見積もりを見る（LLM は呼ばない）
powershell -File scripts\ap.ps1 run             # 見積もりを見て y と答えると始まる（--yes で省く）
```

macOS / Linux:
```bash
bash scripts/ap.sh plan
bash scripts/ap.sh run
```

流れ: 準備 → 取り込み → 解析 → 質問づくり → チャンク選び → 型選び → 基準の評価 → 改善サイクル → 仕上げ。
改善サイクルの途中でも、`ask` は使えます。

## かかる時間・呼び出しの回数（実測）

資料 2件の PDF（約 300KB・22 チャンク）、`profile: quick`、改善は 2周まで、`concurrency: 3`、Windows 11 の 1台。数字は 1回の実行の実測で、資料の量・枠の混み具合で変わります。

| 段 | 時間 | LLM の呼び出し |
|---|---|---|
| 準備（`setup.ps1 -DownloadModel`・初回だけ） | 66 秒 | 0 |
| S0 準備 | 3 秒 | 1 |
| S1 取り込み | 1 秒未満 | 0 |
| S2 解析 | 3 分 8 秒 | 6 |
| S3 質問づくり（dev 30・held-out 15） | 5 分 0 秒 | 136 |
| S4 チャンク選び | 37 秒 | 3 |
| S5 型選び | 約 14 分（待ちを除く） | 184 |
| S6 基準の評価 | 3 分 56 秒 | 56 |
| S7 改善サイクル | 1 分 27 秒（0 周。基準がすでに目標に届いた） | 0 |
| S8 仕上げ | 3 分 5 秒 | 30 |
| 合計（実働） | 約 31 分 | 約 410 |
| 別の資料で quickstart → ask 1問 | 21 秒 | 1〜数回 |

見積もり（`plan`）は S0〜S6 で 約 525 回〔推定〕でした。実測は S0〜S6 で 約 390 回です。

## 途中で止める・続きから・様子を見る

| やりたいこと | Windows PowerShell | macOS / Linux |
|---|---|---|
| 今の様子（段・周・点・呼び出しの数） | `powershell -File scripts\ap.ps1 status` | `bash scripts/ap.sh status` |
| きりの良い所で止める | `powershell -File scripts\ap.ps1 stop` | `bash scripts/ap.sh stop` |
| 続きから | `powershell -File scripts\ap.ps1 resume` | `bash scripts/ap.sh resume` |
| 最終レポートを開く | `powershell -File scripts\ap.ps1 report` | `bash scripts/ap.sh report` |

PC を閉じても、電源が落ちても、`resume` で続きから行けます。利用枠が切れたときは、自動で待ってから続けます。1時間あたりの呼び出しの上限（`llm.max_calls_per_hour`・初期値 1200）に当たると、静かに待ちます。長く止まって見えるときは、この値を見てください。

## 規模を選ぶ

`autopilot.yaml` の `profile`。数字は〔初期値〕で、設定で変えられます。

| profile | dev の質問 | 直す側に見せない質問 | 同じ質問を答える回数 | 改善の周の上限 | 向き |
|---|---|---|---|---|---|
| `smoke` | 6 | 4 | 1 | 1 | 配線の確認 |
| `quick` | 30 | 15 | 1 | 5 | まず試す |
| `standard` | 60 | 30 | 3 | 60 | ふつう |
| `deep` | 100 | 40 | 3 | 150（72時間まで） | 1〜3日かけて作り込む |

資料が小さすぎると（質問を作る材料が足りないと）、S3 で「質問が足りません」と止まります。`questions.dev` を減らしてください。

## 自分の質問を足す（おすすめ）

`eval/questions.user.jsonl` に 1行 1問で書くと、自動の質問に混ざります（形は `eval/questions.example.jsonl`）。

```json
{"q": "赤ランプが出た。原因は？", "answer": "吸込み圧の低下。", "keywords": ["吸込み"], "gold": [{"file": "pump_guide.pdf", "page": 2, "quote": "F-101（赤ランプ）は吸込み圧の低下を示す"}], "expect_refuse": false}
```

## できたものの場所

| もの | 場所 | git |
|---|---|---|
| 最終レポート（点・フェーズ別・区間・届かなかった目標・やっていないこと・監査） | `.autopilot/reports/FINAL_REPORT.md` | 入らない |
| 資料の理解（種類・コードの書き方・別名・関係・矛盾） | `.autopilot/corpus_profile.json` | 入らない |
| 自分用の設定（コード・別名・切り方・型） | `domain/domain.yaml`・`domain/chunking.yaml`・`domain/runtime.yaml` | 入らない |
| 改善サイクルの記録（1周 1行） | `.autopilot/cycles.jsonl` | 入らない |
| 直ったコード | `src/ragkit/`（自分で見てから commit） | 自分で決める |
| 直す側に見せない質問 | リポジトリの外（ホームの下の保管庫） | 入らない |

このキットは `git push` をしません。資料・DB・質問・設定は `.gitignore` で git の外です。

## 作り直せないもの（控えを取る）

`domain/*.yaml`・`eval/questions.user.jsonl`・`.autopilot/reports/`・ホームの下の保管庫。DB は資料から作り直せます。

## 別の使い方: Auto PC Setup(PC の AI 環境を1日で作る)

Windows PC に、AI でアプリを作る道具(git・gh・uv・Node.js・VS Code・Claude Code など)とアカウントをそろえる道具も入っています。
点検は `powershell -ExecutionPolicy Bypass -File scripts\pc_ai_doctor.ps1`(既定は何も変えない)。使い方・当日の流れ・止まる場所は `docs/AUTO_PC_SETUP.md`。

## しくみを読む

- 全体の設計: [`docs/DESIGN.md`](docs/DESIGN.md)
- エージェントの役割: [`docs/AGENTS_PLAN.md`](docs/AGENTS_PLAN.md)
- 通しの実測と残った弱み: [`docs/RUN_REPORT_2026-11-29.md`](docs/RUN_REPORT_2026-11-29.md)
- Cloudflare に載せるなら・規模を伸ばすなら: [`docs/CLOUDFLARE_AND_SCALE.md`](docs/CLOUDFLARE_AND_SCALE.md)
- このリポジトリで Claude Code が作業するときの手順: [`CLAUDE.md`](CLAUDE.md)

## ライセンス

買った本人の個人利用と、買った人の社内での利用だけができます。**再配布・再販売・公開はできません。** 全文は [`LICENSE`](LICENSE)。
この文は短い独自のもので、**法的な確認は配る人（持ち主）が別に行います。** 依存しているソフトのライセンスは [`THIRD_PARTY.md`](THIRD_PARTY.md)。
fork は private のままにしてください。

## 決まり

- API キーを使いません。子プロセスの `claude -p` では、名前が `_API_KEY` で終わる環境変数を外します（サブスクで動かすため）。
- 購入・登録・公開・push をするコードはありません。
- 改善役のエージェントは、ファイルを読む・直すだけです。コマンドは実行しません。書いたコードは、検査を通ってからキットが動かします。
- 1人が 1台の PC で使う前提です。複数人で使う・機密の資料を常用するときは `docs/CLOUDFLARE_AND_SCALE.md` の 4章を先に読んでください。
- macOS / Linux での通しの実行は、まだしていません〔未確認〕。スクリプトの構文と dry-run は確かめています。
