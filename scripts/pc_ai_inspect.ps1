<#
.SYNOPSIS
  PC の環境を「見るだけ」で調べる(何も変えない・何も消さない・何も書かない)。
  メモリ・CPU・GPU・ディスクの空き・大きいフォルダ・起動時に動くもの・節約の候補(表示だけ)・
  この PC で組めるパイプラインの判定を出す。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_inspect.ps1              # 画面に出す(大きいフォルダは 40 秒まで測る)
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_inspect.ps1 -NoScan      # 大きいフォルダを測らない(数秒で終わる)
  powershell -ExecutionPolicy Bypass -File scripts\pc_ai_inspect.ps1 -Json        # 機械向け
.NOTES
  書くのは -Out を付けたときの1ファイルだけ。キー・トークンの値は読まない(環境変数も見ない)。
  Windows PowerShell 5.1 と PowerShell 7 の両方で動く。日本語を含むので UTF-8(BOM つき)で保存する。
#>
param(
    [switch]$Json,
    [switch]$NoScan,
    [int]$ScanSeconds = 40,
    [string]$Out = ''
)
$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

function Get-GB([double]$bytes) { return [math]::Round($bytes / 1GB, 1) }
function Try-Cim([string]$cls, [string]$filter = '') {
    try {
        if ($filter) { return @(Get-CimInstance -ClassName $cls -Filter $filter -ErrorAction Stop) }
        return @(Get-CimInstance -ClassName $cls -ErrorAction Stop)
    } catch { return @() }
}

