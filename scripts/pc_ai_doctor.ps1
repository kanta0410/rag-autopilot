<#
.SYNOPSIS
  Auto PC Setup の点検(T0)と道具入れ(T1)。カタログ(src\autopilot\pcsetup\catalog.json)を見て、
  入っている・いないを一覧にし、winget などで入れる計画を出す。既定は dry-run(何も変えない)。
  実際に入れるのは -Apply を付けて、計画を見て「はい」と答えたときだけ。
  キー・トークンの中身は読まない。見るのは「あるか・無いか」だけ(環境変数の名前・ファイルの有無・ログインの終了コード)。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_doctor.ps1                     # 点検と計画だけ
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_doctor.ps1 -IncludeOptional    # 任意のものも並べる
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_doctor.ps1 -Apply               # 計画を見て はい → 入れる
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_doctor.ps1 -Apply -Only cursor,ollama
  powershell -File scripts\pc_ai_doctor.ps1 -Json                                       # 機械向け(画面の表は出さない)
#>
param(
    [switch]$Apply,
    [switch]$IncludeOptional,
    [string[]]$Only = @(),
    [switch]$Json,
    [string]$Catalog = '',
    [string]$StateDir = '',
    [string]$WingetCommand = 'winget',   # 試験用: winget の名前を差し替える
    [switch]$Yes                         # pc_ai_run.ps1 が自分の「はい」の後に渡す。手で使うときも計画を見てから
)
$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
# -File で「-Only a,b」と渡すと1つの文字列 "a,b" になるので、ここで分ける
$Only = @($Only | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })

