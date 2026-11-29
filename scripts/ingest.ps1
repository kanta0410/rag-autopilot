<#
.SYNOPSIS
  PDF のフォルダを取り込み（チャンク → 埋め込み → data\rag.db）、続けてチャンクの確認を出す。DB は毎回作り直す。
.EXAMPLE
  powershell -File scripts\ingest.ps1 -PdfDir data\pdf
  powershell -File scripts\ingest.ps1 -Sample        # 架空の例 PDF を作って取り込む（動作確認）
  $env:RAGKIT_DOMAIN = 'domain\domain.yaml'          # 自分のドメイン設定（無ければ domain\example.yaml）
#>
param(
    [string]$PdfDir = 'data\pdf',
    [switch]$Sample,
    [string]$DbPath = 'data\rag.db',
    [string]$Domain
)
. "$PSScriptRoot\_common.ps1"
Set-Location $script:Root

if ($Sample) {
    $PdfDir = 'data\sample_pdf'
    Invoke-RagPython 'tests\fixtures\make_sample_pdf.py' '--out' $PdfDir
}
if (-not (Test-Path $PdfDir)) { throw "PDF フォルダが無い: $PdfDir" }

$extra = @()
if ($Domain) { $extra += @('--domain', $Domain) }
Invoke-RagPython '-m' 'ragkit' '--db' $DbPath @extra 'ingest' '--pdf-dir' $PdfDir
Write-Host ''
Write-Host '--- チャンク確認（警告とサンプル。サンプルは必ず目で読む） ---'
Invoke-RagPython '-m' 'ragkit' '--db' $DbPath @extra 'inspect' | Tee-Object -FilePath 'data\chunk_report.md'
Write-Host ''
Write-Host '全文は data\chunk_report.md / チャンク一覧は data\chunks.jsonl'
