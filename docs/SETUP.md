# SETUP — あなたの PC で、あなたの KB を作る(Windows・約 15 分)

この手順は、PC の持ち主(あなた)が自分で進めます。案内役は横で見るだけです。
同意の入力とログインは、必ずあなたがします。

## 始める前に(3つ確かめる)

1. **あなたの Claude の有料プランが要ります**(Pro・Max など)。無料プランでは Claude Code は動きません。案内役のアカウントは使いません。
2. **会社や学校の PC・資料なら、先にそこの決まりを確かめてください。** 許可が無ければ、今日はやりません。
3. 電源・Wi-Fi・ディスクの空き 5GB。Windows 10(1809 以降)か 11。メモリ 4GB 以上。

## この道具がすること・しないこと

| すること | しないこと |
|---|---|
| ドキュメント・デスクトップ・ダウンロード・OneDrive・Google ドライブを**読むだけ** | ファイルを変える・動かす・消す |
| 名前と大きさの目録を作る(PC の中だけ) | 鍵・パスワード・ブラウザ・メール・AppData・ほかの人のフォルダを開く |
| 選んだ文書の文を、伏せ字にしてから Claude(Anthropic)に送る | あなたが はい と言う前に送る |
| KB を `ドキュメント\my-kb\` に作る | 案内役の PC・USB・クラウドに持ち出す |

知っておくこと:
- 送る前に、電話・メール・住所・マイナンバー・カード番号は伏せます。**人の名前と会社名は伏せられません。**
- 送り先は、あなたのアカウントの Claude です。あなたの利用枠が減ります。請求は増えません。
- いつでも `Ctrl + C` で止められます。続きからやり直せます。

## 1. PowerShell を開く(1 分)

スタートを押し、`powershell` と打ち、「Windows PowerShell」を開きます。管理者でなくてよいです。
左に `PS C:\Users\…>` と出ていれば合っています。

## 2. Claude Code を入れる(2 分)

```powershell
irm https://claude.ai/install.ps1 | iex
```

入れている間、進み具合は出ません。終わったら **PowerShell を閉じて、開き直します**。

```powershell
claude --version
```

`2.x.x (Claude Code)` のように番号が出れば成功です。
「認識されません」と出たら、もう一度 PowerShell を開き直します。それでもだめなら、次を試します。

```powershell
winget install Anthropic.ClaudeCode
```

Git for Windows は要りません(無くても動きます)。

## 3. あなたのアカウントでログインする(2 分)

```powershell
claude
```

1. 画面の色などを聞かれたら Enter で進みます。
2. ログインの方法は「Claude のアカウント(サブスク)」を選びます。
3. ブラウザが開きます。**あなたの** Claude のアカウントで入り、許可します。
4. PowerShell に戻り、`/exit` と打って閉じます。

確かめます。あなたのメールアドレスが出れば合っています。

```powershell
claude auth status
```

## 4. uv を入れる(1 分)

Python を用意する道具です。Python が入っていなくても大丈夫です。

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

終わったら **PowerShell を閉じて、開き直します**。

```powershell
uv --version
```

番号が出れば成功です。だめなら `winget install --id=astral-sh.uv -e` を試します。

## 5. 道具を置く(2 分)

案内役から受け取った zip を、次の場所に展開します(右クリック →「すべて展開」)。

```
C:\work\rag-autopilot
```

- 浅い場所に置きます(深いと失敗します)。
- 中に `scripts` フォルダが見えれば合っています(`C:\work\rag-autopilot\scripts`)。
- USB の上では動かしません。必ず PC に写します。

招待されている人は、zip の代わりに `git clone` でも同じです。

## 6. 準備する(5〜8 分・回線による)

```powershell
powershell -ExecutionPolicy Bypass -File C:\work\rag-autopilot\scripts\pc_setup.ps1
```

Python 3.12・部品・検索用の小さなモデル(約 130MB)を入れます。最後に `できました` と出ます。
ここまでで、あなたのファイルは 1つも読んでいません。

## 7. 始める(1 コマンド)

```powershell
powershell -ExecutionPolicy Bypass -File C:\work\rag-autopilot\scripts\pc.ps1 start
```

順に聞かれます。

| 順 | 聞かれること | あなたがすること |
|---|---|---|
| 1 | このアカウントはあなたのものですか | 合っていれば `はい` |
| 2 | この範囲を PC の中で読みます(まだ送りません) | 範囲を見て、足す・外す。よければ `はい` |
| 3 | KB の置き場 | Enter で `ドキュメント\my-kb`。Google ドライブに置くなら、そのパスを入れる |
| 4 | 下見(メモ帳が開きます) | 件数・送る字数・外した物・伏せた数・送る一覧を読む。送りたくない行は、一覧から消して保存 |
| 5 | Claude に送ってよいですか | 設定ファイルの `send_to_claude: false` を `true` に直して保存し、画面で `はい` |

そのあと約 25 分で KB ができます(速い設定。文書 150 件まで)。途中の様子は画面に出ます。

**Google ドライブ(G: などのドライブ)は、ファイルの名前の一覧だけを作り、中身は読みません。** 開くとダウンロードが起きるためです。中身も読んでほしいフォルダは、下の `--add` で選んでください(例: `--add "G:\マイドライブ\仕事"`)。

範囲をあとから変えるとき:

```powershell
powershell -ExecutionPolicy Bypass -File C:\work\rag-autopilot\scripts\ap.ps1 pc-scan --add "D:\仕事" --drop "C:\Users\あなた\Downloads"
```

## 8. 質問する

```powershell
powershell -ExecutionPolicy Bypass -File C:\work\rag-autopilot\scripts\ap.ps1 pc-ask "去年いちばん時間を使った仕事は?"
powershell -ExecutionPolicy Bypass -File C:\work\rag-autopilot\scripts\ap.ps1 pc-ask
```

2 行目は続けて聞く形です(空行で終わり)。答えには、カードの番号と元のファイルの場所が付きます。KB に無いことは「分かりません」と答えます。

できた物:

| 物 | 場所 |
|---|---|
| あなたの芯(人となり・仕事・関心・決まり・今・文の見本) | `ドキュメント\my-kb\core\` |
| カード(1 枚 = 1 つの文書の要点) | `ドキュメント\my-kb\cards\` |
| 索引 | `ドキュメント\my-kb\index.md` |
| あなたに聞きたいこと 10 問(答えると KB が良くなります) | `ドキュメント\my-kb\maps\open-questions.md` |
| 読んだ数・外した数・伏せた数 | `ドキュメント\my-kb\_meta\scan_report.md` |

間違いを見つけたら、その md をメモ帳で直してかまいません。あなたの物です。

## 9. もっと作り込む(任意・約 90 分)

```powershell
powershell -ExecutionPolicy Bypass -File C:\work\rag-autopilot\scripts\ap.ps1 pc-build --profile full --max-minutes 45
```

- 文書 1,200 件まで読みます。利用枠をたくさん使います。
- 枠が切れたら自動で待ちます。止めたあとは、同じコマンドに `--resume` を付ければ続きから進みます。

## 10. ファイルが変わっていないことを確かめる

```powershell
powershell -ExecutionPolicy Bypass -File C:\work\rag-autopilot\scripts\ap.ps1 pc-verify
```

`変更 0 件` と出れば、この道具はあなたのファイルを変えていません。
(作業の間にあなたが自分で直したファイルは、ここに出ます。)

## 11. 片づけ(あなたが決める)

| 何を | 残すと | 消すなら |
|---|---|---|
| KB(`ドキュメント\my-kb`) | これが成果物。残します | — |
| 作業フォルダ(目録・検索用の DB) | `pc-ask` を使い続けるなら残す | `…\scripts\ap.ps1 pc-clean`(場所と大きさを見せて、消すかを聞きます) |
| 道具(`C:\work\rag-autopilot`) | あとで作り直す・質問するなら残す | 先に `pc-clean`。そのあとフォルダをごみ箱へ |
| Claude Code のログイン | 自分で使うなら残す | `claude auth logout` |
| Claude Code 本体 | 自分で使うなら残す | 下の「全部消す」 |
| uv | ほかで使わないなら消してよい | 下の「全部消す」 |

共用の PC なら、少なくとも `claude auth logout` をしてください。

全部消す(元に戻す)とき。上から順に、あなたが自分で打ちます。

```powershell
claude auth logout
Remove-Item -Path "$env:USERPROFILE\.local\bin\claude.exe" -Force
Remove-Item -Path "$env:USERPROFILE\.local\share\claude" -Recurse -Force
Remove-Item -Path "$env:USERPROFILE\.claude" -Recurse -Force
Remove-Item -Path "$env:USERPROFILE\.claude.json" -Force
uv cache clean
Remove-Item -Path "$env:USERPROFILE\.local\bin\uv.exe","$env:USERPROFILE\.local\bin\uvx.exe","$env:USERPROFILE\.local\bin\uvw.exe" -Force
```

- 4〜5 行目は Claude Code の設定と履歴も消します。前から Claude Code を使っていた人は打ちません。
- winget で入れた人は、2〜3 行目の代わりに `winget uninstall Anthropic.ClaudeCode`。
- uv が入れた Python も消すなら、`uv cache clean` の前に `uv python dir` で場所を見て、そのフォルダをごみ箱へ。

## うまくいかないとき

| 出た文 | すること |
|---|---|
| `claude` が認識されません | PowerShell を開き直す。だめなら `winget install Anthropic.ClaudeCode` |
| `irm` が認識されません | 開いたのが「コマンド プロンプト」です。「Windows PowerShell」を開く |
| このシステムではスクリプトの実行が無効 | コマンドの頭の `powershell -ExecutionPolicy Bypass -File` が抜けています |
| フォルダのパスが長すぎます | 道具を `C:\work\rag-autopilot` に置き直す |
| 利用枠が切れました | 待てば自動で続きます。今日はここまでにして、あとで `--resume` でもよい |
| 別の ap が動いています | 前の窓がまだ動いています。そちらを待つか、`Ctrl + C` で止める |

## 出典(2026-12-08 に確かめた)

- Claude Code の入れ方・要るもの・消し方: https://code.claude.com/docs/en/setup
- uv の入れ方・消し方: https://docs.astral.sh/uv/getting-started/installation/
