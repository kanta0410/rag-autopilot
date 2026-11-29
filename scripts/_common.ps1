# 共通の道具（各スクリプトが . "$PSScriptRoot\_common.ps1" で読む）
$ErrorActionPreference = 'Stop'
$script:Root = Split-Path -Parent $PSScriptRoot
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Get-RagPython {
    $venv = Join-Path $script:Root '.venv\Scripts\python.exe'
    if (Test-Path $venv) { return $venv }
    throw ".venv が無い。先に scripts\setup.ps1 を実行してください。"
}

function Invoke-RagPython {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$PyArgs)
    $py = Get-RagPython
    & $py @PyArgs
    if ($LASTEXITCODE -ne 0) { throw "python が失敗しました（終了コード $LASTEXITCODE）: $($PyArgs -join ' ')" }
}

# claude 本体を探す。npm の shim（claude.cmd）より、その奥の claude.exe を優先する（引数の引用が壊れないため）
function Get-ClaudeExe {
    if ($env:RAGKIT_CLAUDE_EXE) { return $env:RAGKIT_CLAUDE_EXE }   # 試験用: 偽の claude に差し替える
    $cmd = Get-Command claude.cmd -ErrorAction SilentlyContinue
    if ($cmd) {
        $exe = Join-Path (Split-Path $cmd.Source) 'node_modules\@anthropic-ai\claude-code\bin\claude.exe'
        if (Test-Path $exe) { return $exe }
    }
    $e = Get-Command claude.exe -ErrorAction SilentlyContinue
    if ($e) { return $e.Source }
    if ($cmd) { return $cmd.Source }
    throw 'claude が見つかりません（Claude Code を入れてください）。'
}

# Windows の引数の引用（CommandLineToArgvW の規則）。Windows PowerShell 5.1 には ArgumentList が無いので自前で組む
function ConvertTo-ArgString([string]$a) {
    if ($a -ne '' -and $a -notmatch '[\s"]') { return $a }   # 空白・引用符が無ければそのまま
    $sb = [System.Text.StringBuilder]::new()
    [void]$sb.Append('"')
    $bs = 0
    foreach ($ch in $a.ToCharArray()) {
        if ($ch -eq [char]92) { $bs++; continue }
        if ($ch -eq '"') { [void]$sb.Append([string]::new([char]92, 2 * $bs + 1)); [void]$sb.Append('"'); $bs = 0; continue }
        if ($bs -gt 0) { [void]$sb.Append([string]::new([char]92, $bs)); $bs = 0 }
        [void]$sb.Append($ch)
    }
    if ($bs -gt 0) { [void]$sb.Append([string]::new([char]92, 2 * $bs)) }
    [void]$sb.Append('"')
    return $sb.ToString()
}

# claude -p "<プロンプト>" <オプション...> の引数文字列を作る。
# 可変長のオプション（--allowedTools など）がプロンプトを飲み込まないよう、プロンプトは -p の直後に置く。
function Get-ClaudeArgString {
    param([string]$Prompt, [string[]]$ClaudeArgs)
    $all = @($ClaudeArgs)
    if ($Prompt) { $all = @($all[0], $Prompt) + @($all | Select-Object -Skip 1) }
    return (($all | ForEach-Object { ConvertTo-ArgString $_ }) -join ' ')
}

# claude -p を子プロセスで起こす。名前が _API_KEY で終わる環境変数は子に渡さない（渡すと API 課金になる）。
# 返り値: @{ ok; exit; text; error; sec }
function Invoke-ClaudeChild {
    param(
        [string]$Prompt,
        [string[]]$ClaudeArgs,
        [string]$WorkDir,
        [int]$TimeoutMin = 30
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = Get-ClaudeExe
    $psi.Arguments = Get-ClaudeArgString -Prompt $Prompt -ClaudeArgs $ClaudeArgs
    $psi.WorkingDirectory = $WorkDir
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $drop = @($psi.EnvironmentVariables.Keys | Where-Object { $_.ToUpper().EndsWith('_API_KEY') })
    foreach ($k in $drop) { $psi.EnvironmentVariables.Remove($k) }
    if (@($psi.EnvironmentVariables.Keys | Where-Object { $_.ToUpper().EndsWith('_API_KEY') }).Count -ne 0) {
        throw '_API_KEY を外せませんでした。中止します。'
    }
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $p = New-Object System.Diagnostics.Process
    $p.StartInfo = $psi
    [void]$p.Start()
    $outTask = $p.StandardOutput.ReadToEndAsync()
    $errTask = $p.StandardError.ReadToEndAsync()
    $p.StandardInput.Close()   # プロンプトは引数で渡す（Windows PowerShell 5.1 は標準入力に BOM を付けてしまうため）
    if (-not $p.WaitForExit($TimeoutMin * 60 * 1000)) {
        try { & taskkill /PID $p.Id /T /F | Out-Null } catch { }
        return @{ ok = $false; exit = -1; text = ''; error = "時間切れ（$TimeoutMin 分）"; sec = [math]::Round($sw.Elapsed.TotalSeconds, 1) }
    }
    $text = $outTask.Result
    $err = $errTask.Result
    return @{ ok = ($p.ExitCode -eq 0); exit = $p.ExitCode; text = $text; error = $err; sec = [math]::Round($sw.Elapsed.TotalSeconds, 1) }
}
