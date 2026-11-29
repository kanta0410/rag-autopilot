# CLAUDE.md — このリポジトリで Claude Code が作業するときの手順

目的: **自分の資料（PDF・Markdown・テキスト）を入れると、RAG が自動でできる**道具（rag-autopilot）を、直す・足す・動かす。
全体の設計は `docs/DESIGN.md`、役の指示書の骨子は `docs/AGENTS_PLAN.md`、実装の分け方は `docs/BUILD_TASKS.md`、通しの実測は `docs/RUN_REPORT_2026-11-29.md`。
答える側（検索・ゲート・エージェント）の旧い手順書は `docs/ragkit/CLAUDE.md`（背景として読む。こちらが優先）。

## 0. 絶対に守る

1. **秘密を読まない・書かない。** `.env`・`.env.*`・`.secrets/`・`01-private/`・鍵（`*.pem` `*.key` `id_*`）・トークンは開かない。見つけても中身を出力しない。
2. **API キーを使わない。** `claude -p` はサブスクで動かす。子プロセスでは、名前が `_API_KEY` で終わる環境変数（と `ANTHROPIC_AUTH_TOKEN` など設定の `drop_env_names`）を外す。`claude` を起こすのは `src/autopilot/llm_pool.py`（`LLMPool`）だけ。自分で `subprocess` から起こさない。
3. **held-out を見ながら直さない。** 直す側に見せない質問（ホームの下の保管庫・`heldout.jsonl`・`heldout_scores.jsonl`・`eval_heldout.db`）は開かない。レポートに質問文・答えを書かない。出すのは率・件数・区間だけ。`vault.load_heldout` を呼べるのは `evalrun` と `final_report` だけ。
4. **push しない。** `git push`・リポジトリ作成・公開・購入・登録をしない。 聞かれていなければ commit もしない。利用者の git に、資料・DB・質問・`.autopilot/` の状態を入れない（`.gitignore` と `tests/test_ap_repo_hygiene.py` が見張る）。
5. **数字を捏造しない。** 点・時間・呼び出しの回数は、自分で回した結果か出典のあるものだけ。回していないなら「未測定」。〔実測〕〔推定〕〔出典〕を付ける。
6. **評価の質問・正解・採点を、点を上げるために変えない。** 質問の誤りは「隔離」（`eval/quarantine.jsonl`）で扱い、「上がった」に数えない。
7. **個人名・会社名・メールアドレス・利用者のパスをコードと文書に書かない。** 例は架空（ひまわりポンプ HP-200）だけ。
8. **新しい依存を足さない。** 要るときは人に聞く。

## 1. 流れ（段 S0〜S8）

`ap quickstart`（S0・S1 + 既定の切り方で取り込み → `ask`。LLM の解析なし）と、`ap run`（下の全段）。段の表は `src/autopilot/stages.py`、入口は `src/autopilot/cli.py`、通しの道具は `src/autopilot/pipeline.py`。

| 段 | 中身 | 場所 |
|---|---|---|
| S0 準備 | Python・`claude`・同意・資料・空き・つながるか（Haiku 1回）・見積もり | `preflight.py` |
| S1 取り込み | 資料 → ブロック・`manifest.json`（LLM なし） | `extract_stage.py` |
| S2 解析 | 文書ごとの理解・別名・関係・矛盾 → `domain/domain.yaml` | `analyze.py`・`domain_draft.py` |
| S3 質問づくり | dev と held-out（保管庫）を自動で作る | `qgen.py`・`vault.py` |
| S4 チャンク選び | 候補を検索の点で選ぶ → `domain/chunking.yaml` | `chunk_select.py` |
| S5 型選び | normal / agent / adaptive → `domain/runtime.yaml` | `mode_select.py` |
| S6 基準の評価 | dev を答えて採点・揺れの幅 | `baseline.py`・`evalrun.py` |
| S7 改善サイクル | 1か所直す → 検査 → pytest → 評価 → 残す/戻す（影の git） | `cycle.py`・`shadow_git.py`・`doctor.py` |
| S8 仕上げ | held-out・dev を並べた最終レポート・監査（弁護役・論破役） | `final_report.py` |

状態は `.autopilot/`（`state.json`・`done/`・`events.jsonl`・`calls.jsonl`）。止めても `ap resume` で、done が無い最初の段から続く。

## 2. 作業の手順

1. 触る前に `git status` を見る。1つの直しは 1か所・関連ファイルは最大 3つ。
2. 直したら、その原因を再現する小さなテストを足し、`.venv\Scripts\python.exe -m pytest -q`（macOS/Linux は `.venv/bin/python -m pytest -q`）を全部通す。テストは Claude も API も呼ばない（`FakeLLMPool`・`FakeLLM`・`RAGKIT_EMBEDDER=hash`）。
3. 通しの動作は `tests/test_ap_e2e.py`（偽の LLM で S0〜S8・途中で落として `resume`）。本物の `claude` で通すのは、人に言われたときだけ。通すときは、コピーしたフォルダで回す（改善役が `src/ragkit/` を書き換えるため）。
4. 新しい役や段を足したら、`docs/AGENTS_PLAN.md`・`autopilot.example.yaml`・`src/autopilot/config.py` の役の表をそろえる。
5. Windows と macOS の両方で動くように書く: パスは `pathlib`・テキストは `encoding="utf-8"` と `newline="\n"`・SQLite は `contextlib.closing`・ファイルの置き換えと削除は `paths.retry_io`。
6. 報告は日本語・短い文・数字で。終わったことと、決めてほしいこと（はい/いいえ）を分ける。やっていないこと（未測定）を隠さない。

## 3. コマンド

```powershell
powershell -File scripts\setup.ps1 -DownloadModel     # .venv と依存（初回だけ）
powershell -File scripts\ap.ps1 init                  # autopilot.yaml を作る（consent を自分で true に）
powershell -File scripts\ap.ps1 plan                  # 見積もり（LLM は呼ばない）
powershell -File scripts\ap.ps1 quickstart            # 解析なしで取り込み → 質問できる
powershell -File scripts\ap.ps1 run --yes             # 全段
powershell -File scripts\ap.ps1 resume                # 続きから
powershell -File scripts\ap.ps1 ask "質問"
powershell -File scripts\ap.ps1 status | stop | report
.venv\Scripts\python.exe -m pytest -q
```

macOS / Linux は `bash scripts/setup.sh`・`bash scripts/ap.sh …`・`.venv/bin/python -m pytest -q`。

## 4. 弱い所（直すときの目印）

- 質問は自動で作られる（人が書いたものではない）。点は「この資料・この質問」での数字。
- 改善役は Bash を持たない。検索の結果・順位・警告は指揮が先に回して `work/IMPROVE_BRIEF.md` に入れる。
- 実測の数字と落ちた所は `docs/RUN_REPORT_2026-11-29.md`。
