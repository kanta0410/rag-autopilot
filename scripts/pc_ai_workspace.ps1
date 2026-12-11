<#
.SYNOPSIS
  作業場を1フォルダ(既定 C:\work\ai-setup)に作る。既定は dry-run。-Apply で作る。
  中身: projects\・logs\・CLAUDE.md(Claude Code へのルール)・.claude\settings.json(deny の決まり)・.gitignore・目印。
  あるファイルは上書きしない(「既にある・触らない」と出す)。フォルダの外には何も書かない。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_workspace.ps1             # 何を作るかを見る
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_workspace.ps1 -Apply      # 作る
  cd C:\work\ai-setup; claude                                                        # この作業場で Claude Code を開く
#>
param(
    [string]$Root = 'C:\work\ai-setup',
    [switch]$Apply,
    [string]$Template = ''
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

function Test-SafeRoot([string]$p) {
    # 作業場にしてはいけない場所を断る(ドライブ直下・Windows・Program Files・ユーザーのホームそのもの など)
    if (-not [System.IO.Path]::IsPathRooted($p)) { return '絶対パスで渡してください(例 C:\work\ai-setup)' }
    if ($p -match '^\\\\') { return 'ネットワークの場所は使えません' }
    $full = [System.IO.Path]::GetFullPath($p).TrimEnd('\')
    $parts = @($full.Split('\') | Where-Object { $_ })
    if ($parts.Count -lt 2) { return 'ドライブの直下は使えません。C:\work\ai-setup のように1段下げてください' }
    $bad = @($env:SystemRoot, $env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:ProgramData, $env:USERPROFILE, (Split-Path -Parent $env:USERPROFILE),
        (Join-Path $env:USERPROFILE 'Desktop'), (Join-Path $env:USERPROFILE 'Documents'), (Join-Path $env:USERPROFILE 'OneDrive'), (Join-Path $env:USERPROFILE '.claude')) | Where-Object { $_ }
    foreach ($b in $bad) {
        $bb = [System.IO.Path]::GetFullPath($b).TrimEnd('\')
        if ($full -ieq $bb) { return "$full はふだんの場所なので、作業場にしません" }
        if ($full.StartsWith($bb + '\', [System.StringComparison]::OrdinalIgnoreCase) -and ($bb -ieq $env:SystemRoot -or $bb -ieq $env:ProgramFiles -or $bb -ieq ${env:ProgramFiles(x86)})) {
            return "$full は Windows かアプリの場所の中なので、作業場にしません"
        }
    }
    try { $drive = New-Object System.IO.DriveInfo($full.Substring(0, 1)); if ($drive.DriveType -ne 'Fixed') { return 'USB などの取り外せるドライブは作業場にしません' } } catch { }
    return ''
}

$why = Test-SafeRoot $Root
if ($why) { Write-Host "作れません: $why"; exit 2 }
$Root = [System.IO.Path]::GetFullPath($Root).TrimEnd('\')
if (-not $Template) {
    foreach ($c in @((Join-Path $PSScriptRoot '..\templates\ai-setup'), (Join-Path $PSScriptRoot 'templates\ai-setup'))) {
        if (Test-Path -LiteralPath $c) { $Template = (Resolve-Path -LiteralPath $c).Path; break }
    }
}
if (-not $Template -or -not (Test-Path -LiteralPath (Join-Path $Template 'dot-claude\settings.json'))) {
    Write-Host 'ひな形(templates\ai-setup)が見つかりません。-Template で場所を渡してください。'
    exit 2
}

$dirs = @($Root, (Join-Path $Root 'projects'), (Join-Path $Root 'logs'), (Join-Path $Root '.claude'))
$copies = @(
    @{ from = (Join-Path $Template 'CLAUDE.md'); to = (Join-Path $Root 'CLAUDE.md') },
    @{ from = (Join-Path $Template 'dot-claude\settings.json'); to = (Join-Path $Root '.claude\settings.json') },
    @{ from = (Join-Path $Template 'gitignore.txt'); to = (Join-Path $Root '.gitignore') }
)
$marker = Join-Path $Root '.ai-setup-root'

Write-Host "== 作業場: $Root =="
foreach ($d in $dirs) { Write-Host ("  フォルダ {0}  {1}" -f $(if (Test-Path -LiteralPath $d) { '[既にある]' } else { '[作る]    ' }), $d) }
foreach ($c in $copies) { Write-Host ("  ファイル {0}  {1}" -f $(if (Test-Path -LiteralPath $c.to) { '[既にある・触らない]' } else { '[作る]    ' }), $c.to) }
Write-Host '  Claude Code の決まり(.claude\settings.json): 削除系のコマンド・.env と鍵と _backup の読み取り・作業場の外への書き込み(ファイルの道具)を止める。bypass モードは使えない'
if (-not $Apply) {
    Write-Host ''
    Write-Host 'dry-run です。何も作っていません。作るときは -Apply を付けてもう一度。'
    exit 0
}

foreach ($d in $dirs) { if (-not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Path $d | Out-Null } }
$made = 0
foreach ($c in $copies) {
    if (Test-Path -LiteralPath $c.to) { continue }
    Copy-Item -LiteralPath $c.from -Destination $c.to
    $made++
}
if (-not (Test-Path -LiteralPath $marker)) {
    [System.IO.File]::WriteAllText($marker, ("ai-setup workspace`ncreated " + (Get-Date).ToString('s') + "`n"), (New-Object System.Text.UTF8Encoding($false)))
}
Write-Host ''
Write-Host "作りました(新しいファイル $made 件。あったものは触っていません)。"
Write-Host "次: 新しい PowerShell で  cd $Root ; claude"
exit 0
