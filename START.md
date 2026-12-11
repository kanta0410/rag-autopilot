# START — この PC に AI の作業場を作る(上から順にコピペ)

PowerShell を開く: Windows キー → `powershell` と打つ → Enter(**管理者ではなく、ふだんの画面**)。
1行ずつ貼り付けて Enter。何も消しません。変えるのは 4 の「はい」の後だけです。

**1. USB の道具一式を、作業場 `C:\work\ai-setup\kit` に取り出す**(git もログインも要らない)
```powershell
$zip = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root 'ai-setup-kit.zip' } | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($zip) { $zip } else { 'USB の直下に ai-setup-kit.zip が見つかりません。USB を挿し直して、この行をもう一度' }
Expand-Archive -Path $zip -DestinationPath C:\work\ai-setup\kit -Force
Get-ChildItem C:\work\ai-setup\kit -Recurse | Unblock-File
cd C:\work\ai-setup\kit
```

**2. PC を見る**(メモリ・CPU・GPU・空き・大きいフォルダ・節約の候補・組めるもの。見るだけ)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\pc_ai_inspect.ps1
```

**3. 全体を通しで確かめる**(道具の有無と入れる計画。まだ何も変えない)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\pc_ai_run.ps1 -NoScan
```

**4. 進める**(計画を見て「はい」→ 控え → 作業場 → 道具。UAC が出たら持ち主が押す)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\pc_ai_run.ps1 -Apply
```

**5. 新しい PowerShell を開いて、Claude Code を確かめる**(無ければ公式の1行で入れる)
```powershell
if (-not (Get-Command claude -ErrorAction SilentlyContinue)) { irm https://claude.ai/install.ps1 | iex }
claude --version
```

**6. 作業場で Claude Code を開く**(初回はブラウザでログイン。押すのは持ち主。Pro 以上が要る)
```powershell
cd C:\work\ai-setup
claude
```

**困ったら / 戻すとき**
```powershell
powershell -ExecutionPolicy Bypass -File C:\work\ai-setup\kit\scripts\pc_ai_restore.ps1 -From (Get-ChildItem C:\work\ai-setup\_backup | Sort-Object Name | Select-Object -Last 1).FullName
```
(見るだけ。戻すときは最後に ` -Apply` を足す)

- くわしく: `docs\CLAUDE_CODE_INSTALL.md`(Claude Code だけ入れる)・`docs\PC_CHECK.md`(PC を見る1行コマンド)・`docs\AUTO_PC_SETUP.md`(全体と時間)
- `-ExecutionPolicy Bypass` はその1回だけ。PC の設定は変えません。`npm` が「スクリプトを実行できない」と出たら `npm.cmd` と打つ。
- git で取る道もあるが、私有のリポジトリなので客の PC でログインが要る → **使わない**。USB の zip を使う。
