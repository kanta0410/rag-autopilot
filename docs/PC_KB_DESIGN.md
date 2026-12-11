# PC_KB_DESIGN — PC を読むだけで、その人の KB を作る(設計・2026-12-08)

状態: 設計だけ。実装はまだ。数字は〔実測〕〔推定〕〔出典〕〔未測定〕を付ける。
当日: 2026-12-12(土)。相手の Windows PC で 2 時間以内。

## 0. 今回の正解(はい の条件 3つ)

1. 相手の PC のファイルは **1つも変わらない**(`ap pc-verify` で 変更 0 件 を本人に見せられる)。
2. 本人が下見を見て はい と言うまで、**LLM を 1回も呼ばない**。送る前に個人情報を伏せる。
3. 準備 15 分 + quick 約 25 分で、KB(カード・索引・芯の MD)ができ、`ap pc-ask` で出典つきの答えが返る。

## 1. 既存から借りるもの(作らないもの)

| 借りる元 | 借りるもの | 根拠 |
|---|---|---|
| rag-autopilot `llm_pool.py` | `claude -p` の層。`--tools ""`(道具なし)・`_API_KEY` を外す・枠切れの待ち・`calls.jsonl`(中身は書かない)・`--no-session-persistence` | コードで確認 |
| rag-autopilot `state.py`・`stages.py` | 段ごとの done ファイルと `resume` | 同上 |
| rag-autopilot `ask.py`・`ragkit`(BM25 trigram + ruri-v3-30m の RRF) | 質問に答える所はそのまま。`ap --root <作業フォルダ>` で向きを変えるだけ | `cli.py` に `--root` あり |
| rag-autopilot `loader.py` | PDF(pdfplumber)・md・txt の抜き出し、秘密らしい名前の除外 | 同上 |
| kb-locator `index.py` | `os.walk` + 除外 + SQLite(files / folders)+ FTS5 trigram | 28.8 万件で 802 秒〔実測・RESULTS.md〕 |
| KB の型(お手本の形だけ) | `profile`(芯)・カード 1枚 = 1 md・`now.md`・索引 | 形だけ。中身は写さない |
| KB 分析 2026-12-08 | 芯は丸ごと文脈へ・カード単位・定型欄を外す・機械の一覧は入れない | REPORT 8章 |
| exp5 | 検索は BM25 + 小さい埋め込みの RRF。BM25 単体との差は有意でない | 結論 1行 |
| exp8 | 狙って聞くと上がる(+5.2 点)。無作為は上がらない → `open-questions.md` を作る | 結論 1 |
| exp9 | 効いたのは「本人の文の見本 5 本」(1位の率 25% → 54%)→ `writing-voice.md` | 結論 2 |

足さないもの: 新しい依存(docx・pptx・xlsx は zip + XML なので標準ライブラリで読む)。新しい検索の仕組み。API キー。

違い 1つ: exp5 の標準は e5-small、既存の `ragkit` は ruri-v3-30m。差は有意でないので **既存のまま**使う(作り直さない)。

## 2. 流れ

```mermaid
flowchart TD
  S([始め: pc.ps1 start]) --> A{同意1: 手元で読むだけ<br>はい?}
  A -- いいえ --> X([終わり: 何もしない])
  A -- はい --> B[/範囲を選ぶ<br>既定5か所・足す・外す/]
  B --> C[P1 目録を作る<br>LLM なし・名前と大きさと日付だけ]
  C --> D[P2 候補を選ぶ<br>点数づけ・重複を外す]
  D --> E[P3 中身を抜き出す<br>txt md docx pdf pptx xlsx・手元]
  E --> F[P4 伏せる<br>電話 メール 住所 マイナンバー カード]
  F --> G[/P5 下見を見せる<br>件数・種類・送る字数・回数・分/]
  G --> H{同意2: Claude に送る<br>yaml を true + はい?}
  H -- いいえ --> B
  H -- はい --> I[P6 カード化<br>claude -p・道具なし]
  I --> J[P7 芯 MD・文の見本5本<br>索引・聞くことリスト]
  J --> K[P8 取り込み<br>カード単位・定型を外す]
  K --> L[P9 評価の問い<br>自動 + 本人の3問]
  L --> M{合格?<br>自動 80% 本人 4/5}
  M -- いいえ --> N[full で足す<br>か本人が直す] --> I
  M -- はい --> O[ap pc-ask で質問]
  O --> V[ap pc-verify<br>変更 0 件を見せる]
  V --> Z([終わり: 片づけ])
```

- LLM を呼ぶのは P6・P7・P9 と `pc-ask` だけ。P1〜P5 は 0 回。
- 「エージェントが探索する」の中身: **歩くのはコード、考えるのは道具なしの `claude -p`**。LLM にファイルの道具(Read・Bash)を渡さない。だから LLM は相手の PC に触れない。

