<#
.SYNOPSIS
  質問に答える（通常 RAG → 足りないときだけエージェント）。
.EXAMPLE
  powershell -File scripts\ask.ps1 "F-101 が出たら最初に何を確認する？"
  powershell -File scripts\ask.ps1 "..." -Model sonnet -Mode normal
  powershell -File scripts\ask.ps1 "..." -Llm none        # LLM を呼ばず、検索とゲートの結果だけ見る
#>
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Question,
    [ValidateSet('adaptive', 'normal', 'agent')][string]$Mode = 'adaptive',
    [ValidateSet('claude-cli', 'extractive', 'none')][string]$Llm = 'claude-cli',
    [string]$Model = 'haiku',
    [string]$DbPath = 'data\rag.db',
    [switch]$Full
)
. "$PSScriptRoot\_common.ps1"
Set-Location $script:Root
$extra = @()
if ($Full) { $extra += '--full' }
# claude-cli は Claude Code のサブスクで動く。_API_KEY で終わる環境変数は子プロセスに渡されない（src\ragkit\llm.py）
Invoke-RagPython '-m' 'ragkit' '--db' $DbPath 'ask' $Question '--mode' $Mode '--llm' $Llm '--model' $Model @extra
