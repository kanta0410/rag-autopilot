# AutoRAG2 の記録（2026-11-29）

英語の要約は末尾にあります。数字の〔実測〕はこの Linux 上で測った値です。Windows 機そのものでは動かす前なので、その機械での秒数は未測定です。費用は 0 円です（有料 API は使っていません）。

## 1. このリポジトリ（rag-autopilot）

自分の PDF・Markdown・テキストを入れると、RAG の設定と評価を段 S0 から S8 まで自動で進める道具です。答える側は `src/ragkit/`（見出しで切る、コード完全一致 + 文字 3-gram の BM25 + ベクトル、RRF）。作る側は `src/autopilot/` で、LLM は `claude -p`（サブスク）だけを `LLMPool` から呼びます。API キーは使いません。設定の例は `autopilot.example.yaml` です。`consent.send_to_claude` が false のあいだは LLM を呼びません。

このクローンには `.autopilot/` もノートブックも `eval/runs` もありません。過去の通し実行の数字は `docs/RUN_REPORT_2026-11-29.md` と README にだけあります〔出典〕。

| 実行 | 条件 | 時間 | 呼び出し | 点 |
| --- | --- | --- | --- | --- |
| 実行 1 | PDF 2 本、22 チャンク、profile quick | 実働 約 31 分 | 413 | dev 総合 96.7%（区間 83.3–99.4%）、held-out 90.0%（66.0–97.7%）。recall@5 は dev 96.0% / held-out 92.3% |
| 実行 2 | 架空の Markdown、13 チャンク、問が少ない | 段ごとの秒数はレポートにある | 141 | dev 68.8%、held-out 40.0%。問が少なく区間が広い |
| quickstart のあと ask 1 問 | 架空の資料 | 21 秒 | 1〜数回 | 出典つきで答えるか、資料に無ければ断る |

実行 1 の段: S0 3 秒、S1 1 秒未満、S2 188 秒、S3 300 秒、S4 37 秒、S5 約 14 分、S6 236 秒、S7 87 秒（0 周）、S8 185 秒。準備（モデル取得）は 66 秒。macOS / Linux での通しは未確認、とレポートにある。今回も `claude` では回していません。

## 2. 約 6.1k star のリポジトリ

2026-11-29 に GitHub API で数えた star です〔実測〕。

| リポジトリ | star | 最終 push | ライセンス | メモ |
| --- | --- | --- | --- | --- |
| Marker-Inc-Korea/AutoRAG | **6085** | 2026-11-29 | Apache-2.0 | 約 6.1k はこのリポジトリ。中身は AutoRAG Agent（Node 24 以上）。古い RAG 自動調整は `legacy/` と `pip install AutoRAG`（0.3.27） |
| HKUDS/LightRAG | 40928 | 2026-11-29 | MIT | グラフ RAG |
| infiniflow/ragflow | 94891 | 2026-11-27 | Apache-2.0 | サーバ。Docker 前提 |
| microsoft/graphrag | 36779 | 2026-11-27 | MIT | グラフを LLM で作る |
| run-llama/llama_index | 53060 | 2026-11-26 | MIT | ライブラリ |
| deepset-ai/haystack | 27128 | 2026-11-27 | Apache-2.0 | ライブラリ |

## 3. 共通のベンチマーク

`eval/questions.example.jsonl` の 10 問（架空のひまわりポンプ）です。本文は `tests/fixtures` の PDF と同じ事実を Markdown に写し、紛らわしい短い架空文書を 6 つ足しました。公開データセットは置いていません（非商用や継承条件を製品に入れないため）。

採点はキーワードが全部入っているか、参照文との文字 F1、gold のファイル名と見出しが上位 5 件に揃っているか（recall-all@5）、MRR、断るべき 2 問で断ったか、です。LLM の採点役は使っていません。

**注意:** 最初の測定ではキーワード一致が 0.5 でした。そのあと、同じ 10 問を見ながら文の選び方と日本語のトークンを直しています。下の 1.0 は、その直しのあとです。held-out を隠したままの数字ではありません。

## 4. 比較（直しのあと）

答えの文は、どの行も AutoRAG2 の抜粋器です。Haystack と LlamaIndex は検索だけを替え、同じ抜粋器に渡しています。費用はすべて 0 です。

| 方式 | 索引（秒） | 1問の中央値（秒） | recall-all@5 | MRR | キーワード一致 | 文字 F1 | 断り | 備考 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AutoRAG2 見出し + ハイブリッド + 語の再順位 + 別名 | 0.261 | 0.0037 | 1.0 | 1.0 | 1.0 | 0.442 | 1.0 | 既定。28 チャンク |
| AutoRAG2 BM25 だけ | 0.001 | 0.0005 | 1.0 | 1.0 | 1.0 | 0.439 | 1.0 | モデル不要 |
| AutoRAG2 密ベクトルだけ | 0.293 | 0.0038 | 1.0 | 1.0 | 1.0 | 0.442 | 1.0 | |
| 再順位なし | 0.287 | 0.0038 | 1.0 | 0.938 | 1.0 | 0.442 | 1.0 | |
| 別名の追加なし | 0.294 | 0.0036 | 1.0 | 0.938 | 1.0 | 0.444 | 1.0 | |
| 固定長 480 字 | 0.160 | 0.0043 | 1.0 | 0.875 | 0.75 | 0.346 | 1.0 | 13 チャンク |
| ハッシュ埋め込み + BM25 | 0.003 | 0.0006 | 1.0 | 1.0 | 1.0 | 0.439 | 1.0 | 意味ベクトルではない |
| Haystack BM25（ファイル 1 本 = 1 文書、既定の分かち） | 0.228 | 0.0001 | 1.0 | 0.875 | 0.75 | 0.308 | 1.0 | 3.5.0 |
| LlamaIndex BM25（同上） | 0.671 | 0.0003 | 0.625 | 0.438 | 0.50 | 0.249 | 1.0 | core 0.14.26 |

