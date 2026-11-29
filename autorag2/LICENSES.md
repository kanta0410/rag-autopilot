# 依存のライセンス / Dependency licenses

このフォルダはリポジトリ本体の `LICENSE` の下にあります（再配布・再販売はできません）。ここにある表は、AutoRAG2 が実行時に使うソフトとモデルのライセンスです。販売を考えるときは、非商用（Non-commercial, CC-BY-NC など）と、AGPL / GPL / SSPL を既定の経路に入れていません。

確認日: 2026-11-29。インストールした環境のパッケージメタデータと、モデルカードの `license` 欄を見ました。

## 既定で入るパッケージ

| パッケージ | 役割 | ライセンス | 備考 |
| --- | --- | --- | --- |
| numpy | ベクトル | BSD-3-Clause（同梱部品に 0BSD, MIT, Zlib, CC0-1.0） | |
| PyYAML | 設定 | MIT | |
| onnxruntime | CPU で埋め込みを計算 | MIT | `onnxruntime-gpu` は入れない |
| tokenizers | トークナイザ | Apache-2.0 | 分類子が Apache。作者の連絡先はここに写さない |
| huggingface_hub | モデルの取得 | Apache-2.0 | 公開モデルだけ。トークンは渡さない |
| filelock | hub が使う | MIT | 間接 |
| fsspec | hub が使う | BSD-3-Clause | 間接 |
| hf-xet | hub が使う | Apache-2.0 | 間接 |
| httpx2 / httpcore2 | hub が使う | BSD-3-Clause | 間接 |
| anyio, h11, idna, click, truststore | hub が使う | MIT または BSD-3-Clause | 間接 |
| packaging | 版の判定 | Apache-2.0 OR BSD-2-Clause | 間接 |
| protobuf | onnxruntime が使う | BSD-3-Clause | 間接 |
| flatbuffers | onnxruntime が使う | Apache-2.0 | 間接 |
| tqdm | 進捗 | MPL-2.0 AND MIT | 弱いコピーレフト。ファイルを改変して配るときだけ MPL の公開が要る。このリポジトリは tqdm を改変していない。非商用ではない |
| typing_extensions | 型 | PSF-2.0 | 間接 |
| pytest | テストだけ | MIT | `requirements-dev.txt` |

非商用ライセンスのパッケージは、この表の中にありません。

## 既定のモデル

| モデル | ファイル | ライセンス | 大きさ（取得したバイト） |
| --- | --- | --- | --- |
| intfloat/multilingual-e5-small | `onnx/model.onnx` | MIT | モデルカードは MIT。キャッシュ全体は 465MB〔実測〕 |

量子化版（別リポジトリの ONNX、約 118MB）は、モデルカードの license 欄が空だったので既定にしていません。売る前にライセンスが読めない重みは置かない、という判断です。

## 入れなかったもの（販売とディスクのため）

| もの | ライセンス | なぜ既定にしないか |
| --- | --- | --- |
| cl-nagoya/ruri-v3-30m | Apache-2.0 | 日本語には向く。実行には PyTorch が要る。Windows 用 CPU ホイール単体で約 116MB（Content-Length〔実測〕）。今回の小さなベンチマークでは BM25 と同じ点だった |
| cl-nagoya/ruri-v3-reranker-310m | Apache-2.0 | 重みが約 1.26GB。空き約 11GB の既定には大きい。再順位は語の重なり（追加 0 バイト） |
| PyTorch 本体 | BSD-3-Clause | 既定の経路では入れない |
| CC-BY-NC や RAIL の非商用モデル | 非商用 | 販売し得る製品の既定にしない。この実験では取得していない |

比較のために別環境へ入れた Haystack（Apache-2.0）、LlamaIndex（MIT）、LightRAG（MIT）、GraphRAG（MIT）、AutoRAG（Apache-2.0）は、AutoRAG2 の `requirements.txt` には入っていません。
