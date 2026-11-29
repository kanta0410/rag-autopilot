# 構成（ARCHITECTURE）

「自分の PDF を入れたら、通常の RAG で答え、**足りないときだけ**エージェントに切り替える」1人用 RAG。
図の記号は流れ図の決まり: 角丸 = 開始・終了 / 四角 = 処理 / ひし形 = 分岐 / 平行四辺形 = 入出力。

## 1. 取り込み（PDF → DB）

```mermaid
flowchart TD
  S([開始: scripts/ingest.ps1]) --> I[/PDF のフォルダ/]
  I --> E["抽出 extract.py<br/>pdfplumber: 行・見出し・表(Markdown)・ページ番号"]
  E --> C["構造チャンク chunk.py<br/>見出しで分割・表は切らない<br/>800字超は段落で分割(前の1文を重ねる)"]
  C --> M["メタデータ<br/>文書名・文書番号・ページ・章>節・種類・コード(正規表現)"]
  M --> A["別名表: domain の aliases / 本文から拾う<br/>別名を含むチャンクに正式コードを足す"]
  A --> EM["埋め込み embed.py<br/>ruri-v3-30m 256次元"]
  EM --> DB[("SQLite data/rag.db<br/>chunks / chunk_codes / aliases<br/>FTS5 trigram / sqlite-vec")]
  DB --> K{"チャンク確認 inspect<br/>警告あり?"}
  K -- あり --> F["domain 設定か chunk.py を直す<br/>サンプルを目で読む"]
  F --> I
  K -- なし --> Z([終了: 検索できる])
```

## 2. 質問 → 答え（通常 RAG → 足りないときだけエージェント）

```mermaid
flowchart TD
  S([開始: 質問]) --> Q[/質問/]
  Q --> H["ハイブリッド検索 search.py<br/>コード完全一致 + BM25 + ベクトル → RRF k=60 → 上位5件"]
  H --> G1{"前ゲート gate.py<br/>G1 資料に無いコード<br/>G2 名前だけの通知<br/>G3 完全一致0かつ cos低"}
  G1 -- 止める --> R1[/断り: 資料からは判断できません/]
  G1 -- 通す --> D["通常 RAG: 下書き生成 prompts.py<br/>適用判定(rules.py)を必要なときだけ添える"]
  D --> SF{"足りたか判定 sufficiency.py<br/>ルール → 迷うときだけ LLM"}
  SF -- 足りた --> PG
  SF -- 足りない --> AG["エージェント agent.py<br/>道具4つ・最大5手"]
  AG --> FG["最終生成<br/>証拠チャンクの全文を渡す"]
  FG --> PG{"後ゲート<br/>G4 JSON/出典なし<br/>G5 渡していない出典"}
  PG -- 通過 --> OUT[/答え + 出典 chunk_id・文書名・ページ/]
  PG -- 不合格 --> R2[/断りに差し替え/]
  R1 --> E([終了])
  OUT --> E
  R2 --> E
```

mode: `adaptive`（上の図・既定）/ `normal`（下書きをそのまま後ゲートへ。比較用）/ `agent`（必ずエージェント。比較用）。

## 3. エージェントのループ（手0 = 最初の検索、手1〜5 = エージェント）

```mermaid
flowchart TD
  S([開始: 証拠メモ = 最初の検索の5件]) --> J{"証拠は足りた?<br/>ルール → LLM"}
  J -- 足りた --> E([終了: 証拠メモを渡す])
  J -- 足りない --> N{"手の数 &lt; 5 ?"}
  N -- いいえ --> E
  N -- はい --> P["LLM が次の道具を1つ選ぶ(JSON)"]
  P --> D{"done または<br/>JSON が読めない?"}
  D -- はい --> E
  D -- いいえ --> T["道具を実行<br/>search / lookup_code / get_chunk / check_applicability"]
  T --> M["証拠メモに足す(重複なし)<br/>初めて入った手を first_hit_at に記録"]
  M --> J
```

| 道具 | やること | LLM |
|---|---|---|
| `search` | 言い換えた質問でハイブリッド検索 | 使わない |
| `lookup_code` | コードの完全一致 | 使わない |
| `get_chunk` | chunk_id で本文を取る | 使わない |
| `check_applicability` | 通知の適用判定（対象 / 対象外 / 不明）。domain の `applicability` があるときだけ | 使わない |

## 4. 評価と改善サイクル

```mermaid
flowchart TD
  S([開始: scripts/improve_cycle.ps1]) --> B["周0: 取り込み → 評価 → dev の正解率"]
  B --> L{"周 &lt;= N かつ dev &lt; 100% ?"}
  L -- いいえ --> Z([終了: cycles.jsonl])
  L -- はい --> CL["claude -p: REPORT.md の dev 不正解を読み 1か所だけ直す<br/>(held-out と質問ファイルは読ませない)"]
  CL --> CH{"変更あり?"}
  CH -- なし --> L
  CH -- あり --> PT{"pytest 通る?"}
  PT -- いいえ --> RV["git reset --hard / domain・DB・REPORT を戻す"]
  PT -- はい --> EV["取り込みをやり直し → 評価"]
  EV --> CMP{"dev が前の最良より上がった?"}
  CMP -- はい --> KP["git commit(残す)"]
  CMP -- いいえ --> RV
  KP --> LG[/cycles.jsonl に1行追記/]
  RV --> LG
  LG --> L
```

## 5. ファイルと責任

| 場所 | 責任 |
|---|---|
| `src/ragkit/extract.py` | PDF → ブロック（見出し・段落・表） |
| `src/ragkit/chunk.py` | ブロック → チャンク（分割ルールとメタデータ） |
| `src/ragkit/store.py` | SQLite（chunks・FTS5・sqlite-vec・コード表・別名表）と ingest |
| `src/ragkit/search.py` | ハイブリッド検索（RRF）。コードと別名の解決 |
| `src/ragkit/gate.py` | 前ゲート G1〜G3・後ゲート G4〜G5（コードで止める） |
| `src/ragkit/rules.py` | 通知の適用判定（設定で動く） |
| `src/ragkit/sufficiency.py` | 足りたか判定（ルール → LLM） |
| `src/ragkit/agent.py` `tools.py` | エージェントのループ（最大5手）と道具4つ・最終生成 |
| `src/ragkit/rag.py` | 入口 `Engine.answer(question, mode)` |
| `src/ragkit/llm.py` | `claude -p`（ステートレス・`*_API_KEY` を外す）と偽の LLM |
| `src/ragkit/domain.py` + `domain/*.yaml` | **会社・資料に固有のもの全部**（コード・別名・断る条件・適用判定・追加ルール） |
| `eval/` | 質問セット・採点・eval.db・REPORT.md |
| `scripts/` | PowerShell: setup / ingest / ask / eval / improve_cycle |

## 6. 設計の約束

1. **汎用部分に固有の語を書かない。** 型番・別名・断る条件は `domain/*.yaml` だけ（テストで grep している）。
2. **コードで止められることはコードで止める**（ゲート・コード抽出・適用判定）。LLM に任せるのは、足りたか判定の迷う場合・次の道具の選択・文章の生成だけ。
3. **出典は渡したチャンクのものだけ。** 後ゲートで chunk_id・文書名・ページを照合し、合わなければ断りに差し替える。
4. **エージェントは最大5手で必ず止まる。** 手の途中で LLM が壊れても止まる。
5. **評価は dev と held-out を分ける。** 直す側（Claude Code）に held-out を見せない。
