<#
.SYNOPSIS
  PC の KB 用の準備(SETUP の 6)。Python 3.12・部品・検索用の小さなモデルを入れる。
  ここまでで、利用者のファイルは 1つも読まない(読むのは道具の置き場だけ)。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc_setup.ps1
  powershell -File scripts\pc_setup.ps1 -DryRun    # 実行せず、やる段の名前だけ出す
#>
param(
    [switch]$DryRun,
    [string]$UvCommand = 'uv'    # 試験用: uv の名前を差し替える(無いときの文言の確認)
)
. "$PSScriptRoot\_common.ps1"     # _API_KEY で終わる環境変数は、このプロセスからも外す(下)
Set-Location $script:Root
foreach ($k in @(Get-ChildItem Env: | Where-Object { $_.Name.ToUpper().EndsWith('_API_KEY') } | ForEach-Object { $_.Name })) {
    Remove-Item -LiteralPath "Env:$k" -ErrorAction SilentlyContinue
}
$ErrorActionPreference = 'Continue'   # 外部コマンドの標準エラーで止まらないように。失敗は終了コードで見る

$venvPy = '.venv\Scripts\python.exe'
$cpuIndex = 'https://download.pytorch.org/whl/cpu'
$stages = @(
    'uv python install 3.12',
    'uv venv --python 3.12 .venv',
    'torch (CPU 版)',
    'requirements (部品)',
    'ragkit (この道具)',
    '埋め込みモデルをダウンロード',
    'できました'
)

if ($DryRun) {
    $i = 0
    foreach ($s in $stages) { $i++; Write-Host "[$i/$($stages.Count)] $s" }
    exit 0
}

if (-not (Get-Command $UvCommand -ErrorAction SilentlyContinue)) {
    Write-Host 'uv が見つかりません。SETUP の 4 を先にしてください: powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'
    exit 2
}
if (-not (Get-Command claude -ErrorAction SilentlyContinue) -and -not $env:RAGKIT_CLAUDE_EXE) {
    Write-Host 'claude が見つかりません。SETUP の 2 を先にしてください: irm https://claude.ai/install.ps1 | iex'
    exit 2
}
if ($script:Root.Length -gt 90) {
    Write-Host "フォルダのパスが長すぎます($($script:Root.Length) 文字)。C:\work の下など浅い場所に置いてください。"
    exit 2
}
$drive = Split-Path -Qualifier $script:Root
$free = (Get-PSDrive -Name $drive.TrimEnd(':') -ErrorAction SilentlyContinue).Free
if ($free -and $free -lt 4GB) {
    Write-Host ("ディスクの空きが足りません(あと {0:N1}GB しかありません。4GB 以上を空けてください)。" -f ($free / 1GB))
    exit 2
}

function Step([int]$n, [string]$label, [string]$reason, [scriptblock]$Do) {
    Write-Host "[$n/$($stages.Count)] $label"
    & $Do
    if ($LASTEXITCODE -ne 0) { Write-Host "失敗しました: $reason(終了コード $LASTEXITCODE)"; exit 3 }
}

Step 1 $stages[0] 'Python 3.12 を入れられませんでした。回線を確かめてもう一度' { & $UvCommand python install 3.12 }
Step 2 $stages[1] '.venv を作れませんでした' { & $UvCommand venv --python 3.12 .venv }
Step 3 $stages[2] 'torch(CPU 版)を入れられませんでした。回線を確かめてもう一度' { & $UvCommand pip install --python $venvPy torch --index-url $cpuIndex }
Step 4 $stages[3] '部品を入れられませんでした' { & $UvCommand pip install --python $venvPy -r requirements.txt }
Step 5 $stages[4] 'この道具を入れられませんでした' { & $UvCommand pip install --python $venvPy -e . --no-deps }
Step 6 $stages[5] '検索用のモデルを落とせませんでした。回線を確かめてもう一度' {
    & $venvPy -c "from ragkit.embed import get_embedder; e = get_embedder(); print('model ok dim=', e.dim)"
}
Write-Host "[7/7] $($stages[6])"
Write-Host 'できました。次: SETUP の 7(pc.ps1 start)'
exit 0