## 3. 安全の決まり(最重要)

### 3.1 読むだけを、コードで強制する(5 重)

| # | 守り | やり方 | 確かめるテスト |
|---|---|---|---|
| 1 | 読む口は 1つ | `pc/safe_fs.py` だけが PC のファイルを触る。あるのは `walk`・`stat`・`open_ro`(`open(p, "rb")`)の 3つ | `test_pc_readonly.py::test_only_safe_fs_opens` |
| 2 | 書く口は 1つ | `pc/sink.py` の `Sink(root)` だけが書く。書く前に `resolve()` して、根(下の 2つ)の中かを確かめる。外なら例外。リンク・ジャンクションは追わない | `::test_sink_refuses_outside`(`..`・絶対パス・リンク) |
| 3 | 禁止の検査 | `pc/` の全ファイルを AST で調べる。`os.remove` `unlink` `rename` `replace` `rmdir` `utime` `chmod`・`shutil.*`・`Path.write_*` `touch` `unlink` `rename`・`"rb"` 以外の `open` は、`sink.py` の外にあれば落とす | `::test_no_write_calls_in_pc` |
| 4 | LLM に道具なし | `LLMPool.call`(`--tools ""`)だけを使う。`spawn_agent` は pc では使わない。子の作業フォルダは空の作業フォルダ | `::test_pc_never_spawns_agent` |
| 5 | 前後の証明 | 始めに範囲の全ファイルの(大きさ・更新日時・属性: 読み取り専用/隠し/システム/オフライン/クラウドだけ)を目録に入れる。終わりに `ap pc-verify` で比べ、変わった件数を出す | `::test_verify_detects_change`(わざと 1件変えて検出) |

書いてよい根は 2つだけ(始めに画面に出す):

