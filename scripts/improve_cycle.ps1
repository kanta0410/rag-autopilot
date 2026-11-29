<#
.SYNOPSIS
  改善サイクル: Claude Code（claude -p・サブスク）に「1か所だけ直す」を頼み、テスト → 評価 → 前より良ければ残し、悪ければ戻す。を N 周する。

.DESCRIPTION
  1周の流れ:
    1. REPORT.md（dev の不正解）を読ませ、1か所だけ直させる（held-out と質問ファイルは読ませない）
    2. 直ったら pytest → 取り込みをやり直し → 評価
    3. dev の正解率が前の最良より上がれば git commit（残す）。同じか下がれば戻す（git と domain\domain.yaml と DB と REPORT.md）
    4. 各周の結果を eval\cycles.jsonl に1行追記（held-out の率はここにだけ記録し、Claude には見せない）
  Claude には API を使わせない: 子プロセスでは名前が _API_KEY で終わる環境変数を外す。
  始める前に git の作業ツリーがきれいなこと（未コミットが無いこと）が必要。戻すときに失われるのを防ぐため。

.EXAMPLE
  powershell -File scripts\improve_cycle.ps1 -Cycles 3 -PdfDir data\pdf
  powershell -File scripts\improve_cycle.ps1 -Cycles 1 -DryRun     # claude を呼ばず、配線（評価・記録・戻し）だけ確かめる
#>
param(
    [int]$Cycles = 3,
    [string]$PdfDir = 'data\pdf',
    [string]$Model = 'sonnet',          # 直す役（claude -p）
    [string]$EvalLlm = 'claude-cli',    # 評価で答える役（claude-cli | extractive）
    [string]$EvalModel = 'haiku',
    [string]$Mode = 'adaptive',
    [int]$TimeoutMin = 30,
    [string]$HintFile = '',            # 調べた手法のヒント（git の外に置く）。プロンプトの末尾に足す
    [switch]$SkipIngest,
    [switch]$DryRun
)
. "$PSScriptRoot\_common.ps1"
Set-Location $script:Root
$py = Get-RagPython
# 環境によっては git の fsmonitor が遅れて、直後の status が古い結果を返す。判定に使うので切る
$GitOpt = @('-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false')
$cyclesLog = Join-Path $script:Root 'eval\cycles.jsonl'
$summaryPath = Join-Path $script:Root 'eval\last_summary.json'
$reportPath = Join-Path $script:Root 'eval\REPORT.md'
$dbPath = Join-Path $script:Root 'data\rag.db'
$domainPath = Join-Path $script:Root 'domain\domain.yaml'
$bak = Join-Path $script:Root 'data\_cycle_backup'
New-Item -ItemType Directory -Force -Path $bak, (Join-Path $script:Root 'eval\runs') | Out-Null

function Write-CycleLog($obj) {
    ($obj | ConvertTo-Json -Compress -Depth 6) | Add-Content -Path $cyclesLog -Encoding UTF8
}
function Get-Scores {
    $s = Get-Content $summaryPath -Raw | ConvertFrom-Json
    $m = $s.modes.$Mode
    if (-not $m) { throw "last_summary.json に $Mode が無い" }
    return @{ dev = $m.splits.dev.rate; devN = $m.splits.dev.n; held = $m.splits.heldout.rate; all = $m.correct_rate }
}
function Invoke-IngestAndEval {
    if (-not $SkipIngest) {
        & $py -m ragkit ingest --pdf-dir $PdfDir | Out-Host
        if ($LASTEXITCODE -ne 0) { return 'ingest_failed' }
    }
    & $py eval\run_eval.py --split all --modes $Mode --llm $EvalLlm --model $EvalModel | Out-Host
    if ($LASTEXITCODE -ne 0) { return 'eval_failed' }
    return 'ok'
}
function Save-State {
    if (Test-Path $dbPath) { Copy-Item $dbPath (Join-Path $bak 'rag.db') -Force }
    if (Test-Path $reportPath) { Copy-Item $reportPath (Join-Path $bak 'REPORT.md') -Force }
    if (Test-Path $summaryPath) { Copy-Item $summaryPath (Join-Path $bak 'last_summary.json') -Force }
    if (Test-Path $domainPath) { Copy-Item $domainPath (Join-Path $bak 'domain.yaml') -Force }
    else { Remove-Item (Join-Path $bak 'domain.yaml') -Force -ErrorAction SilentlyContinue }
}
function Restore-State {
    git @GitOpt reset --hard HEAD | Out-Null
    git @GitOpt clean -fdq -- src domain tests scripts docs eval CLAUDE.md README.md | Out-Null   # 無視されているファイル（data, DB 等）は消えない
    foreach ($f in @(@('rag.db', $dbPath), @('REPORT.md', $reportPath), @('last_summary.json', $summaryPath), @('domain.yaml', $domainPath))) {
        $src = Join-Path $bak $f[0]
        if (Test-Path $src) { Copy-Item $src $f[1] -Force }
        elseif ($f[0] -eq 'domain.yaml') { Remove-Item $f[1] -Force -ErrorAction SilentlyContinue }   # 基準の時点で無かった設定は消す
    }
}
function Get-FileHashOrEmpty($p) { if (Test-Path $p) { (Get-FileHash $p -Algorithm SHA256).Hash } else { '' } }

