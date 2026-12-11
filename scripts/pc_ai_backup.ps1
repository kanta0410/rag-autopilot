<#
.SYNOPSIS
  変える前の控えを取る。既定は dry-run(何を・どこに控えるかを出すだけ)。-Apply で控えを書く。
  控えるもの: ユーザー環境変数(PATH を含む)・マシンの PATH(参考)・入っているアプリの一覧・
  git / Claude Code の既存の設定ファイル(.gitconfig・.claude\settings.json・.claude\CLAUDE.md・.claude.json)。
  書く場所は <Root>\_backup\<日時>\ だけ。ほかの場所は変えない・消さない。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_backup.ps1                       # 何を控えるかを見る
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_backup.ps1 -Apply                # C:\work\ai-setup\_backup\<日時>\ に控える
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_restore.ps1 -From <控えのフォルダ>  # 戻す(既定は見るだけ)
.NOTES
  名前に KEY・TOKEN・SECRET・PASSWORD などを含む環境変数は、値を控えない(名前と「あった」だけ)。
  システムの復元ポイントは作らない(管理者が要る・1日1回まで)。作るなら本人が管理者の PowerShell で:
    Checkpoint-Computer -Description "AI setup" -RestorePointType MODIFY_SETTINGS
#>
param(
    [string]$Root = 'C:\work\ai-setup',
    [switch]$Apply,
    [ValidateSet('User', 'Process')][string]$EnvScope = 'User',   # 試験用に Process を選べる
    [string]$HomeDir = $env:USERPROFILE                            # 試験用
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
function Get-Sha256([string]$p) {
    # Get-FileHash は、PowerShell 7 から 5.1 を起こすとモジュールの道が混ざって見つからないことがあるので .NET で計る
    $s = [System.IO.File]::OpenRead($p)
    try { return ([BitConverter]::ToString([System.Security.Cryptography.SHA256]::Create().ComputeHash($s)) -replace '-', '') } finally { $s.Dispose() }
}

$SecretName = '(KEY|TOKEN|SECRET|PASS|PWD|CREDENTIAL|AUTH|WEBHOOK|COOKIE|SESSION|PRIVATE|DSN|CONN|_PAT$|_URL$|_URI$)'
$files = @(
    @{ id = 'gitconfig'; path = (Join-Path $HomeDir '.gitconfig') },
    @{ id = 'claude_settings'; path = (Join-Path $HomeDir '.claude\settings.json') },
    @{ id = 'claude_md'; path = (Join-Path $HomeDir '.claude\CLAUDE.md') },
    @{ id = 'claude_json'; path = (Join-Path $HomeDir '.claude.json') }
)
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$dest = Join-Path (Join-Path $Root '_backup') $stamp

Write-Host '== 控え(バックアップ) =='
Write-Host "  書く場所: $dest"
Write-Host "  ユーザー環境変数($EnvScope)と PATH。秘密らしい名前は値を控えない(名前だけ)"
Write-Host '  マシンの PATH(参考・戻さない)と、入っているアプリの一覧(レジストリから読むだけ)'
foreach ($f in $files) {
    $s = if (Test-Path -LiteralPath $f.path) { 'ある → 写す' } else { '無い' }
    Write-Host ("  {0,-16} {1}" -f $f.id, $s)
}
Write-Host '  システムの復元ポイント: 作らない(提案だけ。管理者の PowerShell で Checkpoint-Computer -Description "AI setup")'
if (-not $Apply) {
    Write-Host ''
    Write-Host 'dry-run です。何も書いていません。控えるときは -Apply を付けてもう一度。'
    exit 0
}

New-Item -ItemType Directory -Force -Path (Join-Path $dest 'files') | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding($false)

# ユーザー環境変数
$vars = @()
$all = [Environment]::GetEnvironmentVariables($EnvScope)
foreach ($name in @($all.Keys | Sort-Object)) {
    $secret = ($name.ToUpper() -match $SecretName)
    $val = $null
    if (-not $secret) { $val = [string]$all[$name] }
    $vars += [ordered]@{ name = [string]$name; secret = $secret; value = $val }
}
$all = $null
$envObj = [ordered]@{ scope = $EnvScope; when = (Get-Date).ToString('s'); vars = $vars }
[System.IO.File]::WriteAllText((Join-Path $dest 'env_user.json'), ($envObj | ConvertTo-Json -Depth 4), $utf8)
[System.IO.File]::WriteAllText((Join-Path $dest 'path_user.txt'), ([string][Environment]::GetEnvironmentVariable('Path', $EnvScope)), $utf8)
[System.IO.File]::WriteAllText((Join-Path $dest 'path_machine.txt'), ([string][Environment]::GetEnvironmentVariable('Path', 'Machine')), $utf8)

# 入っているアプリ(名前と版だけ)
$apps = @()
foreach ($k in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*') {
    try { $apps += @(Get-ItemProperty -Path $k -ErrorAction Stop | Where-Object { $_.DisplayName } | ForEach-Object { "{0}`t{1}" -f $_.DisplayName, $_.DisplayVersion }) } catch { }
}
[System.IO.File]::WriteAllText((Join-Path $dest 'installed_apps.tsv'), (($apps | Sort-Object -Unique) -join "`n"), $utf8)

# 設定ファイル(中身は読まない。そのまま写して、ハッシュだけ記録する)
$copied = @()
foreach ($f in $files) {
    if (-not (Test-Path -LiteralPath $f.path)) { $copied += [ordered]@{ id = $f.id; original = $f.path; existed = $false }; continue }
    $to = Join-Path (Join-Path $dest 'files') ($f.id + '.bak')
    Copy-Item -LiteralPath $f.path -Destination $to
    $copied += [ordered]@{ id = $f.id; original = $f.path; existed = $true; copy = $to; sha256 = (Get-Sha256 $to) }
}
$man = [ordered]@{ tool = 'pc_ai_backup'; version = 1; when = (Get-Date).ToString('s'); root = $Root; env_scope = $EnvScope
    secret_names_rule = $SecretName; files = $copied
    restore = "powershell -ExecutionPolicy Bypass -File pc_ai_restore.ps1 -From `"$dest`"" }
[System.IO.File]::WriteAllText((Join-Path $dest 'manifest.json'), ($man | ConvertTo-Json -Depth 4), $utf8)

$readme = @"
# 控え $stamp

- env_user.json : ユーザー環境変数($EnvScope)。秘密らしい名前は値なし(secret=true)
- path_user.txt / path_machine.txt : PATH(マシンの方は参考。戻さない)
- installed_apps.tsv : 入っていたアプリの名前と版
- files\ : .gitconfig・.claude\settings.json・.claude\CLAUDE.md・.claude.json の写し(あったものだけ)

## 戻す
1. 見るだけ: powershell -ExecutionPolicy Bypass -File <kit>\scripts\pc_ai_restore.ps1 -From "$dest"
2. 戻す    : 上に -Apply を付ける(今の値は、戻す前にこのフォルダの before_restore_<日時>\ に控える)
3. 入れたアプリを外す: 設定 → アプリ → インストールされているアプリ(installed_apps.tsv と見比べる)
4. Windows ごと戻す: 復元ポイントを作ってあれば「システムの復元」(rstrui.exe)
"@
[System.IO.File]::WriteAllText((Join-Path $dest 'RESTORE.md'), $readme, (New-Object System.Text.UTF8Encoding($true)))

Write-Host ''
Write-Host ("控えました: {0}(環境変数 {1} 件・アプリ {2} 件・ファイル {3} 件)" -f $dest, $vars.Count, @($apps | Sort-Object -Unique).Count, @($copied | Where-Object { $_.existed }).Count)
Write-Host "戻し方: $dest\RESTORE.md"
exit 0
