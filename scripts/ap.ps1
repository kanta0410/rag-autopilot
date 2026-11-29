<#
.SYNOPSIS
  rag-autopilot の入口（Windows）。.venv の python で `python -m autopilot` を呼ぶだけ。引数はそのまま渡す。
.EXAMPLE
  powershell -File scripts\ap.ps1 quickstart
  powershell -File scripts\ap.ps1 ask "赤ランプが出た。最初に何を確認する？"
#>
. "$PSScriptRoot\_common.ps1"
Set-Location $script:Root
& (Get-RagPython) '-m' 'autopilot' @args
exit $LASTEXITCODE