# --- 前提
if (-not (Test-Path (Join-Path $script:Root '.git'))) { throw 'git リポジトリではありません。' }
$dirty = git @GitOpt status --porcelain
if ($dirty) { throw "未コミットの変更があります。先にコミットか退避をしてください:`n$dirty" }
if (-not $SkipIngest -and -not (Test-Path $PdfDir)) { throw "PDF フォルダが無い: $PdfDir" }
if ($DryRun) { Write-Host '[DryRun] claude は呼びません。評価・記録・戻しの配線だけ確かめます。' }

# --- 周 0: いまの点数
Write-Host '=== 周0: いまの点数を測る ==='
$st = Invoke-IngestAndEval
if ($st -ne 'ok') { throw "最初の評価に失敗: $st" }
$best = Get-Scores
if (-not $best.devN) { throw 'dev の質問が0件です。eval\questions.jsonl に split=dev の質問を入れてください。' }
Write-Host ("dev 正解率 {0:P1}（{1}問）" -f $best.dev, $best.devN)
Save-State
Write-CycleLog @{ cycle = 0; time = (Get-Date -Format s); decision = 'baseline'; dev_after = $best.dev; held_after = $best.held; commit = (git @GitOpt rev-parse --short HEAD) }

$forbid = @('Read(./eval/questions.jsonl)', 'Read(./eval/last_summary.json)', 'Read(./eval/cycles.jsonl)', 'Read(./data/eval.db)',
            'Read(./.env)', 'Read(./.env.*)', 'Read(./.secrets/**)', 'Read(./01-private/**)', 'Read(./eval/runs/**)')
$allow = @('Read', 'Glob', 'Grep', 'Edit', 'Write', 'Bash(python -m pytest:*)', 'Bash(.venv/Scripts/python.exe -m pytest:*)',
           'Bash(.venv/Scripts/python.exe -m ragkit:*)', 'Bash(python -m ragkit:*)')

