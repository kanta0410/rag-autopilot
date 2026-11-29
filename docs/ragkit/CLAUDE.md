# CLAUDE.md — このリポジトリで Claude Code が作業するときの手順

目的: **自分の PDF を入れたら、通常の RAG で答え、足りないときだけエージェントに切り替える**1人用 RAG を、この構成のとおりに組み立て、チャンク分割から改善サイクルまで回す。
図と責任の一覧は `docs/ARCHITECTURE.md`。運用の可否は `docs/READINESS.md`。規模と移行は `docs/SCALING.md`。

## 0. 絶対に守る

1. **秘密を読まない・書かない。** `.env`・`.env.*`・`.secrets/`・`01-private/`・鍵・トークンは開かない。見つけても中身を出力しない。API キーは使わない（`claude -p` はサブスク。子プロセスでは `*_API_KEY` を外す。`src/ragkit/llm.py` と `scripts/_common.ps1`）。
2. **数字を捏造しない。** 正解率・速度・件数・料金は、自分で回した結果か、出典のあるものだけを書く。回していないなら「未測定」と書く。〔実測〕〔出典〕〔推定〕のラベルを付ける（`docs/SCALING.md` の書き方）。
3. **held-out を見ながら直さない。** `eval/questions.jsonl` の `split: heldout` の質問・`eval/last_summary.json`・`eval/cycles.jsonl`・`data/eval.db` は、直す作業では読まない。直す根拠にするのは `eval/REPORT.md` の「dev の不正解」だけ。
4. **資料をリポジトリに入れない。** PDF・`*.db`・`data/`・自分の質問・評価の結果・`domain/domain.yaml` は `.gitignore` のとおり git に入れない。テストの PDF は `tests/fixtures/make_sample_pdf.py` が作る架空のものだけ。
5. **`git push`・リポジトリ作成・公開はしない。** 聞かれていなければ commit もしない（`improve_cycle.ps1` が commit する）。
6. **評価の質問・正解・採点（`eval/scoring.py`）を、点数を上げるために変えない。** 質問の間違い（正解の書き間違い）を直すときは、理由を書いて人に確認する。
7. **質問に出る語を `src/` に直書きしない。** 特定の質問だけ通る修正は禁止。資料に固有のもの（型番・別名・断る条件・追加ルール・適用判定）は `domain/*.yaml` に書く。`tests/test_search_gate_rules.py::test_generic_code_has_no_company_specific_terms` が見張っている。

## 1. この構成を正確に守る（変えるなら人に聞く）

| 段 | 決まり | 場所 | 見張るテスト |
|---|---|---|---|
| 取り込み | pdfplumber（PyMuPDF は AGPL なので入れない）。ページ番号を最後まで持つ。表は Markdown 表にして本文と二重に入れない | `extract.py` | `test_ingest_chunk.py` |
| チャンク | 見出しで分割・**表は切らない**・`max_chunk_chars`（800）超だけ段落で分け前の1文を重ねる・メタ（文書名・文書番号・版・ページ・章>節・種類・コード） | `chunk.py` | `test_ingest_chunk.py` |
| 埋め込み | `cl-nagoya/ruri-v3-30m`・256 次元・クエリ前置「検索クエリ: 」・文書前置「検索文書: 」 | `embed.py` | `test_ingest_chunk.py`（dim=256） |
| 保存 | SQLite: `chunks`・`chunk_codes`・`aliases`・FTS5（trigram）・sqlite-vec（cosine） | `store.py` | 同上 |
| 検索 | コード完全一致 + BM25 + ベクトル → **RRF k=60**。質問の別名（現場呼称）は正式コードに直して引く | `search.py` | `test_search_gate_rules.py` |
| 前ゲート | G1 資料に無いコード / G2 名前だけの通知 / G3 完全一致0かつ cos 低 → 断る（コードで） | `gate.py` | 同上 |
| 通常 RAG | 検索 → 下書き生成（出典つき JSON） | `rag.py` `prompts.py` | `test_agent_rag.py` |
| 足りたか判定 | ルールで決め、迷うときだけ LLM | `sufficiency.py` | 同上 |
| エージェント | 道具は4つ（`search` `lookup_code` `get_chunk` `check_applicability`）・**最大5手**・必ず止まる | `agent.py` `tools.py` | `test_agent_rag.py` |
| 最終生成 | 証拠チャンクの全文を渡す | `agent.py` | 同上 |
| 後ゲート | G4 JSON 破損・出典なし / G5 渡していない出典 → 断りに差し替え | `gate.py` | 同上 |
| 評価 | dev と held-out を分ける・eval.db・REPORT.md（正解率・切替率・何手目で届いたか・段階別） | `eval/` | `test_eval.py` |

**LLM の使いどころは3つだけ**: 文章の生成・足りたか判定で迷うとき・エージェントの次の一手。取り込み・コード抽出・ゲート・適用判定・検索にLLMを使わない。

## 2. 作業の手順

### A. 初回（自分の PDF を入れるとき）