| 根 | 中身 | 既定 |
|---|---|---|
| KB | できあがりの md | `<ドキュメント>\my-kb\`(選べば Google ドライブの同期フォルダの下 `my-kb\`) |
| 作業 | 目録の DB・抜き出した文(伏せた後)・検索の DB・状態 | `%LOCALAPPDATA%\pc-kb\<名前>\`(同期されない・`ap --root` の先) |

- リポジトリのフォルダには、相手のデータを 1字も書かない(持ち帰る物に混ざらないため)。
- 範囲を歩くとき、KB と 作業 とリポジトリは自分で外す(自分の出力を読まない)。
- 例外(この道具の外): Claude Code 本体が `~\.claude\` に設定を書く。`LLMPool` が役の指示書(資料の文は入らない)を一時ファイルに書いて消す。資料の文は標準入力で渡す。

### 3.2 読むときに、状態を変えない

- **クラウドだけにあるファイルは開かない。** 開くとダウンロードが起き、ディスクが変わる。`stat` の属性(`RECALL_ON_DATA_ACCESS` 0x400000・`OFFLINE` 0x1000)が立つものは、目録には入れ、中身は読まない。件数を下見に出す。本人が「読む」と言ったフォルダだけ読む(上限 500MB〔初期値〕)。
- Google ドライブの仮想ドライブ(ストリーミング)では、この属性が**立たない**〔実測 2026-12-11・1台の直下 56 件が全部 0x80 か 0x82〕。だから仮想ドライブ(ドライブ文字の直下の `マイドライブ` / `My Drive`)は既定で目録だけにする。読みたいフォルダは本人が `--add` で足す。
- Office の鍵ファイル(`~$*.docx`)と一時ファイル(`*.tmp`)は読まない。
- 抜き出しは 1ファイル 30 秒で打ち切る。zip(docx など)は展開後 50MB を超えたらやめる。

### 3.3 範囲

既定の 5か所(場所は Windows に聞く。ドキュメントが OneDrive の中に移されていても当たる):

| 場所 | 取り方 | 既定 |
|---|---|---|
| ドキュメント・デスクトップ・ダウンロード | `SHGetKnownFolderPath`(ctypes・標準) | 読む |
| OneDrive(個人) | 環境変数 `OneDriveConsumer` | 読む |
| Google ドライブ(マイドライブ) | 仮想ドライブの `マイドライブ` / `My Drive`、またはミラーのフォルダ | 仮想ドライブは目録だけ。ミラーのフォルダは手元にある物だけ読む |
| OneDrive(会社・学校) | `OneDriveCommercial` | **外す**(他人の資料。足すなら本人が選ぶ) |
| Google の共有ドライブ・共有アイテム | `共有ドライブ` `Shared drives` `.shortcut-targets-by-id` | **外す** |

- 重なり(ドキュメントが OneDrive の中)は 1回だけ歩く。
- 足す・外す: 画面で番号を選ぶ。または `pc-kb.yaml` の `scope.include` / `scope.exclude` にパスを書く。`ap pc-scan --add "D:\仕事" --drop "<ダウンロード>"` でも同じ。
- 断るもの: ほかの利用者のフォルダ(`C:\Users\<本人以外>`・`Users` の下の `Public`)・ドライブの根そのもの(`C:\`)・ネットワークの場所(`\\server\…`)。足そうとしても止める。

### 3.4 除外(名前だけで外す。開かない。数だけ出す)

| 種類 | フォルダ名 | ファイル名 |
|---|---|---|
| 鍵 | `.ssh` `.gnupg` `.aws` `.azure` `.kube` `.docker` `.secrets` `01-private` | `.env*` `*.pem` `*.key` `*.pfx` `*.p12` `*.ppk` `id_*` `*.keystore` `*.jks` `*credentials*` `*token*` `*.ovpn` `*.rdp` |
| パスワード管理 | `KeePass*` `1Password*` `Bitwarden*` `LastPass*` `.password-store` | `*.kdbx` `*.kdb` `*password*` `*passwd*` `*パスワード*` `*暗証*` `*recovery*code*` `wallet.dat` |
| ブラウザ | `User Data` `Mozilla` `Edge` `BraveSoftware` | `Cookies` `Login Data` `*.sqlite` `places.*` |
| メール | `Outlook ファイル` `Outlook Files` `Thunderbird` | `*.pst` `*.ost` `*.eml` `*.msg` `*.mbox` |
| システム・道具 | `AppData` `Application Data` `Local Settings` `$Recycle.Bin` `System Volume Information` `Windows` `Program Files*` `ProgramData` `.git` `node_modules` `.venv` `__pycache__` `.claude` | `desktop.ini` `Thumbs.db` `*.lnk` `~$*` `*.tmp` |

- 中身を読むのは、拡張子が `txt md docx pdf pptx xlsx` の物だけ(許可の一覧)。古い `doc xls ppt` と画像・動画は目録だけ。
- **要確認の束**(名前に `履歴書` `源泉` `確定申告` `給与` `通帳` `口座` `保険証` `診断` `パスポート` `免許` `マイナンバー` `契約書` `請求書` `見積`): 既定で送らない。下見に名前を出し、本人が選べば入れる。
- 中身の検査(伏せた後・送る前): 鍵の頭(`-----BEGIN`)・API キーらしい並び(`sk-` `AKIA` `ghp_` など)・「パスワード: 〜」がある物は、**ファイルごと外す**。

### 3.5 個人情報を伏せる(カード化の前。抜き出した直後)

伏せた文だけを作業フォルダに置く。伏せる前の文は、元のファイルにしか無い。

| 種類 | 正規表現(骨子) | 置き換え | 確かめ |
|---|---|---|---|
| メール | `[\w.+-]+@[\w-]+(\.[\w-]+)+` | `[メール]` | — |
| 電話 | `(?<!\d)(0\d{1,4}[-(( ]?\d{1,4}[-)) ]?\d{3,4}|\+81[- ]?\d{1,4}[- ]?\d{1,4}[- ]?\d{3,4})(?!\d)` | `[電話]` | 桁数 10〜11 |
| カード番号 | `(?<!\d)(?:\d[ -]?){13,16}(?!\d)` | `[カード番号]` | Luhn が合う物だけ |
| マイナンバー | `(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)` | `[マイナンバー]` | 検査数字が合う物。「個人番号」「マイナンバー」の近くは無条件 |
| 郵便番号 | `〒?\d{3}-\d{4}` | `[郵便番号]` | — |
| 住所 | `(北海道|東京都|(?:京都|大阪)府|.{2,3}県).{1,20}?[市区町村郡].{0,30}?\d+(?:[-−ー]\d+|丁目|番地?|号)+` | `[住所]` | — |
| 口座 | `(口座|普通|当座)\D{0,6}\d{6,8}` | `[口座]` | — |

- 順番: カード → マイナンバー → 電話(長い数字から先に)。全角の数字は先に半角にする。
- 弱い所(下見と同意の文に書く): **人の名前・会社名・生年月日は伏せられない。都道府県の無い住所は「市+区」「郡+町村」「東京 23 区」の形だけ伏せる(それ以外は残る)。** 伏せの当たり率は〔未測定〕。作りものの 50 例で 0.95 以上を合格にする(P04 のテスト)。
- 伏せた数を種類ごとに下見に出す。

### 3.6 送る前の下見と、本人の はい(同意は 2 回)

| 同意 | いつ | 中身 | やり方 |
|---|---|---|---|
| 1 | 目録の前 | 「この範囲を手元で読む。外には送らない」 | 画面で `はい` と打つ |
| 2 | LLM の前 | 下の下見を見て「Claude(Anthropic)に送る」 | 本人が `pc-kb.yaml` の `send_to_claude: false` を `true` に直す(今の決まりのまま)+ 画面で `はい` |

下見(`作業\preview.md`・画面にも出す・メモ帳で開く)に出すもの:

1. 読んだ範囲と、フォルダごとの件数(上位 20)。
2. 種類ごとの件数(txt / md / docx / pdf / pptx / xlsx)。
3. 送るファイルの数・**送る字数の合計**・`claude -p` の回数と分の見積もり(quick と full)。
4. 外した数(除外・要確認・クラウドだけ・読めない・短すぎ・重複)。要確認は名前の一覧。
5. 伏せた数(種類ごと)。
6. 送るファイルの一覧(`作業\send_list.txt`。本人が行を消せば外れる)。
7. 伏せた後の見本 3 か所(各 200 字)。

- 同意 2 は、送る一覧のハッシュに結びつける。一覧が変わったら、もう一度 はい を聞く。
- `--yes` は pc の同意には効かない(飛ばせない)。
- 使うアカウントは**その人のサブスク**。始めに `claude auth status` の結果を見せ、「あなたのアカウントですか」を聞く。案内役のアカウントでは動かさない。

### 3.7 何も持ち帰らない

- 出力は KB と 作業 の 2か所だけ。どちらも相手の PC(または相手のドライブ)。
- この道具に、送信・アップロード・push・計測の送り先のコードは無い(`tests/test_ap_repo_hygiene.py` に pc の分を足す)。
- リポジトリは相手の PC に写してから動かす(USB の上で動かさない)。USB には相手のデータを書かない。
- 改善のために欲しい数(時間・回数・件数)は `my-kb\_meta\run.json` にだけ出る(中身・パス・名前なし)。渡すかは本人が決める。
- 片づけは `ap pc-clean`(作業フォルダを消すかを聞く。消すのは本人の はい の後)。KB は消さない。

## 4. 時間と枠

前提: 範囲に 1 万ファイル・うち読める文書 3,000 件。同時 3 本。数字は全部〔推定〕。もとは「410 回・31 分・同時 3 本」〔実測・RUN_REPORT〕と「28.8 万件の目録 802 秒」「6,819 チャンクの埋め込み 830 秒 = 0.12 秒/件」〔実測・kb-locator〕。

| 段 | quick | 回数 | full | 回数 |
|---|---|---|---|---|
| P1 目録(1 万件) | 1〜2 分 | 0 | 同じ | 0 |
| P2 候補を選ぶ | 300 件 → 150 件 | 0 | 2,000 件 → 1,200 件 | 0 |
| P3・P4 抜き出しと伏せ(4 並列・PDF は頭 10 ページ) | 2〜4 分 | 0 | 10〜15 分 | 0 |
| P5 下見と同意 2 | 5 分(人) | 0 | 済み | 0 |
| P6 カード化(1 回 = 10 件まで・3 万字まで・sonnet) | 7〜10 分 | 20 | 55〜65 分 | 約 130 |
| P7 芯 5 + 見本 1 + 索引 1 + 聞くこと 1(full は話題のまとめ +15) | 4〜6 分 | 8 | 10 分 | 24 |
| P8 取り込み(埋め込み) | 1 分 | 0 | 3 分 | 0 |
| P9 評価(問い 1 + 答え n + 採点) | 2〜3 分(10 問) | 12 | 5 分(30 問) | 34 |
| 合計 | **約 25 分** | **約 41** | **約 90 分** | **約 190** |

- 1 ファイルの上限: quick 4,000 字(頭 3,000 + 尻 1,000)・full 6,000 字。
- quick で作ったカードは残る(元のハッシュで見分ける)。full は足りない分だけ作る。
- 止め方: `--max-calls`(初期値 quick 60・full 250)と `--max-minutes`。届いたら、きりの良い所で止まり、`--resume` で続き。
- **いちばんの不安は相手のプランの枠。** Pro だと full の 190 回は途中で枠切れになる見込み〔未確認〕。枠切れは `LLMPool` が待つ(5・15・30・60 分)。6 時間を超えたら保存して止まる。
- モデル: カードと芯は sonnet、答えと採点は haiku。opus は既定で使わない(プランで使えないことがある〔未確認〕)。

### 土曜の 2 時間の既定

| 分 | やること |
|---|---|
| 0〜15 | SETUP(Claude Code・ログイン・uv・道具) |
| 15〜25 | `pc.ps1 start` → 同意 1 → 範囲 → 目録 → 下見 → 同意 2 |
| 25〜50 | quick(約 41 回) |
| 50〜60 | `ap pc-ask` で 3 問。本人が 5 つの答えに ○× |
| 60〜110 | full を `--max-minutes 45` で(枠が許すぶんだけ)。その間に本人が `open-questions.md` に答える |
| 110〜120 | `ap pc-verify`(変更 0 件)→ 片づけ → ログアウトするかを決める |

quick だけで 0 の「正解」は満たす。full は足せたら足す。

## 5. KB の形

```
my-kb\
├─ README.md            使い方・作った日・読んだ範囲・消し方
├─ AGENTS.md            この KB を読む AI の決まり(core を先に・出典を付ける・無いことは断る)
├─ CLAUDE.md            "@AGENTS.md"
├─ index.md             索引: 話題 → カード(件数つき)
├─ core\                芯。いつも文脈に丸ごと入れる(合計 12,000 字まで)
│  ├─ who-i-am.md       人となり
│  ├─ work.md           仕事(役割・相手・進め方)
│  ├─ interests.md      関心
│  ├─ rules.md          決まり・好み(どう決めるか・やらないこと)
│  ├─ now.md            今(更新が 90 日以内のファイルから)
│  └─ writing-voice.md  本人の文の見本 5 本 + 文体の特徴 5 行
├─ cards\               1 枚 = 1 md。`<元の更新日 8桁>-<連番4桁> <題>.md`
├─ maps\
│  ├─ folders.md        どこに何があるか(目録から。フォルダ上位 50)
│  ├─ timeline.md       年月ごとの出来事(カードの日付から機械で)
│  └─ open-questions.md 本人に聞くこと 10 問(KB に無い所を狙う)
├─ eval\
│  ├─ questions.jsonl   評価の問い(自動 + 本人の 3 問)
│  └─ REPORT.md         当たり率・出典の率・断った率・本人の ○×
└─ _meta\
   ├─ manifest.jsonl    カード ↔ 元のパス・ハッシュ・更新日(中身なし)
   ├─ scan_report.md    読んだ数・外した数・伏せた数
   └─ run.json          時間・回数・件数だけ
