<#
.SYNOPSIS
  Auto PC Setup を1本で通す入口。既定は dry-run(見るだけ・何も書かない)。
  順番: ①PC を見る(inspect)→ ②道具の点検と計画(doctor)→ ここまでが dry-run。
        -Apply のときだけ、計画を見せて「はい」の後に ③控え(backup)→ ④作業場(workspace)→ ⑤道具を入れる(doctor -Apply)→ ⑥もう一度点検。
  書く場所は作業場(既定 C:\work\ai-setup)の中と、winget などの道具が入る標準の場所だけ。何も消さない。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_run.ps1                    # 見るだけ(数十秒)
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_run.ps1 -Apply             # はい の後に、控え → 作業場 → 道具
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_run.ps1 -Apply -SkipInstall # 控えと作業場だけ(道具は入れない)
#>
param(
    [string]$Root = 'C:\work\ai-setup',
    [switch]$Apply,
    [switch]$SkipInstall,
    [switch]$IncludeOptional,
    [string[]]$Only = @(),
    [switch]$NoScan,
    [double]$MinFreeGB = 5,
    [string]$Catalog = '',                                     # 試験用
    [string]$WingetCommand = 'winget',                         # 試験用
    [ValidateSet('User', 'Process')][string]$EnvScope = 'User' # 試験用
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$here = $PSScriptRoot
$ps = (Get-Process -Id $PID).Path   # 同じ PowerShell(5.1 か 7)で子を回す

function Invoke-Step([string]$script, [string[]]$a) {
    # 子の出力は画面(と記録)へ流す。戻り値は終了コードだけ
    & $ps -NoProfile -ExecutionPolicy Bypass -File (Join-Path $here $script) @a | Out-Host
    return $LASTEXITCODE
}
$docArgs = @('-StateDir', (Join-Path $Root 'state'), '-WingetCommand', $WingetCommand)
if ($Catalog) { $docArgs += @('-Catalog', $Catalog) }
if ($IncludeOptional) { $docArgs += '-IncludeOptional' }
if ($Only.Count) { $docArgs += '-Only'; $docArgs += ($Only -join ',') }

Write-Host '############ 1/2 PC を見る(何も変えない) ############'
$ia = @()
if ($NoScan) { $ia += '-NoScan' }
[void](Invoke-Step 'pc_ai_inspect.ps1' $ia)
Write-Host ''
Write-Host '############ 2/2 道具の点検と計画(何も変えない) ############'
$dcode = Invoke-Step 'pc_ai_doctor.ps1' $docArgs
if ($dcode -ne 0) { Write-Host "点検が終了コード $dcode で止まりました。ここで止めます(何も変えていません)。"; exit 8 }
Write-Host ''
Write-Host '== -Apply を付けたときにすること =='
Write-Host "  ③ 控え: $Root\_backup\<日時>\ にユーザー環境変数・PATH・git と Claude の設定の写し(戻し方つき)"
Write-Host "  ④ 作業場: $Root(projects\・logs\・CLAUDE.md・.claude\settings.json。あるファイルは上書きしない)"
if ($SkipInstall) { Write-Host '  ⑤ 道具: 入れない(-SkipInstall)' } else { Write-Host '  ⑤ 道具: 上の「入れる計画」を、この順に入れる(winget などの標準の場所)' }
Write-Host '  消すもの: なし。PC の設定(レジストリ・Windows の設定)は変えない'
if (-not $Apply) {
    Write-Host ''
    Write-Host 'dry-run です。何も書いていません。進めるときは -Apply を付けてもう一度。'
    exit 0
}

# ---- ここから変える(同意の後だけ) ----
$drive = [System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($Root))
$free = 0
try { $free = [math]::Round((New-Object System.IO.DriveInfo($drive)).AvailableFreeSpace / 1GB, 1) } catch { }
if ($free -lt $MinFreeGB) {
    Write-Host "$drive の空きが $free GB です($MinFreeGB GB 未満)。先に空きを作ってから(上の「節約の候補」を本人と見る)。何も変えていません。"
    exit 5
}
Write-Host ''
$a = Read-Host '上の ③④⑤ を進めてよいですか? (はい/いいえ)'
if ($null -eq $a -or $a.Trim() -ne 'はい') { Write-Host '止めました。何も変えていません。'; exit 1 }

$code = Invoke-Step 'pc_ai_backup.ps1' @('-Root', $Root, '-Apply', '-EnvScope', $EnvScope)
if ($code -ne 0) { Write-Host '控えに失敗したので、ここで止めます(何も変えていません)。'; exit 6 }
$code = Invoke-Step 'pc_ai_workspace.ps1' @('-Root', $Root, '-Apply')
if ($code -ne 0) { Write-Host '作業場を作れなかったので、ここで止めます。控えはできています。'; exit 7 }

$log = Join-Path (Join-Path $Root 'logs') ('run_' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.txt')
$t = $false
try { Start-Transcript -LiteralPath $log | Out-Null; $t = $true } catch { }
try {
    if (-not $SkipInstall) {
        $code = Invoke-Step 'pc_ai_doctor.ps1' ($docArgs + @('-Apply', '-Yes'))
        Write-Host ''
        Write-Host '############ もう一度点検 ############'
        [void](Invoke-Step 'pc_ai_doctor.ps1' $docArgs)
    } else { $code = 0 }
} finally { if ($t) { try { Stop-Transcript | Out-Null } catch { } } }

Write-Host ''
Write-Host '== 次にすること =='
Write-Host '  1. この画面を閉じて、新しい PowerShell を開く(入れた道具が見えるように)'
Write-Host "  2. cd $Root"
Write-Host '  3. claude        (初回はブラウザでログイン。押すのは本人)'
Write-Host "記録: $log(キーや値は書いていません)"
if ($code -ne 0) { exit 3 }
exit 0
