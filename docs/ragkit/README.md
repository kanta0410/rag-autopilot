# rag-kit

自分の PDF を入れたら、**通常の RAG で答え、足りないときだけエージェントに切り替える**。1人用・手元（Windows）で動く RAG のテンプレートです。
取り込み → チャンクの確認 → 検索 → 答え → 評価 → 改善サイクルまで、Claude Code（`claude -p`・サブスク）に回させる前提で作ってあります。

- 取り込み: pdfplumber（見出し・表・ページ）→ 構造チャンク → ruri-v3-30m（256 次元）→ SQLite（sqlite-vec・FTS5 trigram）
- 検索: コード完全一致 + BM25 + ベクトル → RRF（k=60）
- 答え: 前ゲート → 通常 RAG → 足りたか判定 → （足りないときだけ）エージェント（道具4つ・最大5手）→ 最終生成 → 後ゲート
- 資料固有のルール（型番・別名・断る条件）は `domain\*.yaml` に分けてある
- 図と責任: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) / 運用の可否: [`docs/READINESS.md`](docs/READINESS.md) / 規模と Cloudflare 移行: [`docs/SCALING.md`](docs/SCALING.md)

## 5分で動かす

必要なもの: Windows 11・Python 3.11 以上・git。答えの生成には Claude Code（`claude` コマンド・ログイン済み）。LLM なしでも検索と配線は試せます。

```powershell
# 1. 準備（初回だけ。torch が大きいので数分）
powershell -File scripts\setup.ps1 -DownloadModel

# 2. 動作確認（架空の例 PDF を作って取り込む。チャンク確認が出る）
powershell -File scripts\ingest.ps1 -Sample

# 3. 質問する（claude -p で生成。API キーは使わない）
powershell -File scripts\ask.ps1 "赤ランプが出た。最初に何を確認する？"
powershell -File scripts\ask.ps1 "F-999 が出た" -Llm none       # 資料に無いコード → ゲートが断る（LLM を呼ばない）

# 4. 自分の PDF で
Copy-Item domain\example.yaml domain\domain.yaml                 # 型番・別名を自社用に書き換える（git に入れない）
#   PDF を data\pdf\ に入れる
powershell -File scripts\ingest.ps1 -PdfDir data\pdf             # チャンク確認のサンプルは必ず目で読む
```

Claude Code に任せるなら、このフォルダで `claude` を開いて「`CLAUDE.md` の手順 A・B で、`data\pdf` の PDF を取り込んで」と頼みます。

## 評価と改善

```powershell
# 質問を eval\questions.jsonl に書く（形は eval\questions.example.jsonl）。dev 30〜50 問・held-out 10〜20 問
powershell -File scripts\eval.ps1 -Modes normal,adaptive        # eval\REPORT.md ができる
powershell -File scripts\improve_cycle.ps1 -Cycles 3 -DryRun    # まず配線の確認（claude を呼ばない）
powershell -File scripts\improve_cycle.ps1 -Cycles 3            # 1周 = 1か所直す → テスト → 評価 → 良ければ残す・悪ければ戻す
```

`REPORT.md`: 正解率・エージェント切替率・平均道具回数・正解チャンクが何手目で届いたか・段階別・dev の不正解。held-out の中身は出さない（見ながら直さないため）。
各周の結果は `eval\cycles.jsonl` に1行ずつ残ります。

## フォルダ

```
src\ragkit\     取り込み・チャンク・検索・ゲート・エージェント（汎用。資料固有の語を書かない）
domain\         資料固有の設定（example.yaml は架空の例。domain.yaml が自分用・git の外）
eval\           質問セット・採点・eval.db・REPORT.md
scripts\        setup / ingest / ask / eval / improve_cycle（PowerShell）
tests\          pytest（偽の LLM・hash の埋め込み・架空の PDF）
docs\           ARCHITECTURE / SCALING / READINESS
data\           PDF・DB（git の外）
```

## テスト

```powershell
.venv\Scripts\python.exe -m pytest      # API も claude も呼ばない
```

## 入れないもの

PDF・DB・質問・評価の結果・自社用のドメイン設定は、他社や自社の資料なので git に入れません（`.gitignore`）。ライセンス: [`LICENSE`](LICENSE)（MIT）、依存は [`THIRD_PARTY.md`](THIRD_PARTY.md)。

## 注意

- 質問と検索で取れたチャンクは Claude（Anthropic）に送られます。機密資料を入れてよいかは先に決めてください（[`docs/READINESS.md`](docs/READINESS.md)）。
- 実在の資料での精度は、自分の質問セットで測るまで分かりません。数字は `eval\REPORT.md` を見てください。