```

### カードのテンプレ(定型は頭に寄せる。検索に入れるのは本文だけ)

```markdown
---
id: c-0123
type: card
title: 題(30 字まで)
source: <元のファイルのパス>
source_kind: docx
source_mtime: 2026-04-12
topic: [仕事/営業]
kind: fact            # fact | experience | preference | decision | plan | reference
by_me: yes            # yes | no | unknown(本人が書いたか)
confidence: mid       # high | mid | low
created: 2026-12-12
---
# 題

## 要点
- 3〜5 行。事実だけ。数字と日付を残す。

## 本人について分かること
- 1〜3 行。「〜と書いてある」の形。無ければ「なし」。

## 根拠
> 元の文の引用 1〜2 か所(各 80 字まで・伏せた後)
```

- 1 ファイル → 1 枚が基本。長い物は 2 枚まで。中身が無い物(様式だけ・表だけ)は「カードにしない」と返させる。
- 取り込みのときは、頭の定型を外した写しを作業フォルダに作り、そこから取り込む(`ragkit` は変えない)。1 枚 = 1 チャンクになるように上限を 2,000 字にする。
- `by_me` の決め方(LLM なし): docx・pptx・xlsx の `docProps/core.xml` の作成者が、その PC でいちばん多い作成者と同じなら yes。ダウンロードの PDF は no。md・txt でドキュメントかデスクトップにある物は unknown から始め、カード化のときに LLM が直す。

### 芯 MD の作り方

- 材料: 全カードの「本人について分かること」+ `kind` が preference・decision・experience のカード(効き目が高い順〔KB 分析〕)。full では話題ごとのまとめを 1 段はさむ。
- 決まり: **1 文ごとに出典のカード番号 `[c-0123]` を付ける。** 出典の無い文は書かない。分からないことは `open-questions.md` へ回す。
- 機械の検査: 出典の番号が実在する・出典つきの文が 9 割以上。落ちたら 1 回だけ作り直す。
- `now.md`: 更新が 90 日以内のカードだけから。日付を書く。

### 本人の文の見本 5 本(exp9)

- 候補: `by_me: yes` で、箇条書きでない地の文が 200〜600 字あるもの。
- 選び方: LLM が種類の違う 5 本を選ぶ(連絡の下書き・報告・メモ・計画・振り返り)。**直さずそのまま**抜く(伏せ字だけ)。
- `writing-voice.md` = 見本 5 本 + 特徴 5 行(文の長さ・語尾・よく使う言葉)。芯なので、答えるときはいつも入る。
- 候補が 5 本に足りないとき: ある分だけ入れ、`open-questions.md` に「自分で書いた文を 5 本貼ってください」と書く。

### 索引と質問

- `index.md`: 話題(LLM が 8〜15 個に決める)→ カードへのリンク。話題の件数は機械で数える。
- `pc-ask`: 既存の `ask`。芯は `domain.yaml` の `system_prompt_extra` に入れる。カードは BM25 + 埋め込みの RRF。答えにカード番号と元のパスを付ける。KB に無いことは断る。
- `my-kb\` で `claude` を開いても使える(`AGENTS.md` が道案内)。

## 6. 改造の差分

### 新しいコマンド

| コマンド | 中身 | LLM |
|---|---|---|
| `ap pc-scan [--add P] [--drop P] [--out D]` | 同意 1 → 範囲 → 目録 → 候補 → 抜き出し → 伏せ → 下見 | 0 |
| `ap pc-build [--profile quick\|full] [--resume] [--max-calls N] [--max-minutes M]` | 同意 2 を確かめる → カード → 芯 → 取り込み → 評価 | あり |
| `ap pc-ask ["質問"]` | 既存の ask を、作業フォルダに向けて呼ぶ | あり |
| `ap pc-verify` | 始めの目録と今を比べる。変更の件数と一覧 | 0 |
| `ap pc-clean` | 作業フォルダの場所と大きさを出し、消すかを聞く | 0 |
| `scripts\pc_setup.ps1` | uv で Python 3.12 と `.venv`・依存・埋め込みモデル | 0 |
| `scripts\pc.ps1 start` | 準備の確かめ → `pc-scan` → `pc-build --profile quick` → `pc-ask` を順に | — |

### 新しいモジュール(`src/autopilot/pc/`)

| ファイル | 役目 | もと |
|---|---|---|
| `safe_fs.py` | 読む口(walk・stat・open_ro・長いパス・クラウドだけの見分け) | 新規 |
| `sink.py` | 書く口(根の外を断る・名前を Windows 用に直す) | 新規 |
| `known_folders.py` | ドキュメントなどの場所・OneDrive・Google ドライブを探す | 新規 |
| `rules.py` | 除外・要確認・許可の拡張子 | `loader.is_denied` を広げる |
| `catalog.py` | 目録の SQLite(files・folders)と前後の比べ | kb-locator `index.py` |
| `select.py` | 候補の点数づけ・重複外し・フォルダごとの枠 | 新規 |
| `extract_office.py` | docx・pptx・xlsx を zip + XML で読む。作成者も取る | 新規(標準だけ) |
| `redact.py` | 3.5 の伏せ + 3.4 の中身の検査 | 新規 |
| `preview.py`・`consent.py` | 下見・同意 1 と 2・一覧のハッシュ | `preflight.py` の見積もり |
| `cards.py` | 束ねて `LLMPool.call_json` → カード | `analyze.py` の呼び方 |
| `synth.py`・`voice.py` | 芯・索引・聞くこと・文の見本 | 新規 |
| `kbwrite.py` | md の書き出し・`manifest.jsonl`・`timeline.md` | 新規 |
| `evalq.py` | 評価の問いと採点・`REPORT.md` | `qgen.py`・`eval/judge.py` |
| `pipeline_pc.py`・`cli_pc.py` | 段 P0〜P9・done・resume・コマンドの登録 | `stages.py`・`cli.py` |
| `prompts/pc_card.md` ほか 5 本 | 役の指示書 | 新規 |

変える既存ファイルは 3つだけ: `cli.py`(コマンドの登録)・`config.py`(役 `pc_card` `pc_core` `pc_voice` `pc_index` `pc_questions`)・`autopilot.example.yaml`。`ragkit/rag.py` は変えない。

候補の点(初期値): 更新が新しい(1 年以内 +3・3 年以内 +1)/ 種類(docx・pptx・md・txt +2・xlsx +1・pdf 0)/ 場所(ドキュメント・デスクトップ +2・ダウンロード −1)/ 大きさ(1KB 未満と 20MB 超は外す)/ 名前の版ちがい(`(1)` `_v2` `コピー` は新しい 1 つだけ)/ 中身が同じ(ハッシュ)は 1 つ。1 つのフォルダが全体の 2 割を超えないように枠をかける。

### テスト(全部 `claude` を呼ばない。`FakeLLMPool`・`RAGKIT_EMBEDDER=hash`)

| テスト | 確かめること |
|---|---|
| `test_pc_readonly.py` | 3.1 の 5 つ。通しの後、作りものの家(`tests/fixtures/pc_home`)の全ファイルの ハッシュ・更新日時・件数が 1つも変わらない |
| `test_pc_exclude.py` | `.ssh\id_rsa`・`.env`・`passwords.xlsx`・`Outlook ファイル\a.pst`・`AppData\…`・`User Data\…`・ほかの利用者のフォルダが、目録の中身読み・送る一覧・カードのどこにも出ない。開かれてもいない(`open_ro` の記録で確かめる) |
| `test_pc_sink.py` | KB と 作業 の外には 1 バイトも書かない(通しの前後で、作りものの家と一時の親フォルダを丸ごと比べる) |
| `test_pc_redact.py` | 作りもの 50 例で伏せ 0.95 以上。Luhn の合うカードは 100%。伏せる前の文が作業フォルダに無い |
| `test_pc_consent.py` | `send_to_claude: false` なら LLM 0 回。`true` でも はい が無ければ 0 回。一覧が変われば聞き直す。`--yes` は効かない |
| `test_pc_paths_windows.py` | `デスクトップ 資料\見積 (最終).docx`・全角の空白・260 字を超えるパス・題に `\/:*?"<>|` が入ったカード名 |
| `test_pc_cloud.py` | クラウドだけの印の物は開かない(属性を偽って確かめる) |
| `test_pc_e2e.py` | 偽の LLM で scan → build → ask。途中で落として `--resume`。`--max-calls` で止まる |
| `test_scripts.py`(足す) | `pc.ps1`・`pc_setup.ps1` が Windows PowerShell 5.1 で構文が通る・BOM つき |

