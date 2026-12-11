<#
.SYNOPSIS
  Auto PC Setup の T3: API キー・トークンを、本人がユーザー環境変数に入れる。
  入力は画面に出ない(Read-Host -AsSecureString)。値はログ・画面・ファイルに残さない。
  入れてよい名前はカタログの env_rules.allowed_names だけ。ANTHROPIC_API_KEY は入れない(Claude Code が従量課金に切り替わるため)。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_env.ps1 -List               # 入っているか(ある/無い)だけを出す
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_env.ps1 -Name GEMINI_API_KEY # 本人が貼り付ける(画面に出ない)
#>
param(
    [string]$Name = '',
    [switch]$List,
    [string]$Catalog = ''
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

if (-not $Catalog) {
    foreach ($c in @((Join-Path $PSScriptRoot '..\src\autopilot\pcsetup\catalog.json'), (Join-Path $PSScriptRoot 'catalog.json'))) {
        if (Test-Path -LiteralPath $c) { $Catalog = $c; break }
    }
}
if (-not $Catalog) { Write-Host 'カタログ(catalog.json)が見つかりません。-Catalog で場所を渡してください。'; exit 2 }
$cat = [System.IO.File]::ReadAllText((Resolve-Path -LiteralPath $Catalog).Path, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
$allowed = @($cat.env_rules.allowed_names)
$never = @($cat.env_rules.never_set)

function Test-Set([string]$n) {
    return -not [string]::IsNullOrEmpty([Environment]::GetEnvironmentVariable($n, 'User'))
}

if ($List -or -not $Name) {
    Write-Host '== ユーザー環境変数(値は出しません) =='
    foreach ($n in $allowed) {
        $s = if (Test-Set $n) { '[ある]' } else { '[無い]' }
        Write-Host ("  {0} {1}" -f $s, $n)
    }
    foreach ($n in $never) {
        if (Test-Set $n) { Write-Host ("  [注意] {0} が入っています。Claude Code が従量課金で動きます。本人と相談して消してください。" -f $n) }
    }
    if (-not $Name) { Write-Host ''; Write-Host '入れるとき: -Name <名前>'; }
    exit 0
}

if ($never -contains $Name) {
    Write-Host "$Name は入れません(Claude Code はサブスクのログインで動かします)。"
    exit 1
}
if ($allowed -notcontains $Name) {
    Write-Host ("$Name はカタログに無い名前です。入れてよい名前: " + ($allowed -join ', '))
    exit 1
}
if (Test-Set $Name) {
    $a = Read-Host "$Name はもう入っています。置き換えますか? (はい/いいえ)"
    if ($null -eq $a -or $a.Trim() -ne 'はい') { Write-Host '止めました。変えていません。'; exit 1 }
}

Write-Host "$Name の値を貼り付けて Enter(画面には出ません。Claude は見ません)。"
$sec = Read-Host -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try {
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    if ([string]::IsNullOrWhiteSpace($plain)) { Write-Host '空でした。変えていません。'; exit 1 }
    [Environment]::SetEnvironmentVariable($Name, $plain.Trim(), 'User')
} finally {
    $plain = $null
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    $sec.Dispose()
}
Write-Host "$Name を入れました(長さ・値は出しません)。新しく開いた画面から効きます。"
exit 0