if (-not $Catalog) {
    $cands = @((Join-Path $PSScriptRoot '..\src\autopilot\pcsetup\catalog.json'), (Join-Path $PSScriptRoot 'catalog.json'))
    foreach ($c in $cands) { if (Test-Path -LiteralPath $c) { $Catalog = $c; break } }
}
if (-not $Catalog -or -not (Test-Path -LiteralPath $Catalog)) {
    Write-Host 'カタログ(catalog.json)が見つかりません。-Catalog で場所を渡してください。'
    exit 2
}
$cat = [System.IO.File]::ReadAllText((Resolve-Path -LiteralPath $Catalog).Path, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
if (-not $StateDir) {
    $base = $env:LOCALAPPDATA
    if (-not $base) { $base = [System.IO.Path]::GetTempPath() }
    $StateDir = Join-Path $base 'auto-pc-setup'
}

function Expand-P([string]$p) { return [Environment]::ExpandEnvironmentVariables($p) }

function Test-EnvName([string]$name) {
    # 値は変数に取らず、空でないかだけを返す
    foreach ($scope in 'Process', 'User', 'Machine') {
        if (-not [string]::IsNullOrEmpty([Environment]::GetEnvironmentVariable($name, $scope))) { return $true }
    }
    return $false
}

function Test-Cmd([string]$name) { return [bool](Get-Command $name -ErrorAction SilentlyContinue) }

function Invoke-Quiet([string]$exe, [string[]]$a) {
    # 出力は捨てる(アカウント名やメールを画面に出さない)。終了コードだけを返す
    try { & $exe @a *> $null; return $LASTEXITCODE } catch { return 1 }
}

function Test-Probe([string]$probe) {
    switch ($probe) {
        'uv_python' {
            if (-not (Test-Cmd 'uv')) { return 'missing' }
            if ((Invoke-Quiet 'uv' @('python', 'find', '3.12')) -eq 0) { return 'ok' } else { return 'missing' }
        }
        'wsl_distro' {
            if (-not (Test-Cmd 'wsl.exe')) { return 'missing' }
            try { $o = (& wsl.exe -l -q 2>$null | Out-String) -replace "`0", '' } catch { $o = '' }
            if ($LASTEXITCODE -eq 0 -and $o.Trim()) { return 'ok' } else { return 'missing' }
        }
        'gh_auth' {
            if (-not (Test-Cmd 'gh')) { return 'missing' }
            if ((Invoke-Quiet 'gh' @('auth', 'status')) -eq 0) { return 'ok' } else { return 'missing' }
        }
        'claude_auth' {
            if (-not (Test-Cmd 'claude')) { return 'missing' }
            if ((Invoke-Quiet 'claude' @('auth', 'status')) -eq 0) { return 'ok' } else { return 'missing' }
        }
        'git_identity' {
            if (-not (Test-Cmd 'git')) { return 'missing' }
            $n = (& git config --global user.name 2>$null | Out-String).Trim()
            $m = (& git config --global user.email 2>$null | Out-String).Trim()
            $ok = [bool]($n -and $m)
            $n = $null; $m = $null
            if ($ok) { return 'ok' } else { return 'missing' }
        }
        'env_keys' {
            foreach ($n in $cat.env_rules.allowed_names) { if (Test-EnvName $n) { return 'ok' } }
            return 'missing'
        }
        default { return 'unknown' }
    }
}

function Get-Status($item) {
    $d = $item.detect
    if (-not $d) { return 'unknown' }
    if ($d.probe) { return (Test-Probe $d.probe) }
    foreach ($c in @($d.commands)) { if ($c -and (Test-Cmd $c)) { return 'ok' } }
    foreach ($p in @($d.paths)) { if ($p -and (Test-Path -LiteralPath (Expand-P $p))) { return 'ok' } }
    foreach ($p in @($d.files)) { if ($p -and (Test-Path -LiteralPath (Expand-P $p))) { return 'ok' } }   # 有無だけ。開かない
    foreach ($x in @($d.appx)) {   # Store(MSIX)で入ったアプリ
        if ($x) { try { if (Get-AppxPackage -Name $x -ErrorAction Stop) { return 'ok' } } catch { } }
    }
    foreach ($e in @($d.env)) { if ($e -and (Test-EnvName $e)) { return 'ok' } }
    return 'missing'
}

function Get-InstallCommand($item) {
    $i = $item.install
    if (-not $i) { return $null }
    switch ($i.method) {
        'winget' { return "$WingetCommand install --id $($i.winget_id) -e --source winget --accept-package-agreements --accept-source-agreements" }
        'uv_python' { return "uv python install $($i.version)" }
        'claude_script' { return 'irm https://claude.ai/install.ps1 | iex' }
        'npm_global' { return "npm install -g $($i.package)" }
        'uv_tool' { return "uv tool install `"$($i.package)`"" }
        default { return $null }
    }
}
$order = @{ winget = 0; uv_python = 1; claude_script = 2; npm_global = 3; uv_tool = 3; manual = 9 }

# ---- T0 点検 ----
$rows = @()
foreach ($it in $cat.items) {
    $st = Get-Status $it
    $rows += [pscustomobject]@{ id = $it.id; name = $it.name; kind = $it.kind; stage = $it.stage; required = [bool]$it.required;
        status = $st; minutes = [int]$it.minutes; url = $it.url }
}
$want = {
    param($r)
    if ($Only.Count -gt 0) { return ($Only -contains $r.id) }
    return ($r.required -or $IncludeOptional)
}
$plan = @()
$manual = @()
foreach ($it in $cat.items) {
    $r = $rows | Where-Object { $_.id -eq $it.id }
    if ($it.kind -ne 'tool' -or $r.status -eq 'ok' -or -not (& $want $r)) { continue }
    $cmd = Get-InstallCommand $it
    $m = if ($it.install) { $it.install.method } else { 'manual' }
    if ($cmd) { $plan += [pscustomobject]@{ id = $it.id; method = $m; command = $cmd; rank = $order[$m] } }
    else { $manual += [pscustomobject]@{ id = $it.id; hint = $it.install.command_hint; url = $it.url } }
}
$plan = @($plan | Sort-Object rank, id)
$todo = @($rows | Where-Object { $_.status -ne 'ok' -and (& $want $_) })
$summary = [ordered]@{
    ok = @($rows | Where-Object { $_.status -eq 'ok' }).Count
    missing = @($rows | Where-Object { $_.status -eq 'missing' }).Count
    unknown = @($rows | Where-Object { $_.status -eq 'unknown' }).Count
    todo_minutes = [int](($todo | Measure-Object -Property minutes -Sum).Sum)
    apply = [bool]$Apply
}

if ($Json -and -not $Apply) {
    [ordered]@{ catalog_version = $cat.version; items = $rows; plan = @($plan | Select-Object id, method, command);
        manual = $manual; summary = $summary } | ConvertTo-Json -Depth 5
    exit 0
}

$label = @{ ok = '[ある]'; missing = '[無い]'; unknown = '[?  ]' }
foreach ($kind in 'tool', 'account', 'setting') {
    $title = @{ tool = '道具'; account = 'アカウント'; setting = 'ログインと設定' }[$kind]
    Write-Host "== $title =="
    foreach ($r in ($rows | Where-Object { $_.kind -eq $kind })) {
        $req = if ($r.required) { '必須' } else { '任意' }
        Write-Host ("  {0} {1} {2,-16} {3}" -f $label[$r.status], $req, $r.id, $r.name)
    }
}
Write-Host ''
Write-Host ("ある {0} / 無い {1} / ローカルでは分からない {2}。残りの所要 約 {3} 分〔推定〕" -f $summary.ok, $summary.missing, $summary.unknown, $summary.todo_minutes)
Write-Host '([?] はアカウントの有無が手元では分からないもの。Chrome の台本で本人と確かめる)'
Write-Host ''
if ($plan.Count -eq 0 -and $manual.Count -eq 0) {
    Write-Host '入れる道具はありません。'
    exit 0
}
Write-Host '== 入れる計画(この順) =='
$n = 0
foreach ($p in $plan) { $n++; Write-Host ("  {0}. {1,-14} {2}" -f $n, $p.id, $p.command) }
foreach ($m in $manual) { Write-Host ("  手で: {0,-12} {1} {2}" -f $m.id, $m.hint, $m.url) }

if (-not $Apply) {
    Write-Host ''
    Write-Host 'dry-run です。何も入れていません。入れるときは -Apply を付けてもう一度。'
    exit 0
}

# ---- T1 道具を入れる(同意の後だけ) ----
Write-Host ''
# winget が無いのに winget の計画があるときは、途中まで入って止まるのを避けて、先に止める
if (@($plan | Where-Object { $_.method -eq 'winget' }).Count -and -not (Get-Command $WingetCommand -ErrorAction SilentlyContinue)) {
    Write-Host 'winget が見つかりません。Microsoft Store で「アプリ インストーラー」を更新してから、もう一度。何も入れていません。'
    exit 4
}
$elevated = $false
try { $elevated = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch { }
if ($elevated) { Write-Host '注意: 管理者として開いています。道具が「この PC の全員」向けに入ります。ふだんの画面で回すのがおすすめです。' }
Write-Host '上の計画で入れます。winget のパッケージの使用許諾への同意を含みます。管理者の許可(UAC)が出たら本人が押します。'
if (-not $Yes) {
    $a = Read-Host '入れてよいですか? (はい/いいえ)'
    if ($null -eq $a -or $a.Trim() -ne 'はい') { Write-Host '止めました。何も入れていません。'; exit 1 }
}

# 入れる道具(子のプロセス)には、_API_KEY で終わる環境変数を渡さない(値は読まない)
foreach ($k in @(Get-ChildItem Env: | Where-Object { $_.Name.ToUpper().EndsWith('_API_KEY') } | ForEach-Object { $_.Name })) {
    Remove-Item -LiteralPath "Env:$k" -ErrorAction SilentlyContinue
}
New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
$statePath = Join-Path $StateDir 'state.json'
$done = @{}
if (Test-Path -LiteralPath $statePath) {
    try { $prev = [System.IO.File]::ReadAllText($statePath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
          foreach ($x in @($prev.results)) { $done[$x.id] = $x } } catch { }
}
function Update-PathFromRegistry {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Save-State {
    $obj = [ordered]@{ updated = (Get-Date).ToString('s'); results = @($done.Values) }
    [System.IO.File]::WriteAllText($statePath, ($obj | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
}
$fail = 0
$n = 0
$lastRank = -1
foreach ($p in $plan) {
    $n++
    if ($lastRank -ge 0 -and $p.rank -ne $lastRank) { Update-PathFromRegistry }   # winget の後、新しい道具が見えるように
    $lastRank = $p.rank
    Write-Host ("[{0}/{1}] {2}" -f $n, $plan.Count, $p.id)
    switch ($p.method) {
        'winget' { & $WingetCommand install --id ($cat.items | Where-Object { $_.id -eq $p.id }).install.winget_id -e --source winget --accept-package-agreements --accept-source-agreements; $code = $LASTEXITCODE }
        'claude_script' {
            # 公式の入れ方(https://code.claude.com/docs/en/setup)。別の PowerShell で回す(中で exit しても doctor が止まらない)
            $psExe = (Get-Process -Id $PID).Path
            & $psExe -NoProfile -ExecutionPolicy Bypass -Command 'irm https://claude.ai/install.ps1 | iex'
            $code = 1
            $bin = Join-Path $env:USERPROFILE '.local\bin'
            if (Test-Path -LiteralPath (Join-Path $bin 'claude.exe')) {
                $code = 0
                # 公式の置き場がユーザーの PATH に無ければ足す(変える前の PATH は pc_ai_backup.ps1 が控えている)
                $up = [string][Environment]::GetEnvironmentVariable('Path', 'User')
                if (-not (@($up -split ';' | ForEach-Object { $_.TrimEnd('\') }) -contains $bin)) {
                    [Environment]::SetEnvironmentVariable('Path', ($up.TrimEnd(';') + ';' + $bin).TrimStart(';'), 'User')
                    Write-Host "  ユーザーの PATH に $bin を足しました"
                }
            } elseif (Get-Command claude -ErrorAction SilentlyContinue) { $code = 0 }
        }
        default {
            $parts = $p.command -split ' '
            $exe = $parts[0]; $rest = @($parts | Select-Object -Skip 1 | ForEach-Object { $_.Trim('"') })
            & $exe @rest; $code = $LASTEXITCODE
        }
    }
    if ($code -ne 0) {
        # winget は「もう入っている」「再起動で仕上がる」でも 0 以外を返す。入ったかどうかは、もう一度見て決める
        Update-PathFromRegistry
        $item = $cat.items | Where-Object { $_.id -eq $p.id } | Select-Object -First 1
        if ($item -and (Get-Status $item) -eq 'ok') { Write-Host "  終了コード $code でしたが、入っているのを確かめました"; $code = 0 }
    }
    $ok = ($code -eq 0)
    if (-not $ok) { $fail++; Write-Host "  失敗(終了コード $code)。もう一度 -Apply で、ここから続きます。" }
    $done[$p.id] = [pscustomobject]@{ id = $p.id; ok = $ok; code = $code; time = (Get-Date).ToString('s') }
    Save-State
}
Update-PathFromRegistry
Write-Host ''
Write-Host "終わりました(失敗 $fail 件)。新しい画面(Windows Terminal)を開いて、もう一度 doctor を回してください(T4)。"
Write-Host "記録: $statePath(キーや値は書いていません)"
if ($fail -gt 0) { exit 3 }
exit 0
