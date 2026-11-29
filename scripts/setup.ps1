<#
.SYNOPSIS
  .venv を作り、依存を入れる（初回だけ。torch が大きいので数分かかる）。
.EXAMPLE
  powershell -File scripts\setup.ps1
  powershell -File scripts\setup.ps1 -DownloadModel   # 埋め込みモデル（ruri-v3-30m・約 130MB）を先に落とす
#>
param(
    [switch]$DownloadModel,
    [switch]$DefaultTorch    # CPU 版でなく、PyPI の既定の torch を入れる（GPU 版が入ることがあり、数GBになる）
)
. "$PSScriptRoot\_common.ps1"
Set-Location $script:Root

# Windows は パスが 260 文字を超えると pip が失敗する（torch は深い階層のファイルを持つ）。浅い場所に置く
if ($script:Root.Length -gt 90) {
    throw "フォルダのパスが長すぎます（$($script:Root.Length) 文字）。ドライブ直下に近い浅い場所（例: C:\work の下）に置くか、Windows の長いパスを有効にしてください。"
}
$venv = Join-Path $script:Root '.venv'
if (-not (Test-Path (Join-Path $venv 'Scripts\python.exe'))) {
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) { & py -3.13 -m venv $venv 2>$null; if ($LASTEXITCODE -ne 0) { & py -3 -m venv $venv } }
    else { & python -m venv $venv }
    if ($LASTEXITCODE -ne 0) { throw 'venv を作れませんでした。Python 3.11 以上を入れてください。' }
}
$py = Get-RagPython
& $py -m pip install --upgrade pip
if (-not $DefaultTorch) {
    # 1人用・CPU で動かす前提なので、CPU 版の torch（約 200MB）を先に入れる。pytorch.org の公式の配布先
    & $py -m pip install torch --index-url https://download.pytorch.org/whl/cpu
    if ($LASTEXITCODE -ne 0) { throw 'torch（CPU 版）を入れられませんでした。-DefaultTorch を付けると PyPI の torch を入れます。' }
}
& $py -m pip install -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw 'pip install -r requirements-dev.txt に失敗しました。' }
& $py -m pip install -e . --no-deps
if ($LASTEXITCODE -ne 0) { throw 'pip install に失敗しました。' }

if ($DownloadModel) {
    & $py -c "from ragkit.embed import get_embedder; e = get_embedder(); print('model ok dim=', e.dim)"
}
New-Item -ItemType Directory -Force -Path (Join-Path $script:Root 'data\docs') | Out-Null
Write-Host ''
Write-Host 'できました。次: 資料を data\docs に入れて  powershell -File scripts\ap.ps1 init  →  autopilot.yaml の consent を決めて  →  powershell -File scripts\ap.ps1 quickstart'
Write-Host '動作確認だけなら:  .venv\Scripts\python.exe -m pytest -q   （Claude も API も呼びません）'