モデルの読み込みは索引の秒数に入っていません。キャッシュがある状態で 1.67 秒、初回（取得を含む）は 3.10 秒〔実測〕。プロセスの最大 RSS は 1196MB（初回）と 1179MB（2 回目）〔実測〕。読み込み後の常駐はおよそ 820–850MB〔実測〕。

文字 F1 が 0.44 なのは、抜粋が参照の短文より長いからです。キーワードは入っています。

## 5. 動かなかったもの

| もの | 結果 |
| --- | --- |
| LightRAG 1.5.8 | インストール 13 秒〔実測〕。1 段落の索引で LLM を 2 回呼ぶ。ローカルの生成モデルは無く、有料 API も使っていない。空の抽出を返す関数ではエンティティ 0 件で、点は付けていない |
| GraphRAG 3.3.0（MIT） | インストール 19 秒〔実測〕。`init` は対話で、既定のチャットモデルとして gpt-4.1 を聞いて止まった。設定ファイルは作らず、索引は動いていない |
| AutoRAG 0.3.27 | `pip install --dry-run` の依存に Gradio、Streamlit、Chroma、LangChain、Transformers、Pinecone、Weaviate などが並ぶ。フルインストールはしていない。`--no-deps` では import が `llama_index.llms.bedrock` で止まった。点は無い |
| AutoRAG Agent（star 6085 の現行） | Node 24 以上が要る。この環境は Node 22.23.4。動かしていない |
| RAGFlow | Docker が無い。イメージも取っていない |

## 6. この Windows 機への推奨

**既定の AutoRAG2（見出しチャンク、日本語のトークン、BM25、任意で ONNX の密ベクトル、語の再順位、抜粋）を使う。**

理由:

- 同じ 10 問で、Haystack よりキーワード一致が高く（1.0 対 0.75）、LlamaIndex BM25 より recall と MRR が高い。
- LightRAG と GraphRAG と AutoRAG は、生成 API か巨大な依存が無いと最後まで採点できなかった。RAGFlow は Docker が要る。対象の PC には Docker も GPU も無い。
- この 10 問では BM25 だけでも点は同じだった。モデルは言い換え用で、点を上げたのは見出しチャンクと日本語のトークンと、見出しにコードがある文書を上げる再順位である。固定長は 0.75 まで落ちた。
- 密ベクトルを残すコストは、キャッシュ約 465MB と、読み込み時の最大 RSS 約 1.2GB〔実測〕。メモリ 15GB、空き約 11GB には収まる。スレッドは 4 のままにする。
- ニューラルな再順位（約 1.26GB）は入れない。

ディスクの見積もり:

| 項目 | 値 | ラベル |
| --- | --- | --- |
| Windows 用 wheel の合計（Python 3.13, win_amd64） | 37.1MB | 実測（圧縮サイズ） |
| 新しい venv に requirements を入れた大きさ | 206MB、5 秒 | 実測（Linux、pip のキャッシュは温かい。冷えた Windows の秒数は未測定） |
| 埋め込みのキャッシュ | 465MB | 実測 |
| 読み込み時の最大 RAM | 1196MB | 実測（Linux、スレッド 4）。Windows 機では未測定 |
| 読み込み後の常駐 | 約 850MB | 実測 |
| この 10 問の索引ファイルのベクトル部分 | 28 × 384 × 4 = 43008 バイト | 計算（次元は e5-small の 384） |

合計の目安は、パッケージ展開とモデルで 1GB を少し下回る程度です。Python 本体は含みません。11GB の空きに対して余裕はあります。PyTorch と 310M の再順位モデルを足すと、その余裕はかなり減ります。

## English summary

AutoRAG2 is the system to keep. On the 10-question fictional pump set, heading chunks plus a Japanese tokenizer plus BM25 scored keyword exact-match 1.0, recall-all@5 1.0, MRR 1.0, and refusal accuracy 1.0. The ONNX dense model tied that score and did not beat BM25 on this set. Haystack BM25 scored 0.75 exact-match. LlamaIndex BM25 scored 0.50 exact-match and 0.625 recall. LightRAG, GraphRAG, and the legacy AutoRAG package did not produce a scored run: they want a generator or a much larger install, and no paid API was used. RAGFlow was not started because Docker is absent. The ~6.1k-star repository is Marker-Inc-Korea/AutoRAG at 6085 stars.

Default install for the Windows PC: CPU ONNX runtime, 4 threads, no GPU package, no Docker. Measured peak RSS while loading the embedding model was 1.2 GB. The model cache was 465 MB. Compressed Windows wheels for the Python packages were 37.1 MB. A warm Linux virtualenv of those packages was 206 MB. Those RAM and disk figures were not re-measured on the Windows machine.
