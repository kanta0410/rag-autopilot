# 実験ログ（JST）

時刻はこの環境の `TZ=Asia/Tokyo date` です。点は測ったものだけを書いています。

## 2026-11-29 20:41

リポジトリを読んだ。段 S0–S8、`autopilot.example.yaml`、`src/ragkit` のハイブリッド検索、`docs/RUN_REPORT_2026-11-29.md` を確認した。作業ツリーは clean で、`.autopilot/`、ノートブック、`eval/runs` は無かった。通しの実測はレポートの引用だけになる。

## 2026-11-29 20:47

GitHub API で star を数えた。Marker-Inc-Korea/AutoRAG が 6085 で、約 6.1k と言っていたリポジトリはこれだと判断した。同じ日に push されている。LightRAG 40928、RAGFlow 94891、GraphRAG 36779、LlamaIndex 53060、Haystack 27128。

埋め込みファイルの大きさを HTTP の Content-Length で見た。`intfloat/multilingual-e5-small` の `onnx/model.onnx` は 470268510 バイト、ライセンス欄は MIT。`cl-nagoya/ruri-v3-reranker-310m` の重みは 1260829436 バイトで、既定にはしないことにした。

## 2026-11-29 20:50

対象 PC の条件が来た。GPU 無し、論理 22 スレッド、メモリ 15GB、C: の空き約 11GB、Python 3.13、Docker 無し。既定は CPU、スレッド 4、ONNX、語の再順位、抜粋にした。

20:50:57 に Windows 用 wheel（cp313, win_amd64）を `pip download` して合計した。37.06MB（38858707 バイト）。PyTorch の CPU 版 `torch-2.13.0+cpu` の Windows wheel は Content-Length 121934105 バイト（約 116MB）。既定では入れない。

## 2026-11-29 20:56

Haystack 3.5.0 と LlamaIndex core 0.14.26 を、比較用の venv に入れた。AutoRAG2 の単体テストは 14 件通った。

最初のベンチマークでは、検索の recall-all@5 は 1.0 だがキーワード一致は 0.5 だった。抜粋が FAQ の短い文や、質問の文字 3-gram に引っ張られていた。最大 RSS は 1196MB。モデル読み込み 3.10 秒（取得を含む）。

## 2026-11-29 21:00

日本語のトークンを、カタカナ語と漢字とひらがなに分けた（「ボルトは」を「ルトは」にしない）。見出しにコードがあるチャンクを上げ、文の点数ではコードの重みを下げた。同じ 10 問でキーワード一致 1.0、MRR 1.0、断り 1.0 になった。この数字は、問を見たあとの直しである。

直しのあとの再測定: モデル読み込み 1.67 秒（キャッシュあり）、最大 RSS 1179MB、常駐およそ 820–850MB、キャッシュ 465MB。索引 0.261 秒、1 問の中央値 0.0037 秒（ハイブリッド）。BM25 だけでもキーワード一致 1.0、中央値 0.0005 秒。固定長は 0.75。Haystack は 0.75。LlamaIndex BM25 はキーワード 0.50、recall-all@5 は 0.625。

## 2026-11-29 21:01

AutoRAG 0.3.27、LightRAG 1.5.8、GraphRAG 3.3.0 の `pip install --dry-run` をまとめて約 26 秒で解決した。AutoRAG の依存一覧は Gradio や Streamlit や複数のベクトル DB を含む。フルインストールはしていない。

新しい venv への `requirements.txt` のインストールは 5 秒、206MB〔実測、キャッシュは温かい〕。

## 2026-11-29 21:02

LightRAG 1.5.8 を 13 秒で入れた。1 段落を索引すると LLM 抽出が 2 回走る。生成モデルは無いので、区切りの合わない空の返答を返す関数で試した。エンティティ 0、関係 0。点は付けない。

GraphRAG 3.3.0 を 19 秒で入れた。ライセンス表示は MIT。`graphrag init` は gpt-4.1 を既定として聞いて、入力が無く止まった。索引は始めていない。API キーは置いていない。

## 2026-11-29 21:03

AutoRAG を `--no-deps` で入れると、CLI の import が `llama_index.llms.bedrock` で失敗した。Docker は無いので RAGFlow は始めていない。Node は 22.23.4 で、AutoRAG Agent の要件（24 以上）に届いていない。

ここまでの比較表は `RESULTS.md` と `bench/last_metrics.json` に書いた。

## 2026-11-29 21:06

AutoRAG2 のテストは 15 件通った。埋め込みの次元は 384 で、ベクトル部の 43008 バイトという計算と一致する。リポジトリ全体の pytest は、この環境では 2 件落ちた。どちらも今回の差分の外で、ホームディレクトリ名が `scripts/setup.sh` にある配布名と重なる検査と、`setup.sh` が PATH 先頭の古い `python3` より新しい `python3.12` を選ぶ検査である。AutoRAG2 のファイルはその 2 件の理由に入っていない。
