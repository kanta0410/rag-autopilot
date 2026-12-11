<#
.SYNOPSIS
  pc_ai_backup.ps1 の控えから戻す。既定は dry-run(今と控えの違いを出すだけ)。
  -Apply で: ユーザーの PATH と、値を控えた環境変数を控えの値に戻し、設定ファイルを控えで上書きする。
  上書きの前に、今の値とファイルを <控え>\before_restore_<日時>\ に控える(戻しを戻せる)。
  控えの後に増えた環境変数は、既定では消さない(一覧に出すだけ)。消すのは -RemoveAdded を付けたときだけ。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_restore.ps1 -From C:\work\ai-setup\_backup\20261212-100000
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_restore.ps1 -From C:\work\ai-setup\_backup\20261212-100000 -Apply
#>
param(
    [Parameter(Mandatory = $true)][string]$From,
    [switch]$Apply,
    [switch]$RemoveAdded,
    [switch]$IncludeClaudeJson,   # .claude.json は Claude が毎回書き換えるので、既定では戻さない(ログインが巻き戻るため)
    [ValidateSet('User', 'Process')][string]$EnvScope = 'User'   # 試験用に Process を選べる
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
function Get-Sha256([string]$p) {
    # Get-FileHash は、PowerShell 7 から 5.1 を起こすとモジュールの道が混ざって見つからないことがあるので .NET で計る
    $s = [System.IO.File]::OpenRead($p)
    try { return ([BitConverter]::ToString([System.Security.Cryptography.SHA256]::Create().ComputeHash($s)) -replace '-', '') } finally { $s.Dispose() }
}

$envFile = Join-Path $From 'env_user.json'
$manFile = Join-Path $From 'manifest.json'
if (-not (Test-Path -LiteralPath $envFile) -or -not (Test-Path -LiteralPath $manFile)) {
    Write-Host "控えが見つかりません: $From(env_user.json と manifest.json があるフォルダを渡してください)"
    exit 2
}
$saved = [System.IO.File]::ReadAllText($envFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
$man = [System.IO.File]::ReadAllText($manFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
$SecretName = [string]$man.secret_names_rule
if (-not $SecretName) { $SecretName = '(KEY|TOKEN|SECRET|PASSW)' }

$now = [Environment]::GetEnvironmentVariables($EnvScope)
$savedNames = @{}
$plan = @()
foreach ($v in @($saved.vars)) {
    $savedNames[$v.name.ToUpper()] = $true
    if ($v.secret) {
        $plan += [pscustomobject]@{ op = 'keep'; name = $v.name; note = '秘密らしい名前なので値を控えていない → 触らない' }
        continue
    }
    $cur = $null
    if ($now.Contains($v.name)) { $cur = [string]$now[$v.name] }
    if ($cur -ne [string]$v.value) {
        $op = if ($null -eq $cur) { 'add_back' } else { 'set' }
        $plan += [pscustomobject]@{ op = $op; name = $v.name; note = $(if ($op -eq 'add_back') { '控えの後に消えた → 戻す' } else { '値が変わった → 控えの値に戻す' }) }
    }
}
foreach ($name in @($now.Keys)) {
    if (-not $savedNames.ContainsKey(([string]$name).ToUpper())) {
        $note = if ($RemoveAdded) { '控えの後に増えた → 消す(-RemoveAdded)' } else { '控えの後に増えた → 触らない(消すなら -RemoveAdded)' }
        $plan += [pscustomobject]@{ op = $(if ($RemoveAdded) { 'remove' } else { 'added' }); name = [string]$name; note = $note }
    }
}
$filePlan = @()
foreach ($f in @($man.files)) {
    if ($f.id -eq 'claude_json' -and -not $IncludeClaudeJson) {
        $filePlan += [pscustomobject]@{ id = $f.id; op = 'keep'; path = $f.original; note = '.claude.json は既定で戻さない(戻すなら -IncludeClaudeJson)' }
        continue
    }
    if (-not $f.existed) {
        $note = if (Test-Path -LiteralPath $f.original) { '控えの時は無かった → 今あるものは触らない' } else { '無い → 何もしない' }
        $filePlan += [pscustomobject]@{ id = $f.id; op = 'keep'; path = $f.original; note = $note }
        continue
    }
    $same = $false
    if (Test-Path -LiteralPath $f.original) { $same = ((Get-Sha256 $f.original) -eq $f.sha256) }
    $filePlan += [pscustomobject]@{ id = $f.id; op = $(if ($same) { 'same' } else { 'restore' }); path = $f.original; note = $(if ($same) { '同じ → 何もしない' } else { '違う → 控えで上書き' }) }
}

Write-Host "== 戻す計画(控え: $From) =="
foreach ($p in $plan) { Write-Host ("  [{0,-8}] {1}  {2}" -f $p.op, $p.name, $p.note) }
foreach ($p in $filePlan) { Write-Host ("  [{0,-8}] {1}  {2}" -f $p.op, $p.path, $p.note) }
$todo = @($plan | Where-Object { $_.op -in 'set', 'add_back', 'remove' }) + @($filePlan | Where-Object { $_.op -eq 'restore' })
if (-not $todo.Count) { Write-Host '戻すものはありません。'; exit 0 }
if (-not $Apply) { Write-Host ''; Write-Host 'dry-run です。何も変えていません。戻すときは -Apply を付けてもう一度。'; exit 0 }

# 戻す前に、今を控える
$pre = Join-Path $From ('before_restore_' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Force -Path $pre | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding($false)
$cur = @()
foreach ($name in @($now.Keys | Sort-Object)) {
    $secret = (([string]$name).ToUpper() -match $SecretName)
    $cur += [ordered]@{ name = [string]$name; secret = $secret; value = $(if ($secret) { $null } else { [string]$now[$name] }) }
}
[System.IO.File]::WriteAllText((Join-Path $pre 'env_user.json'), (([ordered]@{ scope = $EnvScope; vars = $cur }) | ConvertTo-Json -Depth 4), $utf8)

$byName = @{}
foreach ($v in @($saved.vars)) { $byName[$v.name] = $v }
foreach ($p in $plan) {
    switch ($p.op) {
        'set' { [Environment]::SetEnvironmentVariable($p.name, [string]$byName[$p.name].value, $EnvScope) }
        'add_back' { [Environment]::SetEnvironmentVariable($p.name, [string]$byName[$p.name].value, $EnvScope) }
        'remove' {
            if ($p.name.ToUpper() -match $SecretName) { Write-Host "  $($p.name) は秘密らしい名前なので消しません(本人が 設定 → 環境変数 で)"; continue }
            [Environment]::SetEnvironmentVariable($p.name, $null, $EnvScope)
        }
    }
}
foreach ($p in ($filePlan | Where-Object { $_.op -eq 'restore' })) {
    $f = @($man.files | Where-Object { $_.id -eq $p.id })[0]
    if (Test-Path -LiteralPath $f.original) { Copy-Item -LiteralPath $f.original -Destination (Join-Path $pre ($f.id + '.now')) }
    $parent = Split-Path -Parent $f.original
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    Copy-Item -LiteralPath $f.copy -Destination $f.original -Force
}
Write-Host ''
Write-Host "戻しました($($todo.Count) 件)。戻す前の状態は $pre にあります。新しく開いた画面から効きます。"
exit 0