### Windows の前提

- 相手の PC は Windows PowerShell 5.1 と考える(pwsh 7 は無い)。`.ps1` は BOM つき UTF-8。
- zip で受け取ると実行が止められる。呼ぶときは `powershell -ExecutionPolicy Bypass -File …`(その 1 回だけ)。
- Python は入っていない前提。uv が 3.12 を入れる。git は要らない(pc では改善サイクルを使わない)。
- リポジトリは浅い所(`C:\work\rag-autopilot`)。既存の 90 字の決まりのまま。
- パスは `pathlib`。コマンドの文字列を自分で組まない。日本語と空白は引数でそのまま渡す。
- ディスク: `.venv`(CPU 版 torch)+ モデル + Python で 約 1.5GB〔推定〕。空き 4GB を下回れば始めに止める。

## 7. 実装の作業表

決まり: 1 つ 30 分以内。子は自分の持ち場のファイルだけ触る。合格のテストは親が先に名前を決め、子は変えない。本物の `claude` は P14 まで呼ばない。

```mermaid
flowchart LR
  W0[波0: P00 土台] --> W1[波1: P01〜P06 並列6本]
  W1 --> W2[波2: P07〜P11 並列5本]
  W2 --> W3[波3: P12 → P13 直列]
  W3 --> W4[波4: P14 本番の下げいこ / P15 監査 並列]
```

