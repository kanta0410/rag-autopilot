<#
.SYNOPSIS
  客の PC に USB で持っていく道具一式(ai-setup-kit.zip)を作る。作る人の PC で回す。
  入れるのは下の許可リストのファイルだけ(RAG の本体・資料・設定・秘密は入らない)。
  入れる前に、メールアドレスの形と -ForbidWords の言葉(客先の名前など。ファイルには残さない)が無いかを調べ、あれば作らない。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_pack.ps1 -OutDir 'G:\マイドライブ\20261212_訪問'
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_pack.ps1 -OutDir D:\ -ForbidWords 'ある会社','ある人'
#>
param(
    [Parameter(Mandatory = $true)][string]$OutDir,
    [string[]]$ForbidWords = @(),
    [string]$Name = 'ai-setup-kit.zip'
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
function Get-Sha256([string]$p) {
    # Get-FileHash は、PowerShell 7 から 5.1 を起こすとモジュールの道が混ざって見つからないことがあるので .NET で計る
    $s = [System.IO.File]::OpenRead($p)
    try { return ([BitConverter]::ToString([System.Security.Cryptography.SHA256]::Create().ComputeHash($s)) -replace '-', '') } finally { $s.Dispose() }
}
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$ForbidWords = @($ForbidWords | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })

$allow = @(
    'START.md',
    'docs\CLAUDE_CODE_INSTALL.md', 'docs\PC_CHECK.md', 'docs\AUTO_PC_SETUP.md', 'docs\AUTO_PC_SETUP_CHROME.md',
    'scripts\pc_ai_run.ps1', 'scripts\pc_ai_inspect.ps1', 'scripts\pc_ai_doctor.ps1', 'scripts\pc_ai_backup.ps1',
    'scripts\pc_ai_restore.ps1', 'scripts\pc_ai_workspace.ps1', 'scripts\pc_ai_env.ps1',
    'src\autopilot\pcsetup\catalog.json',
    'templates\ai-setup\CLAUDE.md', 'templates\ai-setup\dot-claude\settings.json', 'templates\ai-setup\gitignore.txt'
)
$email = '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
$problems = @()
foreach ($rel in $allow) {
    $p = Join-Path $repo $rel
    if (-not (Test-Path -LiteralPath $p)) { $problems += "無い: $rel"; continue }
    $text = [System.IO.File]::ReadAllText($p, [System.Text.Encoding]::UTF8)
    if ($text -match $email) { $problems += "メールアドレスの形がある: $rel" }
    foreach ($w in $ForbidWords) { if ($text.Contains($w)) { $problems += "入れてはいけない言葉がある: $rel" } }
    if ($text -match '(?i)(sk-ant-|ghp_|github_pat_|AIza[0-9A-Za-z_-]{20})') { $problems += "キーの形がある: $rel" }
}
if ($problems.Count) { $problems | ForEach-Object { Write-Host "× $_" }; Write-Host 'zip は作っていません。'; exit 2 }
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Force -Path $OutDir | Out-Null }

$stage = Join-Path ([System.IO.Path]::GetTempPath()) ('ai-setup-kit-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    foreach ($rel in $allow) {
        $to = Join-Path $stage $rel
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to) | Out-Null
        Copy-Item -LiteralPath (Join-Path $repo $rel) -Destination $to
    }
    $commit = ''
    try { $commit = (& git -C $repo rev-parse --short HEAD 2>$null | Out-String).Trim() } catch { }
    $ver = "ai-setup-kit`nmade $(Get-Date -Format s)`ncommit $commit`nfiles $($allow.Count)`n"
    [System.IO.File]::WriteAllText((Join-Path $stage 'VERSION.txt'), $ver, (New-Object System.Text.UTF8Encoding($false)))
    $zip = Join-Path $OutDir $Name
    $tmpZip = Join-Path ([System.IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N') + '.zip')
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory($stage, $tmpZip)
    if (Test-Path -LiteralPath $zip) {   # 前の zip は上書きせず、名前を変えて残す
        Rename-Item -LiteralPath $zip -NewName ($Name -replace '\.zip$', ('_old_' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip'))
    }
    Move-Item -LiteralPath $tmpZip -Destination $zip
    $hash = (Get-Sha256 $zip)
    [System.IO.File]::WriteAllText(($zip + '.sha256.txt'), "$hash  $Name`n", (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "作りました: $zip($([math]::Round((Get-Item -LiteralPath $zip).Length / 1KB)) KB・$($allow.Count + 1) ファイル・commit $commit)"
    Write-Host "SHA256: $hash"
} finally {
    # 自分がこの回に作った一時フォルダだけを片づける
    if ($stage -like (Join-Path ([System.IO.Path]::GetTempPath()) 'ai-setup-kit-*')) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
}
exit 0
