# 依存のライセンス（THIRD_PARTY）

このリポジトリ本体は独自ライセンス（`LICENSE`・再配布不可）。実行時に入る依存は下表。**AGPL・GPL のものは入れていない**（PDF の読み取りに PyMuPDF（AGPL-3.0）を使わず、pdfplumber（MIT）にしている理由）。
確認の方法: 依存を入れた `.venv` で `pip show <名前>` の License 欄（2026-11-28 に `importlib.metadata` で確認した値）。依存を足したら、この表も更新する。

## 直接の依存（requirements.txt）

| パッケージ | 用途 | ライセンス |
|---|---|---|
| pdfplumber | PDF の文字・表の読み取り | MIT |
| sqlite-vec | SQLite のベクトル検索（vec0） | MIT / Apache-2.0（二重） |
| sentence-transformers | 埋め込みモデルの実行 | Apache-2.0 |
| numpy | 配列計算 | BSD-3-Clause（同梱部品に 0BSD・MIT・Zlib・CC0） |
| PyYAML | ドメイン設定（YAML）の読み込み | MIT |

## 開発用（requirements-dev.txt）

| パッケージ | 用途 | ライセンス |
|---|---|---|
| pytest | テスト | MIT |
| reportlab | テスト用の架空 PDF を作る | BSD |

## 主な間接の依存（上の依存が引いてくるもの）

| パッケージ | ライセンス | 備考 |
|---|---|---|
| pdfminer.six | MIT | pdfplumber の中身 |
| pypdfium2 | BSD-3-Clause / Apache-2.0 | pdfplumber の中身（同梱の pdfium は BSD-3-Clause） |
| Pillow | MIT-CMU | |
| torch | BSD-3-Clause | sentence-transformers が使う |
| transformers / huggingface_hub / tokenizers / safetensors | Apache-2.0 | |
| tqdm | MPL-2.0 AND MIT | MPL-2.0 は弱いコピーレフト（tqdm のファイルを改変して配るときだけ、そのファイルの公開が要る）。このリポジトリは tqdm を改変していない |
| scikit-learn / scipy | BSD-3-Clause | sentence-transformers が引く |
| regex | Apache-2.0 AND CNRI-Python | |
| cryptography | Apache-2.0 OR BSD-3-Clause | pdfminer.six が引く |

間接の依存は版によって変わる。配る前（git push や社内配布の前）に `pip-licenses` などで一覧を作り直し、AGPL・GPL・SSPL が混ざっていないかを確かめる。

## モデル（pip ではなく Hugging Face から落ちる）

| モデル | 用途 | ライセンス | 出典 |
|---|---|---|---|
| cl-nagoya/ruri-v3-30m | 埋め込み（256 次元・約 37M パラメータ） | Apache-2.0 | https://huggingface.co/cl-nagoya/ruri-v3-30m |

最初の実行時に自動で `~/.cache/huggingface` へ落ちる（`scripts\setup.ps1 -DownloadModel` で先に落とせる）。リランカー（ruri-v3-reranker-310m）は使っていない。

## 外部サービス

- 回答の生成と「足りたか判定」は `claude -p`（Claude Code のサブスク）。API キーは使わない。Claude Code 自体の利用条件は Anthropic の規約に従う。
- Cloudflare への移行（`docs\SCALING.md`）は任意。使うときは各サービスの規約と料金に従う。

## 資料

PDF・DB・質問・評価の結果は、他社・自社の資料なのでこのリポジトリに入れない（`.gitignore`）。`tests/fixtures/make_sample_pdf.py` が作るのは架空の例だけ。
