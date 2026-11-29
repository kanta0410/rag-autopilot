<#
.SYNOPSIS
  質問セットを流して data\eval.db に記録し、eval\REPORT.md を作る（dev の不正解だけ中身を書く。held-out は率だけ）。
.EXAMPLE
  powershell -File scripts\eval.ps1                         # eval\questions.jsonl（無ければ例）を adaptive で
  powershell -File scripts\eval.ps1 -Modes normal,adaptive  # 通常 RAG との比較
  powershell -File scripts\eval.ps1 -Llm extractive         # LLM なしの配線確認
  powershell -File scripts\eval.ps1 -Judge sonnet           # LLM 判定つき（フェーズ別は eval\phase_dashboard.html）
#>
param(
    [string[]]$Modes = @('adaptive'),
    [ValidateSet('all', 'dev', 'heldout')][string]$Split = 'all',
    [ValidateSet('claude-cli', 'extractive')][string]$Llm = 'claude-cli',
    [string]$Model = 'haiku',
    [string]$Judge = 'none',   # LLM 判定のモデル（sonnet など）。none なら判定しない
    [string]$Questions,
    [string]$DbPath = 'data\rag.db',
    [switch]$WithHeldout    # 人が見る用: REPORT.md に held-out の率を載せる
)
. "$PSScriptRoot\_common.ps1"
Set-Location $script:Root
$extra = @()
if ($Questions) { $extra += @('--questions', $Questions) }
if ($WithHeldout) { $extra += '--with-heldout' }
Invoke-RagPython 'eval\run_eval.py' '--db' $DbPath '--modes' ($Modes -join ',') '--split' $Split '--llm' $Llm '--model' $Model '--judge' $Judge @extra
Write-Host ''
Write-Host 'レポート: eval\REPORT.md'