1. `scripts\setup.ps1`（`.venv` と依存）。`scripts\ingest.ps1 -Sample` で配線を確かめる。
2. **ドメイン設定を作る**: 自分の PDF を `data/pdf/` に入れてもらい、`domain/example.yaml` を `domain/domain.yaml` にコピーして書き換える。
   - 資料を読み、型番・エラーコード・部品番号・通知番号・文書番号の**書き方**を見て `code_patterns`（正規表現）にする。前後の文字を縛る（`(?<![A-Za-z0-9-])`）。別の語の一部を拾わないこと。
   - 現場の呼び方（別名）は `aliases`。資料の表に「呼称 → コード」があれば `alias_patterns` で拾う。
   - 資料を種類に分け（ガイド・通知・事例・台帳など）`doc_types` に書く。`priority` は小さいほど優先。
   - 「資料に無ければ断ってよいコード」を `strict_kinds` に。**迷うなら入れない**（断りすぎる方が害が大きいときもある。人に聞く）。
   - `applicability` は、通知に「対象条件の表」があるときだけ。無ければ書かない。
3. `scripts\ingest.ps1 -PdfDir data\pdf` → **チャンクを確かめる段（次の B）**。

### B. チャンクを確かめる段（取り込みのたびに必ず。飛ばさない）

1. `data\chunk_report.md`（`python -m ragkit inspect`）の**警告**を全部読む。`too_long` `too_short` `page_gap` `table_split` `no_codes_doc` は原因を直す（設定か `extract.py`/`chunk.py`）。
2. **サンプルを目で読む**: 文書ごとに最低3チャンク（章の頭・表・長い節）。道すじ・ページ・表が切れていないか・コードが取れているか。`data\chunks.jsonl` から、コードが多い所・表のある所を選んで読む。
3. 質問を3つ決めて `python -m ragkit search "<質問>"` を実行し、**答えのあるチャンクが上位に出る**ことを確かめる（別名・コード・言い換えの3種類）。
4. 確認した内容（読んだチャンクID・直したこと）を人に1行で報告する。

### C. 評価を作る・回す

1. 質問を `eval/questions.jsonl` に書く（形は `eval/questions.example.jsonl` と `eval/scoring.py` の頭）。**dev は 30〜50 問、held-out は 10〜20 問**。段階（tier）は単純 / 複合 / 文書またぎ、断る問（`expect_refuse`）も入れる。正解の要点は `keywords`、根拠は `gold`（文書名・ページ・見出し）。held-out は作ったら中身を見返さない。
2. `scripts\eval.ps1`（LLM は `claude -p`）。通常 RAG との比較は `-Modes normal,adaptive`。
3. `eval/REPORT.md` の数字を、そのまま報告する（0 の 2）。

### D. 直す（1周につき1か所）

1. `eval/REPORT.md` の dev の不正解を1問選び、**どの段の問題か**を切り分ける: 取り込み（文字化け・見出し・表）→ チャンク → 検索（`search` でそのチャンクが出るか・順位）→ ゲート（`pre_gate`/`post_gate`）→ 足りたか判定 → エージェント → 生成（プロンプト）。根拠（見たチャンクIDや順位）を1行で書く。
2. **1か所だけ**直す（関連ファイルは最大3つ）。資料固有なら `domain/domain.yaml`、汎用なら `src/`。
3. テストを足すか更新し、`python -m pytest` を通す。
4. `scripts\eval.ps1` を回し、dev が**前より上がったか**を見る。上がらなければ戻す（`git checkout`・ドメイン設定の控えから）。
5. 自動で回すなら `scripts\improve_cycle.ps1 -Cycles N`（1周ごとに残す/戻すを判定し `eval/cycles.jsonl` に追記）。まず `-DryRun` で配線を確かめる。

## 3. コマンド

```powershell
scripts\setup.ps1 [-DownloadModel]               # .venv と依存
scripts\ingest.ps1 -PdfDir data\pdf [-Sample]    # 取り込み + チャンク確認
scripts\ask.ps1 "質問" [-Mode adaptive|normal|agent] [-Model haiku|sonnet] [-Llm none]
scripts\eval.ps1 [-Modes normal,adaptive] [-Llm extractive] [-WithHeldout]
scripts\improve_cycle.ps1 -Cycles 3 [-DryRun]
.venv\Scripts\python.exe -m pytest                # テスト（偽の LLM・hash の埋め込み。API も claude も呼ばない）
.venv\Scripts\python.exe -m ragkit search "質問"   # 検索だけ
.venv\Scripts\python.exe -m ragkit inspect        # チャンク確認
```

## 4. テストの書き方

- LLM は `tests/conftest.py` の `FakeLLM`（呼び出しを記録する偽物）。`claude`・API は呼ばない。埋め込みは `RAGKIT_EMBEDDER=hash`（意味は取れない。配線の確認用）。
- 検索の品質（ruri の意味検索）は、テストではなく評価（`eval.ps1`）で見る。
- 直した原因ごとに、**その原因を再現する小さなテスト**を足す（質問の文言をそのまま使わず、原因を表す最小の入力で）。

## 5. 報告のしかた

- 日本語・短い文・数字で。数字には〔実測〕〔出典〕〔推定〕を付ける。
- 終わったこと / 決めてほしいこと（はい・いいえで答えられる形）を分けて書く。
- やらなかったこと（未測定・未確認）を隠さない。