| 波 | 番号 | 中身(持ち場) | 役 | 合格のテスト |
|---|---|---|---|---|
| 0 | P00 | `pc/__init__.py`・`safe_fs.py`・`sink.py`・作りものの家を作る `tests/fixtures/make_pc_home.py`(日本語・空白・秘密らしい名前・長いパス入り)・禁止の検査 | Sonnet | `test_pc_readonly.py` の 1〜3・`test_pc_sink.py` |
| 1 | P01 | `known_folders.py`・`rules.py` | Sonnet | `test_pc_exclude.py` の名前の部・ほかの利用者と `C:\` を断る |
| 1 | P02 | `catalog.py`(build・verify) | Sonnet | 1 万件の作りもので 60 秒以内・`test_verify_detects_change` |
| 1 | P03 | `extract_office.py` | Sonnet | docx・pptx・xlsx の作りもの各 3 つで文が取れる・50MB で止まる・作成者が取れる |
| 1 | P04 | `redact.py` | Sonnet | `test_pc_redact.py` |
| 1 | P05 | `kbwrite.py`(カードの md・名前直し・`manifest`・`timeline`・`README`/`AGENTS` のひな形) | Haiku | `test_pc_paths_windows.py` のカード名の部・頭の定型を外した写しが作れる |
| 1 | P06 | `scripts\pc_setup.ps1`・`scripts\pc.ps1` | Sonnet | `test_scripts.py` の足した分・uv が無いときの文言 |
| 2 | P07 | `select.py` + 抜き出しの段(P02・P03・P04 を使う・4 並列・30 秒で打ち切り) | Sonnet | 点の順・重複外し・フォルダの枠・`test_pc_cloud.py` |
| 2 | P08 | `preview.py`・`consent.py` | Sonnet | `test_pc_consent.py`・下見に 7 項目が出る |
| 2 | P09 | `cards.py`・`prompts/pc_card.md` | Sonnet | 偽の LLM で 25 件 → 3 回に束ねる・JSON が壊れたら 1 回やり直し・「カードにしない」を通す |
| 2 | P10 | `synth.py`・`voice.py`・指示書 4 本 | Sonnet | 出典の無い文を落とす・見本が 5 本・足りないとき聞くことに回る・芯が 12,000 字以内 |
| 2 | P11 | `evalq.py`・`pc-ask` のつなぎ(`--root`・`system_prompt_extra`・1 枚 = 1 チャンク) | Sonnet | 偽の LLM で 10 問 → `REPORT.md`・芯が指示に入る・出典にカード番号 |
| 3 | P12 | `pipeline_pc.py`・`cli_pc.py`・`cli.py`・`config.py`・`autopilot.example.yaml`・`pc-clean` | Sonnet | `ap pc-scan --help` ほか 5 つが出る・既存のテストが全部通る |
| 3 | P13 | `test_pc_e2e.py`・`test_ap_repo_hygiene.py` の足し | Sonnet | 通し・resume・`--max-calls`・全テスト緑 |
| 4 | P14 | 下げいこ(人が言ってから)。(a) 手元の PC に新しい Windows の利用者を作り、SETUP を頭から計る (b) 200 件の見本フォルダで quick を本物で 1 回 (c) Google ドライブの属性を確かめる | 指揮 | 準備 15 分以内・quick の回数と分の〔実測〕・`pc-verify` 0 件。結果を `docs\PC_KB_RUN_REPORT.md` に |
| 4 | P15 | 監査(弁護役と論破役)。安全の 3.1〜3.7 を、コードとテストで突く | Opus + 外の論破役(コードだけ渡す。資料は渡さない) | 指摘を手元で確かめ、直すか「直さない理由」を書く |

並べ方: 波 1 は 6 本同時(互いを import しない。契約は P00 の `safe_fs`・`sink` だけ)。波 2 は 5 本同時。波 3 は 1 本ずつ。合計 16 本・直列の長さは 5 段 = 約 2.5 時間〔推定〕。

## 8. 弱い所・やっていないこと

- 時間と回数は全部〔推定〕。P14 で計るまで、当日の約束に使わない。
- 相手のプランの枠は分からない。Pro なら quick まで、を既定の約束にする。
- 伏せは正規表現だけ。名前は残る。同意の文に書く。
- スキャンした PDF(画像)・古い doc/xls/ppt・手書きは読めない。数だけ出す。
- カードの正しさは自動の問いでしか見ていない。本人の ○× 5 問が唯一の人の目。
- 会社の PC・会社の資料は、相手の会社の決まりが先。道具では判定できない(SETUP の頭で聞く)。

## 9. 決めてほしいこと

| # | 問い | 勧め | 優先 |
|---|---|---|---|
| 1 | リポジトリの渡し方。private なので相手は自分で落とせない。zip を USB で渡す / 共同作業者に招く | zip を USB(渡すのは道具だけ) | 1 今日・2 分 |
| 2 | 相手のプランを先に聞く(Pro か Max か)。無料プランでは Claude Code は動かない〔出典: 公式〕 | 聞く。Pro なら quick だけを約束 | 1 今日・2 分 |
| 3 | 同意 2 のやり方。yaml を本人が直す + はい(今の決まりのまま)/ はい だけ | 両方(20 秒で済む) | 2 今週・1 分 |

## 直した理由(実装のとき)

- 2026-12-08 3.3: 公開フォルダを `Users` の下の `Public` と書き直した。`C:\` + `Users\` + 名前 の字面が `tests/test_ap_repo_hygiene.py`(利用者のパスの見張り)に当たるため。中身は同じ。
- 2026-12-08 6章「候補の点」: 小さすぎて外す下限を 1KB → 200 バイトにした(`select.MIN_SIZE`)。1KB だと短いメモ(数百字の md・txt)が全部落ちるため。50 字未満は抜き出しの段で「短すぎ」として外す。
- 2026-12-08 P09: カード化のプロンプトに元のパスを入れず、ファイル名だけを送る。パスのフォルダ名に利用者名が入るため。カードの `source` は手元で付ける。
- 2026-12-08 P15 監査の直し: (1) 作業フォルダと KB は、無い・空・印(`.pc-kb-work`・`.pc-kb`)のあるフォルダだけにする。ホーム・ドキュメントそのものも断る(既存のフォルダを上書き・`pc-clean` で消さないため)(2) `pc-kb.yaml` で上書きできるのは `models` だけ(`drop_env_*` を変えて送り先や API キーを変えられないため)(3) 子の `claude` の作業フォルダと指示書の一時ファイルを作業フォルダの中に置く(`LLMPool(tmp_dir=)` を足した。既存の動きは変わらない)(4) 同意 2 のハッシュに `texts.jsonl`(中身)を含める (5) `--add` のパスは resolve して、全部の段に除外の名前を当てる (6) カード化に送るファイル名も伏せる (7) AST の見張りに、別名の import・送信の部品・書く形の `.open()` を足した。役の表(`llm_pool.DEFAULT_ROLE_MODELS`)にも pc の役を足した(既存のテストが example と同じことを求めるため)。
