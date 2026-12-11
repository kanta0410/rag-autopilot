# Claude Code の入れ方(Windows・コピペで上から順に)

出典: 公式 https://code.claude.com/docs/en/setup (2026-12-11 に確かめた)。

| 要るもの | 中身 |
|---|---|
| Windows | 10(1809 以降)か 11。管理者は要らない |
| メモリ | 4GB 以上 |
| アカウント | Claude の **Pro / Max / Team / Enterprise**、または Console。**無料プランでは使えない** |
| Git for Windows | 任意(あると Claude Code が Git Bash を使える。無いと PowerShell を使う) |

**1. PowerShell を開く**(Windows キー → `powershell` → Enter。プロンプトが `PS C:\...>` なら OK)

**2. (任意)Git を入れる**
```powershell
winget install --id Git.Git -e --source winget
```

**3. Claude Code を入れる**(公式の1行。何も出ないまましばらく待つ)
```powershell
irm https://claude.ai/install.ps1 | iex
```
winget でも入る(ただし自動で新しくならない): `winget install Anthropic.ClaudeCode`

**4. 新しい PowerShell を開いて確かめる**(版の番号が出れば OK)
```powershell
claude --version
claude doctor
```
`claude` が見つからないと出たら: 画面を閉じて開き直す。それでもだめなら `$env:Path += ";$env:USERPROFILE\.local\bin"` の後にもう一度。

**5. 作業するフォルダで開いて、ログイン**(ブラウザが開く → 持ち主がログインして承認)
```powershell
cd C:\work\ai-setup
claude
```

**6. 使い方の最初の一言**(例)
```
この作業場の CLAUDE.md を読んで、projects\hello に「今日の日付を出す小さな Web ページ」を作って。作る前に計画を3行で。
```

## 注意(公式で確かめたこと)
- **`ANTHROPIC_API_KEY` を環境変数に入れない。** 入っていて承認すると、サブスクではなくその API キーで動く(従量課金)。`-p` で動かすときは聞かれずに使われる。入っていたら `/status` で確かめる。
- Windows のまま(WSL でなく)動かすとき、Claude Code の**サンドボックスは使えない**(公式: macOS・Linux・WSL2 だけ)。だから作業場の `.claude\settings.json` の deny と「毎回聞く」モードで守る(下)。
- 消すとき: `Remove-Item "$env:USERPROFILE\.local\bin\claude.exe"` と `Remove-Item "$env:USERPROFILE\.local\share\claude" -Recurse`(公式の手順。**持ち主の はい の後**)。

## 作業場の守り(`C:\work\ai-setup\.claude\settings.json`)
| 決まり | 効き目 | 効かないこと |
|---|---|---|
| `defaultMode: default` | ファイルの書き換えとコマンドは毎回聞く | 持ち主が「今後は聞かない」を押すと聞かなくなる |
| `disableBypassPermissionsMode` | 全部を聞かずに通すモードに入れない | — |
| `blockWritesOutsideWorkingDirectories` | ファイルの道具(Write/Edit)は作業場の外に書けない | シェルのコマンドの書き込みは止まらない |
| deny: `Remove-Item`・`rm`・`reg`・`setx`・`git clean` など | そのコマンドは聞かれもせず止まる | 別名のパスや `powershell -c` の中は文字で見るだけなので漏れうる(だから毎回聞くを残す) |
| deny: `.env`・鍵・`_backup` の読み取り | ファイルの道具で読めない | 同上 |
