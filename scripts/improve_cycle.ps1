<#
.SYNOPSIS
  改善サイクル（S7）の薄い入口。中身は autopilot の段（cycle）。
.EXAMPLE
  powershell -File scripts\improve_cycle.ps1
#>
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)
. "$PSScriptRoot\_common.ps1"
Set-Location $script:Root
& (Get-RagPython) '-m' 'autopilot' 'run' '--from' 'S7' @Rest
exit $LASTEXITCODE
