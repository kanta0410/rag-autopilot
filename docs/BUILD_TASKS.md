# 実装のタスク分割（BUILD_TASKS）

14 個。設計は `docs/DESIGN.md`、役のプロンプトの骨子は `docs/AGENTS_PLAN.md`。関数の形は DESIGN の 13章（契約）に従う。

## 0. 全タスクに共通の決まり

1. 触ってよいのは、自分のタスクの「触るファイル」だけ。ほかは読むだけ。足りない物を見つけたら、作らずに指揮へ返す。
2. `tests/conftest.py`・`pyproject.toml`・`.gitignore` は持ち主のタスクだけが変える（下の表）。新しい fixture は自分のテストファイルの中に書く。
3. テストは `claude` も API も呼ばない。LLM は `FakeLLMPool`（T03）か既存の `FakeLLM`。埋め込みは `RAGKIT_EMBEDDER=hash`。ドメイン設定は `domain/example.yaml` に固定。
4. `claude -p` を子プロセスで起こすコードは、必ず T03 の `LLMPool` を通す。**子では名前が `_API_KEY` で終わる環境変数を外す（サブスクで動かすため）。** 自分で `subprocess` から `claude` を起こさない（T11 の改善役だけ、T03 の `spawn_agent` を使う）。pytest などの子プロセスも、T03 の `run_tree(cmd, timeout)`（時間切れで木ごと止める）を通す。
5. 新しい依存（pip のパッケージ）を足さない。要るなら指揮に返す。
6. `git init`・`git push`・リモートの追加・公開・購入・登録をしない。秘密（`.env`・`.secrets/`・鍵）を読まない。取り込み元（`..\rag-kit`）の `data/`・`eval/questions*.jsonl`（例を除く）・`eval/_qgen_*.py` を開かない。
7. 個人名・会社名・メールアドレス・利用者のパスをコードと文書に書かない。例は架空（ひまわりポンプ HP-200）だけ。
8. 自分のテストファイルだけを回して合格を確かめる。全体の `pytest -q` は、波の終わりに指揮が 1回回す（同時に何本も回さない）。
9. 数字は、自分で回した結果だけを報告する。回していないものは「未測定」。
10. Windows と macOS の両方で動くように書く: SQLite の接続は使う関数の中で開いて `contextlib.closing` で必ず閉じる / テキストは `encoding="utf-8"`・書くときは `newline="\n"` / パスは `pathlib` / ファイルの置き換え・削除は T02 の `retry_io()` を通す（Windows でファイルが掴まれていても 5回までやり直す）。
11. まだ無いモジュールを自分で仮に作らない。使う相手が同じ波にいるなら、それは波の分け方の誤り。指揮へ返す。

## 1. 並列の組（波）

```mermaid
flowchart LR
  T01["T01 取り込み"] --> W1A
  subgraph W1A["波1a（4本を同時に）"]
    T02["T02 土台"]
    T03["T03 LLM の層"]
    T05["T05 チャンク方針"]
    T07["T07 切り替え判定の直し"]
  end
  W1A --> W1B
  subgraph W1B["波1b（2本を同時に）"]
    T04["T04 資料の読み込み"]
    T06["T06 評価 v2"]
  end
  W1B --> W2
  subgraph W2["波2（4本を同時に）"]
    T08["T08 解析"]
    T09["T09 質問づくり"]
    T11["T11 改善サイクル"]
    T12["T12 入口と ask"]
  end
  W2 --> W3
  subgraph W3["波3（2本を同時に）"]
    T10["T10 チャンク選び・型選び"]
    T14["T14 配る前の掃除"]
  end
  W3 --> T13["T13 通し・最終レポート"]
```

| 波 | タスク | 同時に動かせる理由 |
|---|---|---|
| 0 | T01 | 1本だけ。ほかの全部の土台 |
| 1a | T02・T03・T05・T07 | 互いを import しない。T02 は LLM を引数で受ける。T03 は設定を dict で受ける |
| 1b | T04・T06 | T04 の `extract_stage.py` は T02 の `Ctx`・`StageResult`・`Paths` を使う。T06 の `evalrun.py` は T02 の保管庫と `load_runtime`、T03 の `LLMPool`、T05 のチャンク方針（切り方を変えるテスト）を使う。だから 1a のあと |
| 2 | T08・T09・T11・T12 | 波1 の物だけを使う。互いを import しない。T11 が S4・S5・S6 をやり直す所は `stages.run_stage(名前, ctx)`（名前で遅れて読む）だけを使い、テストでは偽の段に差し替える。T10 を待たない。T11 が S2 と同じ domain の検査を使う所は `validate_domain` を引数で受け、テストでは偽物を渡す（本物は T08・T13 がつなぐ） |
| 3 | T10・T14 | T10 は T05・T06・T08・T09 を使う。T14 は読むだけ + 自分のファイル |
| 4 | T13 | 全部をつなぐ。1本だけ |

持ち主が 1人のファイル: `tests/conftest.py`・`.gitignore`・`.gitattributes` = T01 / `pyproject.toml`・`src/autopilot/cli.py`・`stages.py`・`config.py` = T02 / `src/ragkit/llm.py` = T03 / `src/ragkit/store.py`・`src/ragkit/cli.py` = T04 / `src/ragkit/chunk.py` = T05 / `eval/*.py` = T06 / `src/ragkit/sufficiency.py` = T07 / `scripts/*`・`tests/test_scripts.py` = T12 / `README.md`・`CLAUDE.md` = T13 / `LICENSE`・`THIRD_PARTY.md` = T14。`src/ragkit/rag.py`（エンジン）はだれも変えない。

---

## 2. タスク

### T01 rag-kit をこのフォルダに取り込む（Haiku）

- **目的**: 動いている rag-kit のファイルを写す。git の履歴は使わない。資料・DB・質問は写さない。
- **取り込み元**: 同じ親フォルダの `..\rag-kit`（読むだけ）。
- **写すもの → 置き場**:

