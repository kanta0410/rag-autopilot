# AUTO_PC_SETUP — 社長の Windows PC を1日で「AI で自分でアプリを作れる環境」にする

状態: 2026-12-11 に作った。通しで回したのは作った人の PC の dry-run だけ。時間は〔推定〕(未測定)。

## 0. 何をするか(1行)

道具を入れ(winget)、アカウントを作り(Claude in Chrome の台本・押す直前で本人)、キーは本人が入れ、最後に Claude Code で小さなアプリを1つ作って GitHub に置く。

## 1. RAG と同じ枠で回す

| 枠 | RAG(`ap run`) | Auto PC Setup |
|---|---|---|
| 段 | S0〜S8(`stages.py`) | T0〜T5(`catalog.json` の stages) |
| 点検 | `preflight.py`(S0) | `scripts\pc_ai_doctor.ps1`(T0・T4) |
| dry-run が既定 | `ap plan` | doctor は既定で何も変えない |
| 同意の後だけ動く | `consent.send_to_claude` | `-Apply` + 計画を見て「はい」/ 登録は本人が押す |
| 続きから | `ap resume`(done ファイル) | もう一度回すと、入ったものは [ある] で飛ばす。結果は `%LOCALAPPDATA%\auto-pc-setup\state.json` |
| データと手順を分ける | `autopilot.yaml`・`domain/*.yaml` | `src\autopilot\pcsetup\catalog.json`(入れるもの・登録するもの・止める所) |

相手の PC にはまだ Python が無い。だから PC を変える所は PowerShell(5.1 でも動く)だけで閉じた。Python(`python -m autopilot.pcsetup`)はカタログの検査と、当日の表づくりだけ。

## 2. ファイル