for ($i = 1; $i -le $Cycles; $i++) {
    if ($best.dev -ge 1.0) { Write-Host 'dev が全問正解なので止めます。'; break }
    Write-Host "=== 周${i}/$Cycles（いまの dev: $('{0:P1}' -f $best.dev)） ==="
    $domBefore = Get-FileHashOrEmpty $domainPath
    $rec = @{ cycle = $i; time = (Get-Date -Format s); dev_before = $best.dev }

    # 1. 1か所だけ直させる
    $prompt = @"
あなたはこのリポジトリ（ragkit）の改善担当です。CLAUDE.md の手順を守ってください。
今回の仕事: eval/REPORT.md の「dev の不正解」を読み、原因を1つに絞り、1か所だけ直す。

決まり:
- 1周で直すのは1つの原因・1か所（関連ファイルは最大3つ）。まず `python -m ragkit inspect` と `python -m ragkit search "<質問>"` で、原因が取り込み・チャンク・検索・ゲート・生成のどこかを切り分け、根拠を1行で書く。
- eval/questions*.jsonl・eval/last_summary.json・eval/cycles.jsonl・data/eval.db は読まない・変えない（held-out を見ながら直さないため）。eval/scoring.py と質問・正解は変えない。
- 質問に出る語を src/ に直書きしない（特定の質問だけ通す修正はしない）。資料固有の設定は domain/domain.yaml に書く（無ければ domain/example.yaml を元に作る）。
- 数字・結果を作らない。直したら tests を足すか更新して `python -m pytest` を通す。
- git commit・git reset はしない（スクリプトがする）。
最後に「直した1か所」「原因の根拠」「期待する効果」を3行で書く。
"@
    if ($HintFile -and (Test-Path $HintFile)) { $prompt += "`n`n" + (Get-Content $HintFile -Raw -Encoding UTF8) }
    if ($DryRun) {
        # 戻しの動きまで確かめるため、わざと無害な変更を1つ作る（良くならないので戻される）
        Set-Content -Path (Join-Path $script:Root 'docs\_dryrun_touch.txt') -Value "dryrun cycle $i" -Encoding UTF8
        $rec.claude = 'skipped(DryRun)'
    }
    else {
        $claudeArgs = @('-p', '--model', $Model, '--permission-mode', 'acceptEdits', '--setting-sources', 'project',
            '--no-session-persistence', '--output-format', 'text', '--append-system-prompt', (Get-Content (Join-Path $script:Root 'CLAUDE.md') -Raw -Encoding UTF8),
            '--allowedTools') + $allow + @('--disallowedTools') + $forbid
        # CLAUDE.md はシステム指示として渡すので、本人の全体設定の CLAUDE.md は読ませない
        $env:CLAUDE_CODE_DISABLE_CLAUDE_MDS = '1'
        $r = Invoke-ClaudeChild -Prompt $prompt -ClaudeArgs $claudeArgs -WorkDir $script:Root -TimeoutMin $TimeoutMin
        Remove-Item Env:\CLAUDE_CODE_DISABLE_CLAUDE_MDS -ErrorAction SilentlyContinue
        $rec.claude_sec = $r.sec
        $rec.claude_exit = $r.exit
        $rec.claude_summary = ($r.text.Trim() -split "`n" | Select-Object -Last 6) -join ' / '
        if (-not $r.ok) {
            $rec.decision = 'error'; $rec.reason = "claude 失敗: $($r.error)"
            Restore-State; Write-CycleLog $rec; Write-Host $rec.reason; continue
        }
    }

    # 2. 変更があったか
    $changed = git @GitOpt status --porcelain
    $domChanged = (Get-FileHashOrEmpty $domainPath) -ne $domBefore
    if (-not $changed -and -not $domChanged) {
        $rec.decision = 'no_change'; $rec.dev_after = $best.dev
        Write-CycleLog $rec; Write-Host '変更なし。'; continue
    }
    $rec.files = @($changed | ForEach-Object { $_.Trim() })
    if ($domChanged) { $rec.files += 'domain/domain.yaml(ignored)' }

    # 3. テスト → 取り込み → 評価
    & $py -m pytest -q 2>&1 | Out-Host
    if ($LASTEXITCODE -ne 0) {
        $rec.decision = 'reverted'; $rec.reason = 'pytest が通らない'
        Restore-State; Write-CycleLog $rec; Write-Host '戻しました（pytest 失敗）。'; continue
    }
    $st = Invoke-IngestAndEval
    if ($st -ne 'ok') {
        $rec.decision = 'reverted'; $rec.reason = $st
        Restore-State; Write-CycleLog $rec; Write-Host "戻しました（$st）。"; continue
    }
    $new = Get-Scores
    $rec.dev_after = $new.dev; $rec.held_after = $new.held

    # 4. 良くなったら残す／同じか悪ければ戻す
    if ($new.dev -gt $best.dev) {
        git @GitOpt add -A | Out-Null
        $msg = "cycle ${i}: dev {0:P1} -> {1:P1}" -f $best.dev, $new.dev
        git @GitOpt commit -q -m $msg | Out-Null
        if ($domChanged) { Copy-Item $domainPath (Join-Path $script:Root "eval\runs\domain_cycle_$i.yaml") -Force }
        $rec.decision = 'kept'; $rec.commit = (git @GitOpt rev-parse --short HEAD)
        $best = $new
        Save-State
        Write-Host "残しました: $msg"
    }
    else {
        $rec.decision = 'reverted'; $rec.reason = ("dev {0:P1} → {1:P1}（上がらない）" -f $best.dev, $new.dev)
        Restore-State
        Write-Host "戻しました: $($rec.reason)"
    }
    Write-CycleLog $rec
}
Write-Host ''
Write-Host ("終わり。dev 正解率 {0:P1}。記録: eval\cycles.jsonl" -f $best.dev)