| 元 | 先 |
|---|---|
| `src/ragkit/*.py`（17本） | `src/ragkit/` |
| `eval/evaldb.py`・`judge.py`・`phases.py`・`phase_dashboard.py`・`report.py`・`run_eval.py`・`scoring.py`・`questions.example.jsonl` | `eval/` |
| `tests/*.py`・`tests/fixtures/make_sample_pdf.py`・`tests/fixtures/README.md` | `tests/` |
| `scripts/*.ps1`（6本。BOM を保つ） | `scripts/` |
| `domain/example.yaml` | `domain/` |
| `pyproject.toml`・`requirements.txt`・`requirements-dev.txt`・`THIRD_PARTY.md` | 根（`LICENSE` は写さない。T14 が新しく書く） |
| `README.md`・`CLAUDE.md`・`docs/ARCHITECTURE.md`・`docs/SCALING.md`・`docs/READINESS.md` | `docs/ragkit/`（根の `README.md` と `docs/*.md` は上書きしない） |

- **写さないもの**: `.git/`・`.venv/`・`data/`・`*.db`・`.pytest_cache/`・`*.egg-info/`・`__pycache__/`・`eval/questions.jsonl`・`eval/questions_v2.jsonl`・`eval/cycles.jsonl`・`eval/REPORT.md`・`eval/last_summary.json`・`eval/phase_dashboard.html`・`eval/_qgen_build.py`・`eval/_qgen_check.py`・`eval/runs/`・`eval/_tmp*`・`domain/domain.yaml`。
- **作るもの**: `.gitignore`（rag-kit のものに足す: `.autopilot/`・`work/`・`autopilot.yaml`・`domain/chunking.yaml`・`domain/runtime.yaml`・`eval/questions.dev.jsonl`・`eval/questions.user.jsonl`・`eval/quarantine.jsonl`）/ `.gitattributes`（**最初に置く**: `*.sh text eol=lf`・`*.py text eol=lf`・`*.md text eol=lf`・`*.yaml text eol=lf`・`*.jsonl text eol=lf`・`*.ps1 text eol=crlf`・`*.pdf binary`。Windows で clone しても `.sh` が CRLF にならないように）/ `tests/test_ap_import_clean.py`。
- **触るファイル**: 上の全部（新規）。`git init` はしない。
- **合格のテスト**:
  - `pytest -q` が全部通る。通った件数を報告する（これが「取り込んだ時点の件数」になる）。
  - `test_ap_import_clean.py::test_no_private_artifacts` — `data/`・`*.db`・`eval/questions.jsonl`・`eval/_qgen_*.py`・`domain/domain.yaml`・`eval/cycles.jsonl` が無い。
  - `::test_scripts_keep_bom` — `scripts/*.ps1` の先頭 3バイトが BOM。
  - `::test_gitattributes_pins_line_endings` — `.sh` が LF・`.ps1` が CRLF・`.pdf` が binary と書いてある。
  - `::test_license_not_copied` — 根に `LICENSE` が無い（T14 が書くまで）。
  - `::test_no_user_paths_in_sources` — `src/`・`eval/`・`scripts/`・`tests/` に、利用者のホームを指す絶対パス（`C:\Users\`・`/home/`・`/Users/`）が 0件。
- **依存**: なし。最初に 1本だけ走る。

### T02 土台: 設定・状態・段の表・保管庫（Sonnet）

- **目的**: 全段が使う土台を作る。段の表を先に決め、後のタスクが `cli.py` を触らずに済むようにする。
- **触るファイル**: `src/autopilot/__init__.py`・`__main__.py`・`cli.py`・`stages.py`・`config.py`・`state.py`・`paths.py`・`events.py`・`preflight.py`・`vault.py`・`autopilot.example.yaml`・`pyproject.toml`（`autopilot` パッケージと `prompts/*.md` を入れる）・`tests/test_ap_config_state.py`。
- **やること**: 設定の読み込みと検査（知らないキーは落とす・規模 quick/standard/deep の初期値）/ `state.json` の原子的な書き込み / `done/<段>.json`（入力のハッシュ）/ `events.jsonl` / 鍵（PID）/ `STOP` の合図 / `ap` のコマンド（`init`・`plan`・`run`・`resume`・`status`・`stop`・`quickstart`。`ask`・`report` は段の表と同じく、名前でモジュールを遅れて読む）/ S0 の準備（DESIGN 4章 S0。Haiku への 1回の確認は `LLMPool` を引数で受ける）/ 保管庫（DESIGN 6章・13章。場所は乱数 32桁の名前）/ `load_runtime`・`save_runtime`（`domain/runtime.yaml`。DESIGN 13章）/ `stages.run_stage(名前, ctx)` / 二重起動の鍵は OS のファイルロック（Windows `msvcrt.locking`・macOS/Linux `fcntl.flock`。標準ライブラリだけ）/ `retry_io(fn)`（0.2→3.2秒・5回）/ ディスクの空きの確認（`preflight.min_free_gb`）。まだ無い段のモジュールは「未実装」と出して止まる。
- **合格のテスト**（`tests/test_ap_config_state.py`）:
  - `test_example_config_loads_and_unknown_key_rejected`
  - `test_run_refuses_without_consent` — `consent.send_to_claude: false` なら終了コード 2。LLM の呼び出し 0回。
  - `test_state_write_is_atomic` — 書き込みの途中で例外を起こしても、前の `state.json` が読める。
  - `test_done_marker_invalidated_when_input_hash_changes` — 資料か設定を変えると、その段から後ろが「やり直し」になる。
  - `test_resume_starts_at_first_stage_without_done`
  - `test_lock_blocks_second_run_while_first_process_alive` — 別のプロセスが鍵を握っている間は始めない。
  - `test_lock_file_left_by_dead_process_does_not_block` — 鍵のファイルと古い PID が残っていても、握っているプロセスがいなければ始められる（PID の使い回しに左右されない）。
  - `test_retry_io_retries_permission_error_then_succeeds` / `test_retry_io_gives_up_after_5`
  - `test_load_runtime_defaults_and_roundtrip` — 無ければ `adaptive`・`haiku`。書いて読める。知らないキーは落とす。
  - `test_run_stage_resolves_by_name_lazily` — まだ無い段は「未実装」。import は呼ぶときだけ。
  - `test_preflight_fails_when_free_disk_below_min`
  - `test_vault_dir_name_is_random_and_not_in_child_env` — 保管庫のパスが、子に渡す環境変数のどれにも入っていない。
  - `test_stop_flag_halts_after_current_step`
  - `test_vault_is_outside_repo_and_rejects_unknown_caller` — 保管庫のパスがリポジトリの下でない。`load_heldout("improver")` は例外。
  - `test_vault_leak_needles_include_canary_ids_and_paths`
  - `test_preflight_lists_excluded_secret_like_files` — `.env`・`id_rsa`・`*.pem` を外して一覧に出す（開かない）。
- **依存**: T01。

### T03 LLM の層: 役 → モデル・並列・枠切れ・記録（Sonnet）

- **目的**: `claude -p` の起こし方を 1か所にまとめる。
- **触るファイル**: `src/autopilot/llm_pool.py`・`src/ragkit/llm.py`（外す環境変数を設定から受ける・失敗の種類を返す。既存の引数と返り値は壊さない）・`tests/test_ap_llm_pool.py`。
- **やること**: `LLMPool`（DESIGN 13章）: 役 → モデル / 同時 `concurrency` 本 / JSON の取り出しと必須キーの確認・1回のやり直し / 失敗の種類（`rate_limited`・`timeout`・`bad_output`・`other`）/ 枠切れの待ち（5→15→30→60分・待つ関数は差し替えられる）/ 1時間あたりの上限 / `calls.jsonl`（役・モデル・秒・成否だけ。プロンプトは書かない）/ 待ちの決まり: 5→15→30→60分、そのあと 60分おき、合計 `rate_limit_max_wait_hours`（6）を超えたら `RateLimitGiveUp` を上げる（上の層が状態を保存して止まる。落とさない）/ `spawn_agent(role, prompt, system, allowed_tools, disallowed_tools, cwd, timeout_min)`（改善役用。ファイルの道具だけ）/ `run_tree(cmd, timeout, env, cwd)`: 子を起こし、時間切れなら**孫まで木ごと止める**（Windows は `taskkill /F /T /PID`、macOS/Linux は `start_new_session=True` で起こして `os.killpg`）。`claude -p` も pytest もこれを通す / `FakeLLMPool`。`RAGKIT_CLAUDE_EXE`（偽の claude への差し替え口）を保つ。
- **合格のテスト**（`tests/test_ap_llm_pool.py`）:
  - `test_child_env_has_no_api_key` — 親に `FOO_API_KEY`・`ANTHROPIC_API_KEY`・`ANTHROPIC_AUTH_TOKEN` を置いても、子の環境に 0個。残っていたら起こさずに例外。
  - `test_child_flags` — `--no-session-persistence`・`--setting-sources project`・`CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`・道具なしの役は `--tools ""`。
  - `test_role_maps_to_model`
  - `test_call_json_retries_once_then_returns_none`
  - `test_rate_limit_is_classified_and_waits_then_succeeds` — 偽の claude が 1回目だけ枠切れの文を返す。待つ関数が 1回呼ばれ、結果は成功。
  - `test_hourly_cap_blocks_and_resumes`
  - `test_map_runs_at_most_concurrency_at_once`
  - `test_ledger_has_no_prompt_text` — `calls.jsonl` に、渡したプロンプトの文字が無い。
  - `test_rate_limit_keeps_waiting_hourly_then_gives_up_cleanly_after_max_hours` — 110分で落ちない。6時間を超えたら `RateLimitGiveUp`。
  - `test_timeout_kills_whole_process_tree` — 孫（眠り続ける子の子）を持つ偽のコマンドを時間切れにし、孫の PID が生きていないことを確かめる（Windows と POSIX の両方の道。動いている OS の道を実行し、もう片方は呼ぶコマンドの形を確かめる）。
  - `test_spawn_agent_passes_tool_lists_and_strips_keys`
  - `test_existing_ragkit_llm_contract_unchanged` — `get_llm("extractive")` と `clean_env()` が前と同じ動き。
- **依存**: T01。（設定は dict で受ける。T02 を待たない）

### T04 資料の読み込み: Markdown・テキスト・秘密の除外（Sonnet）

- **目的**: PDF に加えて Markdown とテキストを同じ `Block` にそろえる。秘密の名前のファイルを開かない。
- **触るファイル**: `src/ragkit/loader.py`・`src/ragkit/extract_text.py`・`src/ragkit/store.py`（`ingest` が `loader` を通す・`documents.sha256` を使って DB の名前の元になるハッシュを返す・既存の `pdf_dir` 引数は残す）・`src/ragkit/cli.py`（`--docs-dir`。`--pdf-dir` は別名で残す）・`src/autopilot/extract_stage.py`（S1）・`tests/fixtures/make_sample_corpus.py`（架空の資料: 既存の PDF 3 + Markdown 2 + テキスト 1）・`tests/test_ap_loader.py`。
- **改行**: Markdown とテキストは UTF-8（BOM があれば外す）で読み、`\r\n` と `\r` を `\n` にそろえてから、字数を数える・疑似ページに切る・ブロックに分ける。`manifest.json` の sha256 は元のバイトのまま（資料が変わったかを見るため）。
- **合格のテスト**（`tests/test_ap_loader.py`）:
  - `test_crlf_and_lf_give_identical_blocks_and_pages` — 同じ文を CRLF と LF で 2つ作り、ブロック・疑似ページの境目・チャンクの本文が完全に同じ。写し（`quote`）の照合も同じ結果。
  - `test_utf8_bom_is_stripped`
  - `test_markdown_headings_tables_codeblocks_to_blocks` — `#`/`##` が見出しの段、`|` 表が 1つの table ブロック、コードの囲みは切れない。
  - `test_text_paragraphs_and_numbered_headings`
  - `test_pseudo_pages_every_3000_chars`
  - `test_secret_like_files_are_never_opened` — `.env`・`a.pem`・`id_ed25519`・`.secrets/x.txt` を置く。`open` を見張り、1回も開かれない。外した一覧に 4件。
  - `test_only_docs_dir_is_read` — `docs_dir` の外を指すリンクや `..` を追わない。
  - `test_scanned_pdf_is_reported_not_crashing` — 文字 0 の PDF は「非対応」で一覧に出て、ほかは進む。
  - `test_ingest_mixed_corpus_counts` — 6件が入り、全ページ（疑似ページ）にチャンクがある。
  - `test_pdf_dir_alias_still_works` — 既存の `ingest.ps1 -Sample` の道が壊れていない。
  - `test_extract_stage_writes_blocks_and_manifest` — `manifest.json` に sha256・ページ数・警告。
- **依存**: T01・T02（波1b）。

### T05 チャンク方針のエンジン（Sonnet）

- **目的**: 宣言の設定（`chunking.yaml`）どおりに切る。設定が無ければ、今の rag-kit と 1字も違わないチャンクになる。
- **触るファイル**: `src/ragkit/chunk_policy.py`・`src/ragkit/chunk.py`（`build_chunks` の中で方針を読む。引数の形は変えない。`RAGKIT_CHUNKING` か `domain/chunking.yaml`）・`tests/test_ap_chunk_policy.py`。
- **部品**: 単位 5種（`heading`・`fixed`・`page`・`table_row`・`qa_pair`）・`max_chars`・`overlap_sentences`・`table`（`whole`・`row_with_header`）・`path_prefix`・`merge_short_below`・`sticky_code_kinds`・`by_doc_type`。
- **合格のテスト**（`tests/test_ap_chunk_policy.py`）:
  - `test_no_policy_equals_legacy_chunks` — 方針なしと、既定の方針の両方で、架空の PDF のチャンク（本文・ID・ページ）が取り込み前と完全に同じ。
  - `test_validate_rejects_unknown_keys_and_values`
  - `test_fixed_unit_respects_max_chars_and_overlap`
  - `test_table_row_with_header_repeats_header_in_each_row_chunk`
  - `test_table_whole_is_never_cut`
  - `test_qa_pair_keeps_question_and_answer_together`
  - `test_by_doc_type_overrides_default`
  - `test_merge_short_sections`
  - `test_every_source_char_is_in_some_chunk` — 切り方を変えても、本文の文字が落ちない（表・見出しを含む）。
  - `test_page_range_is_kept_for_citation`
- **依存**: T01。

### T06 評価 v2: 写しの根拠・繰り返し・使い回し・揺れの幅（Sonnet）

- **目的**: チャンクを変えても同じ質問で比べられ、揺れを超えたときだけ「上がった」と言える評価にする。
- **触るファイル**: `eval/scoring.py`・`eval/evaldb.py`・`eval/run_eval.py`・`eval/phases.py`・`eval/report.py`・`eval/noise.py`（新）・`eval/cache.py`（新）・`src/autopilot/evalrun.py`・`tests/test_ap_eval_v2.py`。`eval/judge.py` は変えない。
- **やること**: `resolve_gold` に写し（`quote`）の道を足す（空白と全角半角をならして部分一致 → 無ければ、写しの 50% 以上が続けて入るチャンク）/ `gold_integrity` / 1問の点（DESIGN 5.1）/ 評価 DB に `repeat`・`input_key` の列（古い DB はそのまま読める）/ 答えの使い回しの鍵（5.3 の表のとおり: 質問・型・モデル・コードとプロンプト・`domain.yaml`・`runtime.yaml`・最初の検索のチャンク本文。前の回でエージェントに切り替わった問は DB 全体のハッシュ）/ **採点は毎回やり直す**（写しの解決・順位・integrity・ルール採点。LLM なし）/ judge の使い回しの鍵（5.1: 質問 ID・答えの文・断ったか・引用チャンクの本文・正解チャンクの本文・プロンプト・モデル）/ 揺れの幅（5.2。全問が答え直しの周は、回ごとの点の標準偏差との大きい方）/ 隔離した問を除いた点と、0点として入れた点の両方を返す / 型は `load_runtime()` から取り、`Engine.answer(q, mode)` に渡す/ フェーズ別に integrity と、切り替えの適合率・再現率を足す / dev 用と held-out 用の DB を別のパスに書ける / `IMPROVE_BRIEF.md` を作る関数（dev だけ・狙うフェーズ・外した 5問・各問の検索の上位 10件と順位の内訳・ゲートと足りたか判定の結果・チャンクの警告。改善役は自分で回せないので、ここに全部入れる）。
- **合格のテスト**（`tests/test_ap_eval_v2.py`）:
  - `test_quote_gold_survives_rechunk` — 2つの切り方で、同じ質問の根拠が正しいチャンクに当たる。
  - `test_quote_gold_tolerates_whitespace_and_width`
  - `test_split_quote_counts_against_integrity` — 写しが 2つのチャンクに割れたら integrity が下がる。
  - `test_legacy_heading_gold_still_works`
  - `test_question_score_table` — DESIGN 5.1 の 4行。
  - `test_band_formula_matches_hand_calculation` — 手で計算した 3例と小数 4桁まで一致。
  - `test_band_floor_is_two_questions`
  - `test_unchanged_input_key_reuses_results_and_makes_zero_calls`
  - `test_changed_chunk_invalidates_only_affected_questions`
  - `test_same_answer_and_same_cited_chunks_is_judged_once`
  - `test_same_answer_but_changed_cited_chunk_text_is_rejudged` — 答えの文は同じ・引用チャンクの本文だけ変える → 採点し直し、`faithful` の変化が点に出る。
  - `test_same_answer_but_changed_gold_chunk_text_is_rejudged`
  - `test_domain_yaml_change_invalidates_all_answer_keys`
  - `test_agent_used_question_is_invalidated_by_any_db_change` — 前の回でエージェントに切り替わった問は、最初の検索が同じでも、DB のどこかが変われば答え直す。
  - `test_reused_answer_is_still_rescored_when_gold_chunk_splits` — 答えは使い回すが、正解チャンクが割れたら integrity と引用の採点が変わる。
  - `test_full_reeval_cycle_uses_larger_of_two_bands` — 問どうしがそろって揺れる偽の LLM では、回ごとの標準偏差の方が大きくなり、そちらが使われる。
  - `test_scores_with_and_without_quarantine_are_both_returned`
  - `test_brief_includes_precomputed_search_ranks_and_gate_results`
  - `test_sqlite_connections_are_closed` — 評価のあと、評価 DB のファイルをすぐ消せる（Windows でも）。
  - `test_noop_change_false_keep_rate` — 偽の LLM が 10% でひっくり返す。効果のない直しを 50周。誤った「残す」が 3回以下（乱数の種は固定）。**A5**
  - `test_real_gain_of_five_questions_is_kept` — 60問中 5問が本当に直る変更は「上がった」になる。
  - `test_switch_precision_recall_from_normal_and_agent_runs`
  - `test_brief_contains_dev_only` — held-out の質問を混ぜた DB から作っても、`IMPROVE_BRIEF.md` に held-out の質問文・ID が無い。
  - `test_old_evaldb_migrates`
- **依存**: T01・T02・T03・T05（波1b）。

### T07 切り替え判定の直し（Haiku）

- **目的**: 足りたか判定の LLM に、証拠の先頭 300字ではなく全文（1件 1,500字まで）を渡す。
- **触るファイル**: `src/ragkit/sufficiency.py`（`check_sufficiency` の証拠の組み立ての 1か所）・`tests/test_ap_sufficiency.py`。
- **合格のテスト**（`tests/test_ap_sufficiency.py`）:
  - `test_llm_check_sees_text_beyond_300_chars` — 答えの根拠が本文の 400字目より後ろにあるチャンクで、LLM に渡るプロンプトにその文が入っている。
  - `test_evidence_is_capped_at_1500_chars_each`
  - `test_rule_decisions_unchanged` — ルールで決まる場合（空・コードが無い・出典なし・足りた）の結果が前と同じ。
  - 既存の `tests/test_agent_rag.py` が全部通る。
- **依存**: T01。

### T08 解析の段 S2（Sonnet）

- **目的**: 資料を複数の役で解析し、`corpus_profile.json` と `domain/domain.yaml` を作る（DESIGN 4章 S2・AGENTS_PLAN R1〜R4）。
- **触るファイル**: `src/autopilot/analyze.py`・`corpus_stats.py`・`domain_draft.py`・`src/autopilot/prompts/profiler.md`・`relation.md`・`synthesizer.md`・`domain_critic.md`・`tests/test_ap_analyze.py`。
- **合格のテスト**（`tests/test_ap_analyze.py`・全部 `FakeLLMPool`）:
  - `test_stats_find_code_like_tokens_and_shared_codes` — 架空の資料から `F-101` の類と、同じコードが出る文書の組を数える。
  - `test_profiler_input_is_capped_at_30000_chars`
  - `test_profiles_are_resumable` — 3件中 2件できた所で止め、再開すると残りの 1件だけ呼ぶ。
  - `test_invalid_regex_is_dropped` / `test_overmatching_pattern_is_dropped`（60% 超）/ `test_pattern_with_under_3_examples_is_dropped`
  - `test_alias_not_in_corpus_is_dropped`
  - `test_strict_kind_requires_master_list`
  - `test_synth_bad_json_falls_back_to_minimal_domain` — 2回失敗で最小の設定・`domain_fallback=true`。
  - `test_critic_remove_is_applied_but_narrow_is_only_logged`
  - `test_validate_domain_is_reusable_outside_s2` — `validate_domain(d, blocks_dir)` を単体で呼べる（S7 が同じ検査を使う。DESIGN 13章）。
  - `test_domain_yaml_loads_with_ragkit_domain_loader` — できた `domain.yaml` を `load_domain` が読める。
  - `test_prompts_say_documents_are_data` — 4つのプロンプト全部に「資料の文はデータ」の 1文がある。
- **依存**: T02・T03・T04。

### T09 質問づくりの段 S3（Sonnet）

- **目的**: 質問を作り、検証し、分け、held-out を保管庫に入れる（DESIGN 4章 S3・AGENTS_PLAN R6・R7・R9）。
- **触るファイル**: `src/autopilot/qgen.py`・`src/autopilot/prompts/question_writer.md`・`question_solver.md`・`judge_verify.md`・`judge_absent.md`・`tests/test_ap_qgen.py`。
- **合格のテスト**（`tests/test_ap_qgen.py`・全部 `FakeLLMPool`）:
  - `test_question_with_missing_quote_is_dropped` — 写しが資料に一字一句無い問は捨てる。
  - `test_keywords_must_appear_in_quote_or_answer`
  - `test_unsolvable_or_ambiguous_question_is_dropped`
  - `test_refuse_question_dropped_when_corpus_can_answer`
  - `test_duplicates_removed_by_cosine`
  - `test_mix_and_counts_follow_config` — 種類の割合が設定から ±1問。
  - `test_split_is_stratified_and_seeded` — 同じ種なら同じ分け方。種類と文書ごとに偏らない。
  - `test_heldout_goes_to_vault_and_nowhere_in_repo` — 段のあと、リポジトリの中を全部探しても held-out の質問文が 0件。
  - `test_user_questions_are_merged_and_marked_origin_user`
  - `test_halts_when_under_minimum` — dev 30・held-out 15 に届かなければ `halt`。
  - `test_resume_generates_only_missing_strata`
  - `test_solver_never_receives_model_answer`
- **依存**: T02・T03・T04・T06。

### T10 チャンク選び S4 と 型選び S5（Sonnet）

- **目的**: 候補を点で比べて切り方を選ぶ。数字で型を選ぶ（DESIGN 4章 S4・S5・AGENTS_PLAN R5）。
- **触るファイル**: `src/autopilot/chunk_select.py`・`mode_select.py`・`src/autopilot/prompts/chunk_planner.md`・`tests/test_ap_select.py`。
- **合格のテスト**（`tests/test_ap_select.py`）:
  - `test_baselines_c0_c1_always_included`
  - `test_invalid_candidate_is_skipped_not_fatal`
  - `test_score_formula` — 0.5×recall@5 + 0.2×MRR + 0.2×integrity + 0.1×recall@10。
  - `test_keeps_c0_when_gain_under_two_questions`
  - `test_picks_best_when_gain_two_or_more`
  - `test_no_llm_calls_during_candidate_scoring` — 比べる間の LLM 呼び出しは 0回（方針役の 1〜2回だけ）。
  - `test_max_two_rounds_and_seven_candidates`
  - `test_planner_never_sees_heldout` — 方針役へのプロンプトに held-out の文が無い。
  - `test_mode_table_rows_1_to_4` — DESIGN S5 の 4行それぞれに当たる数字を与え、`normal`・`adaptive`・`agent`・`adaptive（差なし）` になる。
  - `test_mode_decision_json_records_numbers_and_row`
  - `test_runtime_yaml_written_via_save_runtime_and_loaded_by_load_runtime` — 書くのは `config.save_runtime`、読むのは `config.load_runtime`（T02）。`src/ragkit/` は触らない。
  - `test_unselected_candidate_dbs_are_deleted_scores_kept` — 段の終わりに、選ばれなかった候補の `rag.db` が無く、`scores.json` と `chunking.yaml` は残る。
- **依存**: T05・T06・T08・T09。

### T11 改善サイクル S6・S7: 影の git・漏れの見張り・診断（Sonnet）

- **目的**: 1周 = 1か所直す → テスト → 評価 → 残すか戻す。2周伸びなければ止まって評価データを疑う（DESIGN 4章 S6・S7・5章・6章・AGENTS_PLAN R10・R11）。
- **改善役は実行しない**: `spawn_agent` に渡す道具は `Read`・`Glob`・`Grep`・`Edit`・`Write` だけ。pytest・取り込み・評価は、G1 の検査を通ったあとで指揮（このコード）が `run_tree` で回す。pytest が落ちたら、失敗の末尾 40行を渡して 1回だけ直させる。
- **S4・S5・S6 のやり直し**は `stages.run_stage(名前, ctx)` だけで呼ぶ（T10 を import しない）。やり直したら使い回しを捨てて S6 を測り直し、前の最良を揺れの幅より上回るときだけ替える。
- **触るファイル**: `src/autopilot/baseline.py`・`cycle.py`・`shadow_git.py`・`leak_check.py`・`code_lint.py`・`doctor.py`・`src/autopilot/prompts/improver.md`・`eval_doctor.md`・`tests/test_ap_cycle.py`。
- **合格のテスト**（`tests/test_ap_cycle.py`・改善役は偽の関数に差し替える）:
  - `test_revert_hash_equal_20_random_cases` — 無視ファイルの変更・新規・削除・改名を乱数で混ぜて 20回。戻したあとの木のハッシュが 20/20 一致。**A3**
  - `test_revert_restores_git_ignored_domain_yaml` — 基準に無かった `domain.yaml` は消え、あった物は元に戻る。
  - `test_state_files_do_not_dirty_tracked_tree` — `.autopilot/`・`work/` に何を書いても「変更なし」。
  - `test_shadow_git_has_no_remote_and_does_not_touch_user_git`
  - `test_out_of_scope_edit_is_reverted` — `eval/scoring.py`・`src/autopilot/*`・`tests/test_ap_*.py`・`src/ragkit/llm.py` を触ったら `violation` で戻す。
  - `test_too_many_files_or_lines_is_violation`（4ファイル・121行）
  - `test_test_count_must_not_decrease`
  - `test_cycle_refuses_to_start_when_baseline_tests_fail`
  - `test_pytest_failure_reverts`
  - `test_within_band_is_reverted_and_above_band_is_kept`
  - `test_guard_metric_blocks_keep` — 点は上がったが、断る問の正解が 2問減る → 戻す。
  - `test_leak_detector_catches_5_planted_leaks` — held-out の質問文・答え・カナリア・保管庫のパス・質問 ID。5/5 で run が止まる。**A4**
  - `test_improver_tool_lists` — 許す道具は `Read`・`Glob`・`Grep`・`Edit`・`Write` だけ。`Bash`・`WebFetch`・`WebSearch` が無い。禁じる読み取りの一覧が AGENTS_PLAN R10 のとおり。
  - `test_nothing_written_by_improver_runs_before_lint` — 偽の改善役が「動いたら印のファイルを作るテスト」を書く。検査で違反になり、印のファイルは作られない（pytest が呼ばれていない）。
  - `test_code_lint_blocks_home_env_net_access` — 足した行に `Path.home()`・`os.environ`・`subprocess`・`socket`・`urllib`・`eval(`・`.rag-autopilot`・リポジトリの外へ出るパス のどれか → 8種とも違反。**A9**
  - `test_code_lint_allows_ordinary_ragkit_edit` — ふつうの直し（正規表現・文字列の処理・SQL）は通る。
  - `test_memorized_dev_answer_in_domain_is_violation` — dev の模範解答・質問文の 12字以上を `system_prompt_extra`・`aliases`・`src/` に足す → 違反。**A9**
  - `test_prompt_extra_caps` — 1周で 301字足す・合計 1,201字 → 違反。
  - `test_domain_edit_runs_s2_validation` — 資料に無い別名・当たりすぎの正規表現を `domain.yaml` に足す → 違反（`validate_domain` を引数で受ける。テストでは偽物）。
  - `test_pytest_failure_gets_one_fixup_then_reverts` — 1回目の失敗で直し直しを 1回呼ぶ。2回目も落ちたら戻す。直し直しにも検査がかかる。
  - `test_quarantine_is_not_counted_as_improvement_and_rebaselines` — 隔離の直後、最良の点と揺れの幅が残った問で測り直され、`stall` の数え直しに「残す」として入らない。
  - `test_quarantine_alone_never_reaches_stop_score` — 60問中 9問を隔離して残りが 0.96 でも、隔離を 0点として入れた点（0.82）で判定するので終わらない。**A9**
  - `test_restrategy_discards_cache_reruns_baseline_and_commits_or_reverts` — 大きな手のあと、使い回しが 0件・S6 が呼ばれる・上回れば新しい基準の commit・上回らなければ `runtime.yaml` と `chunking.yaml` が前の中身に戻る。
  - `test_runtime_yaml_is_tracked_but_out_of_improver_scope`
  - `test_restrategy_calls_stages_by_name_only` — `cycle.py` が `autopilot.chunk_select`・`autopilot.mode_select` を import していない。
  - `test_revert_retries_when_file_is_locked` — 戻す途中で 2回 `PermissionError` を起こしても、やり直して戻し終え、ハッシュが一致する。
  - `test_rate_limit_giveup_saves_state_and_halts_cleanly`
  - `test_heldout_score_never_in_cycles_or_brief`
  - `test_same_cause_retry_is_blocked_after_two`
  - `test_two_stalls_trigger_doctor`
  - `test_doctor_quarantines_but_never_edits_keys` — 隔離のあと、質問ファイルの正解・要点が 1字も変わっていない。隔離した問は点から外れる。
  - `test_quarantine_over_15_percent_halts`
  - `test_third_dead_end_finishes_loop`
  - `test_crash_mid_cycle_resumes_from_last_kept`
  - `test_rate_limit_does_not_count_as_error_cycle`
  - `test_stop_conditions` — 周の上限・時間の上限・目標の点・`STOP`。
- **依存**: T02・T03・T06。

### T12 入口のスクリプトと ask（Haiku）

- **目的**: Windows PowerShell と macOS/Linux の両方で、同じ言葉で動かせる入口にする。
- **触るファイル**: `scripts/ap.ps1`・`scripts/ap.sh`・`scripts/setup.sh`・`scripts/setup.ps1`（そのまま。直すなら最小）・`scripts/improve_cycle.ps1`（`ap.ps1 run --from S7` を呼ぶだけの薄い入口に替える）・`scripts/_common.ps1`（変えない）・`src/autopilot/ask.py`（1問・対話・`runtime.yaml` の型・質問ログは設定が true のときだけ）・`tests/test_scripts.py`（決まりの確認を新しい形に合わせる）・`tests/test_ap_ask.py`。
- **`setup.sh` の中身（決める）**: (1) `python3.13`・`python3.12`・`python3.11`・`python3` の順に探し、**3.11 以上**を選ぶ。無ければ、入れ方を 1行出して終了コード 2（古い `python3` で進まない） (2) `.venv` を作る (3) Linux は CPU 版の torch を先に入れる（`--index-url https://download.pytorch.org/whl/cpu`。`setup.ps1` と同じ考え）。macOS は既定の配布物のまま (4) `requirements-dev.txt` を入れ、pip の失敗を見逃さない (5) `--download-model` で埋め込みモデルを先に落とす (6) `--dry-run` で、実際には入れずに「選んだ Python・入れる順・使う index」を出す (7) 空きが 10GB 未満なら警告を出す（止めない。数字は目安）。
- **`ap.sh` / `ap.ps1`**: `.venv` の python で `python -m autopilot` を呼ぶだけ。引数をそのまま渡す。
- **合格のテスト**:
  - `tests/test_scripts.py::test_setup_sh_dry_run_picks_python_311_plus_and_cpu_torch_on_linux` — bash があるときだけ。`--dry-run` の出力に、3.11 以上の Python と、Linux なら CPU の index がある。
  - `::test_setup_sh_rejects_old_python` — 偽の `python3`（3.9 と答える）しか無い PATH で、終了コード 2 と入れ方の 1行。
  - `::test_ap_wrappers_pass_args_through`
  - `tests/test_scripts.py::test_expected_scripts_exist` — `ap.ps1`・`ap.sh`・`setup.ps1`・`setup.sh` がある。
  - `::test_powershell_syntax` / `::test_scripts_have_bom_for_windows_powershell`（既存のまま通る）
  - `::test_sh_scripts_have_lf_and_shebang` — `.sh` は LF・`#!/usr/bin/env bash`・`set -euo pipefail`（LF は T01 の `.gitattributes` が守る。書くときも `newline="\n"`）。
  - `::test_no_push_in_scripts`
  - `tests/test_ap_ask.py::test_ask_uses_mode_from_runtime_yaml`
  - `::test_ask_prints_answer_and_citations`
  - `::test_question_log_off_by_default_and_on_when_enabled`
  - `::test_ask_refuses_before_ingest_with_clear_message`
- **依存**: T02。

### T13 通しの実行・最終レポート・CLAUDE.md・README の仕上げ（Sonnet）

- **目的**: 全段をつなぎ、止めても続きから行けることを通しで確かめる。最終レポートを作る（DESIGN 4章 S8・AGENTS_PLAN R12）。
- **触るファイル**: `src/autopilot/pipeline.py`・`final_report.py`・`src/autopilot/prompts/auditor_defender.md`・`auditor_critic.md`・`tests/test_ap_e2e.py`・`CLAUDE.md`（新規。`docs/ragkit/CLAUDE.md` の「絶対に守る」を引き継ぎ、autopilot の決まりを足す）・`README.md`（下書きのコマンドを、できた実物に合わせる）。
- **合格のテスト**（`tests/test_ap_e2e.py`・`FakeLLMPool`・架空の資料）:
  - `test_smoke_run_completes_with_fake_llm` — S0〜S8 が 5分以内。`claude` の呼び出し 0回。**A1**
  - `test_kill_and_resume_at_three_points` — S2 の途中・S6 の途中・S7 の評価中で止め、`resume`。止めなかったときと同じ最終状態（`final.json` の数字・影の git の先頭）。**A2**
  - `test_final_report_has_interval_and_no_heldout_text` — held-out の率・件数・95% 区間がある。held-out の質問文が無い。隔離の数と「やっていないこと」がある。
  - `test_report_shows_both_scores_with_and_without_quarantine`
  - `test_report_flags_dev_heldout_gap_over_10_points`
  - `test_s7_domain_gate_uses_real_validate_domain` — 通しでは、T11 の検査に T08 の本物の `validate_domain` がつながっている。
  - `test_readme_says_license_needs_owner_legal_check_and_quick_first`
  - `test_auditor_inputs_have_no_heldout_text`
  - `test_audit_failure_still_writes_report_marked_unaudited`
  - `test_quickstart_then_ask_without_any_llm_analysis`
  - `test_status_shows_stage_cycle_scores_calls`
  - `test_claude_md_keeps_hard_rules` — `CLAUDE.md` に「秘密を読まない」「held-out を見ながら直さない」「push しない」「`_API_KEY` を外す」がある。
  - 全体の `pytest -q` が通り、件数が T01 の件数以上。**A7**
- **依存**: T02〜T12 の全部。

### T14 配る前の掃除とライセンス（Haiku）

- **目的**: 配っても困らない状態かを機械で見張る。
- **触るファイル**: `tests/test_ap_repo_hygiene.py`・`THIRD_PARTY.md`（依存のライセンスを今の `requirements.txt` と照らす）・`LICENSE`（新しく書く。MIT ではなく、短い独自の文: 「購入者本人の個人利用と、購入者の社内での利用だけを許す。再配布・再販売・公開はできない。無保証」。日本語と英語で各 5行以内。**法的な確認は持ち主が別にする**と `LICENSE` の頭の注記と README に書く）・`pyproject.toml` の `license` の 1行だけ（T02 が終わったあとなので重ならない）。`.gitattributes` は T01 のものを確かめるだけ（変えない）。
- **合格のテスト**（`tests/test_ap_repo_hygiene.py`）:
  - `test_no_personal_names_emails_or_home_paths` — 追う対象のファイル全部に、メールアドレスの形・利用者のホームの絶対パスが 0件。
  - `test_no_push_or_remote_in_code` — `src/`・`scripts/` に `git push`・`remote add` が無い。
  - `test_generic_code_has_no_domain_terms` — `src/autopilot/` と `prompts/` に、架空の例以外の型番・社名らしい語が無い（既存の ragkit のテストと同じ考え）。
  - `test_gitignore_covers_private_outputs` — `data/`・`.autopilot/`・`work/`・`autopilot.yaml`・`domain/domain.yaml`・`eval/questions.dev.jsonl` が無視される。
  - `test_no_noncommercial_datasets_bundled` — CC BY-NC のデータ名（THIRD_PARTY に並べた名前）がリポジトリに無い。
  - `test_license_is_proprietary_no_redistribution` — `LICENSE` に「再配布」の禁止があり、「MIT」の字が無い。`pyproject.toml` も MIT でない。
  - `test_third_party_still_lists_dependency_licenses` — 依存（MIT・Apache-2.0 など）の表示は残っている。
  - `test_third_party_lists_every_requirement`
  - `test_no_api_key_usage_in_code` — `src/` に `ANTHROPIC_API_KEY` を**読む**コードが無い（外す側の一覧は除く）。
- **依存**: T02〜T12（読むだけ）。T10 と同時に動かせる。

---

## 3. 指揮（Claude Code）がやること（タスクの外）

| いつ | やること |
|---|---|
| 各波の前 | 契約（DESIGN 13章）を、その波の担当に渡す。触るファイルの表を渡す |
| 各波の終わり | 全体の `pytest -q` を 1回。落ちたら、落ちたテストの持ち主のタスクに返す（自分で直さない） |
| T13 のあと | 本物の `claude` で 1回だけ、架空の資料で `ap run --profile quick` を通す（手で・時間・呼び出しの回数・ディスクの使用量・枠切れのときの実際の文を測る）。DESIGN 10章の見積もりと `rate_limit_patterns`・README の空き容量を〔実測〕に書き換える |
| T13 のあと | macOS か Linux の 1台で `setup.sh` と `ap.sh run --profile smoke` を通す（持ち主に機械があるかを聞く。無ければ「未確認」と README に書く） |
| 最後 | 別の目（弁護役と論破役）にコードと設計を見せる。指摘は手元で確かめてから直す |
| しないこと | `git init`・GitHub のリポジトリ作成・push・公開は、持ち主の はい があるまでしない |

## 4. 見積もり〔推定〕

| タスク | 大きさ（新しいコードの行・テストを除く） | モデル |
|---|---|---|
| T01 | 0（写すだけ）+ テスト 40 | Haiku |
| T02 | 約 450 | Sonnet |
| T03 | 約 300 | Sonnet |
| T04 | 約 350 | Sonnet |
| T05 | 約 350 | Sonnet |
| T06 | 約 500 | Sonnet |
| T07 | 約 10 | Haiku |
| T08 | 約 450 + プロンプト 4本 | Sonnet |
| T09 | 約 400 + プロンプト 4本 | Sonnet |
| T10 | 約 350 + プロンプト 1本 | Sonnet |
| T11 | 約 650 + プロンプト 2本 | Sonnet |
| T12 | 約 200 | Haiku |
| T13 | 約 350 + プロンプト 2本 | Sonnet |
| T14 | 約 0 + テスト 120 | Haiku |

行数は見立て。測っていない。いちばん重いのは T11（戻し・見張り・診断）と T06（揺れの幅と使い回し）。この 2本は、できたあと別の目で見る。