# ---- OS ----
$osi = Try-Cim 'Win32_OperatingSystem' | Select-Object -First 1
$edition = ''
try { $edition = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction Stop).EditionID } catch { }
$display = ''
try { $display = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction Stop).DisplayVersion } catch { }
$isAdmin = $false
try { $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch { }
$os = [ordered]@{
    caption = if ($osi) { $osi.Caption } else { '' }
    version = if ($osi) { $osi.Version } else { '' }
    display_version = $display
    edition = $edition
    is_home = ($edition -match '^Core')        # Home は EditionID が Core / CoreSingleLanguage など
    ps_version = $PSVersionTable.PSVersion.ToString()
    is_admin = $isAdmin
}

# ---- CPU・メモリ ----
$cpus = Try-Cim 'Win32_Processor'
$cpu = [ordered]@{
    name = (@($cpus | ForEach-Object { ($_.Name -replace '\s+', ' ').Trim() }) -join ' / ')
    cores = [int](($cpus | Measure-Object -Property NumberOfCores -Sum).Sum)
    threads = [int](($cpus | Measure-Object -Property NumberOfLogicalProcessors -Sum).Sum)
    virtualization_firmware = [bool](@($cpus | Where-Object { $_.VirtualizationFirmwareEnabled }).Count)
}
$cs = Try-Cim 'Win32_ComputerSystem' | Select-Object -First 1
$hyper = $false
if ($cs) { $hyper = [bool]$cs.HypervisorPresent }
if ($hyper) { $cpu.virtualization_firmware = $true }   # ハイパーバイザーが動いていると、上の値は false と出ることがある
$ram = [ordered]@{
    total_gb = if ($osi) { [math]::Round($osi.TotalVisibleMemorySize / 1MB, 1) } else { 0 }
    free_gb = if ($osi) { [math]::Round($osi.FreePhysicalMemory / 1MB, 1) } else { 0 }
}

# ---- GPU ----
$gpus = @()
$vram = @{}
try {
    $cls = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
    foreach ($k in @(Get-ChildItem -LiteralPath $cls -ErrorAction Stop | Where-Object { $_.PSChildName -match '^\d{4}$' })) {
        $p = Get-ItemProperty -LiteralPath $k.PSPath -ErrorAction SilentlyContinue
        if ($p -and $p.DriverDesc -and $p.'HardwareInformation.qwMemorySize') { $vram[$p.DriverDesc] = [double]$p.'HardwareInformation.qwMemorySize' }
    }
} catch { }
foreach ($g in (Try-Cim 'Win32_VideoController')) {
    $bytes = 0
    if ($vram.ContainsKey($g.Name)) { $bytes = $vram[$g.Name] } elseif ($g.AdapterRAM) { $bytes = [double][uint32]$g.AdapterRAM }
    $gpus += [pscustomobject]@{
        name = $g.Name
        vram_gb = Get-GB $bytes
        nvidia = ($g.Name -match 'NVIDIA')
    }
}
$nvidia = @($gpus | Where-Object { $_.nvidia })
$bestVram = 0
if ($nvidia.Count) { $bestVram = ($nvidia | Measure-Object -Property vram_gb -Maximum).Maximum }

# ---- ディスク ----
$disks = @()
foreach ($d in (Try-Cim 'Win32_LogicalDisk' 'DriveType=3')) {
    $disks += [pscustomobject]@{ drive = $d.DeviceID; size_gb = Get-GB $d.Size; free_gb = Get-GB $d.FreeSpace
        free_pct = if ($d.Size) { [math]::Round(100.0 * $d.FreeSpace / $d.Size) } else { 0 } }
}
$cFree = 0
$c = @($disks | Where-Object { $_.drive -eq 'C:' })
if ($c.Count) { $cFree = $c[0].free_gb }

# ---- 大きいフォルダ(読むだけ・時間で打ち切る) ----
function Measure-Dir([string]$path, [double]$seconds) {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $sum = [double]0; $n = 0; $partial = $false
    $stack = New-Object System.Collections.Stack
    try { $stack.Push((New-Object System.IO.DirectoryInfo($path))) } catch { return $null }
    while ($stack.Count -gt 0) {
        if ($sw.Elapsed.TotalSeconds -gt $seconds) { $partial = $true; break }
        $dir = $stack.Pop()
        try { foreach ($f in $dir.GetFiles()) { $sum += $f.Length; $n++ } } catch { }
        try {
            foreach ($s in $dir.GetDirectories()) {
                # ジャンクション・シンボリックリンク・OneDrive の一部はたどらない(二重に数えない・クラウドから落とさない)
                if (-not ($s.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) { $stack.Push($s) }
            }
        } catch { }
    }
    return [pscustomobject]@{ gb = Get-GB $sum; files = $n; partial = $partial }
}

$up = $env:USERPROFILE
$la = $env:LOCALAPPDATA
# 節約の候補: どこを・どう減らせるか(このスクリプトは消さない。やるのは本人が画面で)
$candidates = @(
    @{ id = 'temp'; path = $env:TEMP; how = '設定 → システム → ストレージ → 一時ファイル(本人が選んで削除)' },
    @{ id = 'downloads'; path = (Join-Path $up 'Downloads'); how = '古いインストーラー(.exe/.msi/.zip)を本人が見て整理' },
    @{ id = 'chrome_cache'; path = (Join-Path $la 'Google\Chrome\User Data\Default\Cache'); how = 'Chrome の設定 → 閲覧履歴データの削除 → キャッシュだけ' },
    @{ id = 'edge_cache'; path = (Join-Path $la 'Microsoft\Edge\User Data\Default\Cache'); how = 'Edge の設定 → 閲覧データをクリア → キャッシュだけ' },
    @{ id = 'npm_cache'; path = (Join-Path $la 'npm-cache'); how = 'npm cache clean --force(作り直せる)' },
    @{ id = 'pip_cache'; path = (Join-Path $la 'pip\Cache'); how = 'pip cache purge(作り直せる)' },
    @{ id = 'uv_cache'; path = (Join-Path $la 'uv\cache'); how = 'uv cache clean(作り直せる)' },
    @{ id = 'windows_update'; path = 'C:\Windows\SoftwareDistribution\Download'; how = '設定 → ストレージ → 一時ファイル →「Windows Update のクリーンアップ」' },
    @{ id = 'windows_old'; path = 'C:\Windows.old'; how = '設定 → ストレージ → 一時ファイル →「以前の Windows のインストール」(戻せなくなるので本人と相談)' }
)
$top = @()
$cand = @()
$scanNote = ''
if ($NoScan) {
    $scanNote = '大きいフォルダは測っていません(-NoScan)'
} else {
    $deadline = [Diagnostics.Stopwatch]::StartNew()
    $per = [math]::Max(2.0, $ScanSeconds / 6.0)
    $dirs = @()
    try { $dirs = @(Get-ChildItem -LiteralPath $up -Directory -Force -ErrorAction Stop | Where-Object { -not ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) }) } catch { }
    # 大きくなりやすい所から先に測る(時間切れで肝心な所が抜けないように)
    $first = @('Downloads', 'Documents', 'Desktop', 'Videos', 'Pictures', 'OneDrive', 'AppData', 'Music')
    $dirs = @($dirs | Sort-Object @{ Expression = { $i = [array]::IndexOf($first, $_.Name); if ($i -lt 0) { 99 } else { $i } } }, Name)
    foreach ($d in $dirs) {
        $left = $ScanSeconds - $deadline.Elapsed.TotalSeconds
        if ($left -le 0) { $scanNote = "時間切れ($ScanSeconds 秒)で、残りのフォルダは測っていません"; break }
        $m = Measure-Dir $d.FullName ([math]::Min($per, $left))
        if ($m) { $top += [pscustomobject]@{ path = $d.FullName; gb = $m.gb; partial = $m.partial } }
    }
    $top = @($top | Sort-Object gb -Descending | Select-Object -First 10)
    foreach ($x in $candidates) {
        if (-not $x.path -or -not (Test-Path -LiteralPath $x.path)) { continue }
        $m = Measure-Dir $x.path 5
        if ($m -and $m.gb -ge 0.1) { $cand += [pscustomobject]@{ id = $x.id; path = $x.path; gb = $m.gb; partial = $m.partial; how = $x.how } }
    }
}
# ごみ箱(Shell から大きさだけ)
try {
    $rb = (New-Object -ComObject Shell.Application).Namespace(0xA)
    $rbBytes = [double]0
    foreach ($i in @($rb.Items())) { $rbBytes += [double]$i.Size }
    if ($rbBytes -gt 100MB) { $cand += [pscustomobject]@{ id = 'recycle_bin'; path = 'ごみ箱'; gb = (Get-GB $rbBytes); partial = $false; how = '中身を本人が見てから「ごみ箱を空にする」' } }
} catch { }
foreach ($f in @('C:\hiberfil.sys', 'C:\pagefile.sys')) {
    try {
        $it = Get-Item -LiteralPath $f -Force -ErrorAction Stop
        $how = if ($f -like '*hiberfil*') { '休止状態を使わないなら、管理者で powercfg /h off(高速スタートアップも切れる。本人と相談)' } else { '基本は Windows に任せる(触らない)' }
        $cand += [pscustomobject]@{ id = [IO.Path]::GetFileNameWithoutExtension($f); path = $f; gb = (Get-GB $it.Length); partial = $false; how = $how }
    } catch { }
}
$cand = @($cand | Sort-Object gb -Descending)

# ---- 起動時に動くもの・メモリを使っているもの ----
$startup = @()
foreach ($g in @(Try-Cim 'Win32_StartupCommand' | Group-Object Name)) { $startup += [pscustomobject]@{ name = $g.Name; count = $g.Count; where = (@($g.Group | ForEach-Object { $_.Location } | Sort-Object -Unique) -join ' / ') } }
$procs = @()
try {
    $procs = @(Get-Process -ErrorAction Stop | Group-Object ProcessName | ForEach-Object {
        [pscustomobject]@{ name = $_.Name; count = $_.Count; mb = [math]::Round((($_.Group | Measure-Object WorkingSet64 -Sum).Sum) / 1MB) } } |
        Sort-Object mb -Descending | Select-Object -First 10)
} catch { }

# ---- この PC で組めるパイプライン(目安) ----
$r = $ram.total_gb
# 見えるメモリは積んだ量より少し少ない(16GB 積んで 15.4GB など)ので、7% の幅を持たせて比べる
function Test-Ram([double]$nominal) { return ($r -ge ($nominal * 0.93)) }
$virt = $cpu.virtualization_firmware
function New-Judge([string]$id, [string]$name, [string]$level, [string]$why) {
    return [pscustomobject]@{ id = $id; name = $name; level = $level; why = $why }
}
$pipes = @()
$pipes += New-Judge 'claude_code' 'Claude Code でアプリを作る(考えるのはクラウド)' $(if ((Test-Ram 4)) { '可' } else { '不可' }) "メモリ $r GB(公式の目安は 4GB 以上)"
$pipes += New-Judge 'web_app' 'Web アプリ(Node.js / Next.js)を手元で動かす' $(if ((Test-Ram 8)) { '可' } elseif ((Test-Ram 4)) { '遅い' } else { '不可' }) "メモリ $r GB(8GB 以上だと快適)"
$pipes += New-Judge 'rag_cloud' '社内資料の検索(RAG・答えはクラウドの AI)' $(if ((Test-Ram 8) -and $cFree -ge 5) { '可' } elseif ((Test-Ram 4)) { '遅い' } else { '不可' }) "メモリ $r GB・C: の空き $cFree GB"
$llm = '不可'; $llmWhy = "メモリ $r GB・NVIDIA の GPU $bestVram GB"
if ($bestVram -ge 12) { $llm = '可(14B 前後まで)' } elseif ($bestVram -ge 8) { $llm = '可(7〜8B)' } elseif ((Test-Ram 32)) { $llm = '遅い(CPU で 7〜14B)' } elseif ((Test-Ram 16)) { $llm = '遅い(CPU で 3〜8B)' } elseif ((Test-Ram 8)) { $llm = '遅い(CPU で 1〜3B だけ)' }
$pipes += New-Judge 'local_llm' '社外に出さない AI(Ollama などのローカルモデル)' $llm $llmWhy
$pipes += New-Judge 'whisper' '音声の文字起こし(Whisper を手元で)' $(if ($bestVram -ge 6) { '可(GPU)' } elseif ((Test-Ram 8)) { '遅い(CPU・small まで)' } else { '不可' }) "NVIDIA の GPU $bestVram GB・メモリ $r GB"
$pipes += New-Judge 'image_gen' '画像生成(Stable Diffusion などを手元で)' $(if ($bestVram -ge 8) { '可' } elseif ($bestVram -ge 6) { '遅い' } else { '不可(Colab などクラウドで)' }) "NVIDIA の GPU $bestVram GB"
$pipes += New-Judge 'wsl_docker' 'WSL2 / Docker(Linux の道具・箱ごと動かす)' $(if ($virt -and (Test-Ram 8) -and $cFree -ge 20) { '可' } elseif ($virt) { '遅い(メモリか空きが足りない)' } else { '不可(BIOS の仮想化が無効)' }) "仮想化 $virt・メモリ $r GB・C: の空き $cFree GB(20GB 以上ほしい)"
$sbLevel = '不可'; $sbWhy = "エディション $edition"
if ($os.is_home) { $sbWhy = "Windows Home では Windows Sandbox は使えない(公式)" } elseif (-not $virt) { $sbWhy = 'BIOS の仮想化が無効' } elseif (-not (Test-Ram 4)) { $sbWhy = "メモリ $r GB(4GB 以上が要る)" } else { $sbLevel = '可(有効化に管理者と再起動)'; $sbWhy = "エディション $edition・仮想化あり" }
$pipes += New-Judge 'windows_sandbox' 'Windows Sandbox(使い捨ての Windows で試す)' $sbLevel $sbWhy

$warn = @()
if ($cFree -lt 10) { $warn += "C: の空きが $cFree GB です。道具を入れる前に 10GB 以上を空けるのが安全です(上の候補を本人と見る)" }
if (-not (Test-Ram 8)) { $warn += "メモリが $r GB です。ブラウザのタブを減らしてから作業します" }
if ($isAdmin) { $warn += '管理者として開いています。ふだんの(管理者でない)画面で回すのが安全です' }

$report = [ordered]@{
    tool = 'pc_ai_inspect'; version = 1; when = (Get-Date).ToString('s')
    os = $os; cpu = $cpu; ram = $ram; gpus = $gpus; disks = $disks
    big_folders = $top; save_candidates = $cand; scan_note = $scanNote
    startup = $startup; top_memory = $procs; pipelines = $pipes; warnings = $warn
    note = 'このスクリプトは何も変えていません。節約の候補は表示だけです。'
}

if ($Json) {
    $text = $report | ConvertTo-Json -Depth 5
} else {
    $L = New-Object System.Collections.Generic.List[string]
    $L.Add('== この PC(見るだけ・何も変えていません) ==')
    $L.Add(("  Windows : {0} {1}(エディション {2})  PowerShell {3}" -f $os.caption, $os.display_version, $edition, $os.ps_version))
    $L.Add(("  CPU     : {0}({1} コア / {2} スレッド)  仮想化: {3}" -f $cpu.name, $cpu.cores, $cpu.threads, $(if ($virt) { 'あり' } else { 'なし' })))
    $L.Add(("  メモリ  : 全体 {0} GB / 空き {1} GB" -f $ram.total_gb, $ram.free_gb))
    foreach ($g in $gpus) { $L.Add(("  GPU     : {0}({1} GB)" -f $g.name, $g.vram_gb)) }
    foreach ($d in $disks) { $L.Add(("  ディスク: {0} 全体 {1} GB / 空き {2} GB({3}%)" -f $d.drive, $d.size_gb, $d.free_gb, $d.free_pct)) }
    $L.Add('')
    $L.Add('== この PC で組めるもの(目安) ==')
    foreach ($p in $pipes) { $L.Add(("  [{0}] {1} — {2}" -f $p.level, $p.name, $p.why)) }
    $L.Add('')
    $L.Add('== 大きいフォルダ(ユーザーの下・上位10) ==')
    if ($scanNote) { $L.Add("  ($scanNote)") }
    foreach ($t in $top) { $L.Add(("  {0,7} GB{1}  {2}" -f $t.gb, $(if ($t.partial) { '以上' } else { '    ' }), $t.path)) }
    $L.Add('')
    $L.Add('== 節約の候補(表示だけ。消すのは本人が画面で) ==')
    if (-not $cand.Count) { $L.Add('  (0.1GB 以上の候補は見つかりませんでした)') }
    foreach ($x in $cand) { $L.Add(("  {0,7} GB  {1}  → {2}" -f $x.gb, $x.path, $x.how)) }
    $L.Add('')
    $L.Add(("== 起動時に動くもの({0} 件。止めるのは本人が「設定 → アプリ → スタートアップ」で) ==" -f $startup.Count))
    foreach ($s in ($startup | Select-Object -First 15)) { $L.Add(("  {0}{1}" -f $s.name, $(if ($s.count -gt 1) { "($($s.count) か所)" } else { '' }))) }
    $L.Add('')
    $L.Add('== メモリを多く使っているもの(上位10) ==')
    foreach ($p in $procs) { $L.Add(("  {0,6} MB  {1}({2})" -f $p.mb, $p.name, $p.count)) }
    if ($warn.Count) { $L.Add(''); $L.Add('== 注意 =='); foreach ($w in $warn) { $L.Add("  ! $w") } }
    $L.Add('')
    $L.Add($report.note)
    $text = $L -join [Environment]::NewLine
}

if ($Out) {
    $dir = Split-Path -Parent $Out
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { Write-Host "保存先のフォルダがありません: $dir"; exit 2 }
    [System.IO.File]::WriteAllText($Out, $text, (New-Object System.Text.UTF8Encoding($true)))
}
Write-Output $text
exit 0