| ファイル | 役 | 変えるか |
|---|---|---|
| `START.md` | 客の PC で上から順にコピペする1枚 | — |
| `scripts\pc_ai_run.ps1` | 入口。見る → 点検 →(`-Apply` で はい の後)控え → 作業場 → 道具 → もう一度点検 | `-Apply` のときだけ |
| `scripts\pc_ai_inspect.ps1` | RAM・CPU・GPU・空き・大きいフォルダ・常駐・節約の候補(表示だけ)・組めるパイプライン | 変えない |
| `scripts\pc_ai_doctor.ps1` | 点検(T0/T4)と道具入れ(T1)。既定は dry-run。`-Apply` で入れる | `-Apply` のときだけ |
| `scripts\pc_ai_backup.ps1` / `pc_ai_restore.ps1` | 変える前の控え(環境変数・PATH・git と Claude の設定)と戻し | 控えは作業場の中だけ |
| `scripts\pc_ai_workspace.ps1` | 作業場 `C:\work\ai-setup` と、Claude Code の決まり(`.claude\settings.json`)を置く | 作業場の中だけ・上書きしない |
| `scripts\pc_ai_env.ps1` | キーを本人が入れる(画面に出ない入力・ユーザー環境変数)。`-List` は ある/無い だけ | ユーザー環境変数1つ |
| `scripts\pc_ai_pack.ps1` | 作る人の PC で、USB に入れる `ai-setup-kit.zip` を許可リストだけで作る | 出力先だけ |
| `templates\ai-setup\` | 作業場のひな形(CLAUDE.md・deny の settings.json・.gitignore) | — |
| `src\autopilot\pcsetup\catalog.json` | カタログ。項目ごとに なぜ要るか・無料枠・所要分・前提・URL・止める所・見分け方・入れ方 | — |
| `docs\CLAUDE_CODE_INSTALL.md` / `docs\PC_CHECK.md` | Claude Code だけ入れる手順 / PC を見る1行コマンド | — |
| `docs\AUTO_PC_SETUP_CHROME.md` | Claude in Chrome に渡す登録の台本 | — |

## 3. 持っていき方と行動範囲

**取り方は USB の zip が第一。** このリポジトリは私有なので、客の PC で GitHub にログインしない。

1. 前の晩、作る人の PC で: `powershell -ExecutionPolicy Bypass -File scripts\pc_ai_pack.ps1 -OutDir <USB か Drive のフォルダ> -ForbidWords <客先の名前>`(許可リストの 16 ファイル + VERSION.txt だけ。メール・キーの形・禁止語があれば作らない)
2. 当日: `START.md` の順に。zip は `C:\work\ai-setup\kit` に取り出す。

| 書く場所 | 何を | いつ |
|---|---|---|
| `C:\work\ai-setup\kit\` | 道具一式(zip の中身) | START の 1 |
| `C:\work\ai-setup\_backup\<日時>\` | 控え(値の無い秘密の名前・PATH・設定の写し・アプリの一覧・RESTORE.md) | `-Apply` の はい の後 |
| `C:\work\ai-setup\`(projects・logs・state・CLAUDE.md・.claude\settings.json・.gitignore) | 作業場 | 同上・あるものは上書きしない |
| winget・uv・npm・Claude の標準の場所(`%LOCALAPPDATA%\Programs` など)とユーザーの PATH | 道具 | 同上 |
| ユーザー環境変数 | キー(本人が `pc_ai_env.ps1` で1つずつ) | 本人が打ったときだけ |
| 書かない | Windows の設定・レジストリ(道具の入れ方が書く分を除く)・ほかのフォルダ・何かを消す | — |

サンドボックスについて(2026-12-11 に公式で確かめた): Claude Code のサンドボックスは macOS・Linux・WSL2 だけで、Windows のままでは効かない。Windows Sandbox は Pro・Enterprise・Education だけで Home では使えない。だから守りは「作業場を1つに決める + `.claude\settings.json` の deny + 毎回聞くモード + bypass 禁止 + 変える前の控え」にした。シェルのコマンドの書き込みは、作業場の外でも OS では止まらない(deny は文字で見るだけ)。

## 4. 当日の流れと時間〔推定・未測定〕

何も入っていない PC で、必須だけを入れたときの見積もり。カタログの minutes の合計(必須: 道具 23 分・アカウント 80 分・設定 18 分 = 121 分)に、説明と待ちを足した。

| 時刻 | 段 | やること | 分 | 止まる所(本人) |
|---|---|---|---|---|
| 09:30 | T0 点検 | 目的の説明・`pc_ai_doctor.ps1`(dry-run)・表を本人と見る | 20 | なし |
| 09:50 | T1 道具 | `pc_ai_doctor.ps1 -Apply` → 計画を見て「はい」。待つ間に台本の説明 | 30 | 「はい」・UAC |
| 10:20 | T2 アカウント① | Google・Claude Pro(本人が支払い)・Claude in Chrome | 20 | 支払い・電話 |
| 10:40 | T2 アカウント② | 台本: GitHub → AI Studio → Hugging Face → Vercel → Kaggle → Colab → Miro | 70 | 作成・同意・確認コード・電話・Authorize・キー作成 |
| 11:50 | 昼 | | 60 | |
| 12:50 | T3 ログインとキー | git の名前・`gh auth login`・`claude` のログイン・`pc_ai_env.ps1`・API の上限 | 25 | コード入力・承認・キーの貼り付け・金額 |
| 13:15 | T4 確かめる | doctor をもう一度。必須の [無い] が 0 | 10 | なし |
| 13:25 | T5 最初のアプリ | Claude Code で小さな Web アプリ → `gh repo create`(private)→ 必要なら Vercel | 90 | 公開するかは本人 |
| 14:55 | 振り返り | 困ったときの聞き方・次の宿題・任意の道具(WSL・Docker・Ollama)を入れるか | 20 | |
| 計 | | 09:30〜15:15 | 約 5 時間 45 分(昼を除く 4 時間 45 分) | |

遅れる所(当たりやすい順): ①電話・メールの確認コードが来ない ②Windows Update や再起動待ち ③会社のメールで登録したら確認メールが迷惑メールに ④管理者の権限が無い PC(winget の一部が入らない)。

## 5. 止まる所(必ず本人)

- 押す: アカウント作成・規約の同意・支払い・電話認証・他サービスへの許可(Authorize)・キーやトークンの作成・UAC。
- 打つ: パスワード・キー・トークン・カード番号・電話番号・確認コード・回復コード・git の名前とメール。
- 決める: 有料プランにするか(Claude Pro 以上は必須。ほかは任意)・公開するか・API の上限額。
- Claude(とサポート役)がしないこと: 上の全部。キーの画面を見ない。値をチャット・ログ・ファイルに残さない。何も買わない。

## 6. キーの置き方

- 既定はユーザー環境変数。`pc_ai_env.ps1 -Name GEMINI_API_KEY` のように、カタログの `env_rules.allowed_names` の名前だけを入れられる。入力は画面に出ない。
- プロジェクトごとに分けたいときは、そのフォルダの `.env`。先に `.gitignore` に `.env` を書く。
- **`ANTHROPIC_API_KEY` は入れない。** 入っていると Claude Code がサブスクではなく従量課金で動く。`pc_ai_env.ps1 -List` は、入っていたら [注意] を出す(値は出さない)。
- キーより先に、使う上限をサービス側で決める(`spend_limits`)。
- doctor が見るのは「あるか」だけ(環境変数の名前・トークンのファイルの有無・`gh auth status` と `claude auth status` の終了コード)。中身は読まない・出さない。

## 7. コマンド

```powershell
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_run.ps1                       # 通しで見る(何も変えない)
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_run.ps1 -Apply                # はい → 控え → 作業場 → 道具
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_inspect.ps1 -NoScan           # PC を見るだけ(数秒)
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_restore.ps1 -From C:\work\ai-setup\_backup\<日時>   # 戻す計画(-Apply で戻す)
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_doctor.ps1                    # 点検と計画(何も変えない)
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_doctor.ps1 -IncludeOptional   # 任意のものも並べる
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_doctor.ps1 -Apply              # 計画 → はい → 入れる
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_doctor.ps1 -Apply -Only ollama,cursor
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_env.ps1 -List
powershell -ExecutionPolicy Bypass -File scripts\pc_ai_env.ps1 -Name HF_TOKEN
powershell -File scripts\pc_ai_doctor.ps1 -Json > doctor.json                         # 機械向け
.venv\Scripts\python.exe -m autopilot.pcsetup report doctor.json                      # 段ごとの残りの表
.venv\Scripts\python.exe -m autopilot.pcsetup check                                   # カタログの検査
```

## 8. 弱い所

- 無料枠・値段は変わる。カタログの〔要確認〕は当日の画面を正とする。
- アカウントの有無は、ローカルで分かるものだけ(GitHub・Claude・キーの環境変数・トークンのファイル)。Google・Colab・認証アプリ・上限は [?] で、本人と確かめる。
- `claude auth status` の終了コードの意味は版で変わりうる。[無い] と出ても、`claude` を開いて確かめる。
- 通しの所要時間は未測定。終わったら実測をここに足す。
