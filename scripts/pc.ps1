<#
.SYNOPSIS
  PC の KB の入口(SETUP の 7)。start は 同意の確認 → 範囲 → 下見 → 作る → 質問 を順に進める。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc.ps1 start
  powershell -ExecutionPolicy Bypass -File scripts\pc.ps1 verify | clean | ask | build
  powershell -File scripts\pc.ps1 -DryRun start    # 実際には呼ばず、呼ぶ順を出す
#>
param(
    [switch]$DryRun,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)
. "$PSScriptRoot\_common.ps1"     # _API_KEY で終わる環境変数は、このプロセスからも外す(下)
foreach ($k in @(Get-ChildItem Env: | Where-Object { $_.Name.ToUpper().EndsWith('_API_KEY') } | ForEach-Object { $_.Name })) {
    Remove-Item -LiteralPath "Env:$k" -ErrorAction SilentlyContinue
}
$ErrorActionPreference = 'Continue'
$ap = Join-Path $PSScriptRoot 'ap.ps1'

function Show-Usage {
    Write-Host '使い方: pc.ps1 start | verify | clean | ask | build'
    Write-Host '  start  : 同意の確認 → pc-scan → pc-build --profile quick → pc-ask'
    Write-Host '  verify / clean / ask / build : それぞれ ap.ps1 の pc-verify / pc-clean / pc-ask / pc-build へ'
}

$cmd = if ($Rest -and $Rest.Count -gt 0) { $Rest[0] } else { '' }
$more = @()
if ($Rest -and $Rest.Count -gt 1) { $more = @($Rest | Select-Object -Skip 1) }
$map = @{ verify = 'pc-verify'; clean = 'pc-clean'; ask = 'pc-ask'; build = 'pc-build' }

function Invoke-Ap([string[]]$ApArgs) {
    if ($DryRun) { Write-Host ('ap.ps1 ' + ($ApArgs -join ' ')); $global:LASTEXITCODE = 0; return }
    & $ap @ApArgs
}

if ($cmd -eq 'start') {
    if ($DryRun) {
        Write-Host 'claude の確認 → claude auth status → はい の確認(省略)'
    } else {
        if (-not (Get-Command claude -ErrorAction SilentlyContinue) -and -not $env:RAGKIT_CLAUDE_EXE) {
            Write-Host 'claude が見つかりません。SETUP の 2 を先にしてください: irm https://claude.ai/install.ps1 | iex'
            exit 2
        }
        Write-Host '--- claude auth status ---'
        & claude auth status
        Write-Host '--------------------------'
        $a = Read-Host 'このアカウントはあなたのものですか? (はい/いいえ)'
        if ($a.Trim() -ne 'はい') { Write-Host '止めました。SETUP の 3 で、あなたのアカウントでログインし直してください。'; exit 1 }
    }
    Invoke-Ap (@('pc-scan') + $more)
    if ($LASTEXITCODE -ne 0) { Write-Host "pc-scan が止まりました(終了コード $LASTEXITCODE)"; exit $LASTEXITCODE }
    Invoke-Ap @('pc-build', '--profile', 'quick')
    if ($LASTEXITCODE -ne 0) { Write-Host "pc-build が止まりました(終了コード $LASTEXITCODE)"; exit $LASTEXITCODE }
    Invoke-Ap @('pc-ask')
    exit $LASTEXITCODE
}
if ($map.ContainsKey($cmd)) {
    Invoke-Ap (@($map[$cmd]) + $more)
    exit $LASTEXITCODE
}
Show-Usage
exit 1
