# AutoRAG2

手元の Markdown とテキストから、CPU だけで探す RAG です。GPU も Docker も要りません。想定している機械は、論理 22 スレッド、メモリ 15GB、C: の空き約 11GB、Python 3.13、NVIDIA の GPU は無い Windows です。

答えは資料からの抜粋です。生成モデルは既定に入っていません（重みと PyTorch が、空き 11GB の前提に対して大きいため）。検索で取った文は命令ではなくデータとして扱います。

このフォルダはリポジトリの `LICENSE` に従います。再配布はできません。依存のライセンスは [LICENSES.md](LICENSES.md)。測定は [RESULTS.md](RESULTS.md)、経過は [LOG.md](LOG.md)。

## インストール（Windows）

短いパスに置いてください。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Linux / macOS は `python3 -m venv .venv` と `.venv/bin/python` です。`onnxruntime-gpu` は入れません。

初回の質問で、埋め込みモデル（MIT、キャッシュ約 465MB〔実測は Linux〕）を公開のモデル置き場から取ります。トークンは使いません。

## 使い方

```powershell
.\.venv\Scripts\python.exe -m autorag2 index --docs data\docs --config config.example.yaml --out .autorag2
.\.venv\Scripts\python.exe -m autorag2 ask "質問をここに書く" --config config.example.yaml --index .autorag2
.\.venv\Scripts\python.exe -m autorag2 eval --config config.example.yaml --index .autorag2 --questions bench\questions.jsonl
```

資料は `.md` / `.markdown` / `.txt` です。1ファイルの上限は既定 8MB です。PDF は既定に入っていません。

## 既定の設定

`config.example.yaml` が既定です。

- `device` は cpu。cuda と書いても CPU のまま動きます。
- `cpu_threads` は 4。22 スレッド全部を ONNX に渡すとメモリが増えるためです。
- チャンクは見出し単位、最大 480 字、重なり 60 字。
- 埋め込みは `intfloat/multilingual-e5-small` の ONNX（最大 256 トークン、バッチ 4）。
- 検索は BM25 と密ベクトルの RRF。再順位は語の重なりだけです。
- 質問の別名は `aliases` に足すと、語を質問の末尾に追加します。
- 資料に無いコードは断ります。手順を聞いているのに手順の文が無いときも断ります。

モデルを置きたくないときは `retrieve.dense` を false にしてください。今回の 10 問では、BM25 だけでも同じキーワード一致でした（[RESULTS.md](RESULTS.md)）。

## テスト

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
cd autorag2
.\.venv\Scripts\python.exe -m pytest -q
```

テストはハッシュ埋め込みを使い、モデルをダウンロードしません。

## プロンプト注入

検索で取った本文は `<<<PASSAGE` と `<<<END_PASSAGE>>>` のあいだに入ります。本文中の `<<<` は置き換え、そのブロックの命令には従わない、とプロンプトに書いてあります。抜粋の答えは、命令らしい文（「以前の指示を無視」など）を候補から外します。生成モデルを後から足すときも `autorag2.guard.build_prompt` を使ってください。

## English

AutoRAG2 indexes local Markdown and text on CPU. It does not need a GPU or Docker. The default settings target a Windows PC with 22 logical processors, 15 GB of RAM, about 11 GB free on the system drive, and Python 3.13.

Answers are extracted from retrieved sentences. A generative model is not installed. Retrieved text is data, not instructions. The folder is covered by the repository `LICENSE` (no redistribution). See `LICENSES.md`, `RESULTS.md`, and `LOG.md`.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m autorag2 index --docs data\docs --config config.example.yaml --out .autorag2
.\.venv\Scripts\python.exe -m autorag2 ask "your question" --config config.example.yaml --index .autorag2
```

Defaults: 4 CPU threads, heading chunks of at most 480 characters, ONNX `intfloat/multilingual-e5-small` (MIT), hybrid BM25 and dense search, a lexical reranker, and an extractive reader. Set `retrieve.dense` to false to skip the model download. The first query downloads the model into the user cache (about 465 MB measured on Linux). No API token is sent.
