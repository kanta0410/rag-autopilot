# PC を見る1行コマンド(全部「見るだけ」。何も変えない)

まとめて見るなら(大きいフォルダは 40 秒まで測る。`-NoScan` で数秒):
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\pc_ai_inspect.ps1
```

1つずつ見るときは、1行ずつ PowerShell に貼る。

Windows の版とエディション(Home か):
```powershell
Get-ComputerInfo -Property OsName,OsDisplayVersion,WindowsEditionId
```
CPU と仮想化:
```powershell
Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors,VirtualizationFirmwareEnabled
```
メモリ(GB):
```powershell
$o=Get-CimInstance Win32_OperatingSystem; '全体 {0:N1} GB / 空き {1:N1} GB' -f ($o.TotalVisibleMemorySize/1MB), ($o.FreePhysicalMemory/1MB)
```
GPU(NVIDIA ならメモリも):
```powershell
Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion
nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv
```
ディスクの空き:
```powershell
Get-PSDrive -PSProvider FileSystem | Select-Object Name,@{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}},@{n='UsedGB';e={[math]::Round($_.Used/1GB,1)}}
```
ホームの下の大きいフォルダ上位10(数分かかることがある):
```powershell
Get-ChildItem $HOME -Directory -Force | ForEach-Object { [pscustomobject]@{GB=[math]::Round(((Get-ChildItem $_.FullName -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum)/1GB,1); Path=$_.FullName} } | Sort-Object GB -Descending | Select-Object -First 10
```
一時ファイルの量:
```powershell
'{0:N1} GB' -f ((Get-ChildItem $env:TEMP -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum/1GB)
```
起動時に動くもの:
```powershell
Get-CimInstance Win32_StartupCommand | Select-Object Name,Location
```
メモリを多く使っているもの上位10:
```powershell
Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 10 Name,@{n='MB';e={[math]::Round($_.WorkingSet64/1MB)}}
```
入っている道具:
```powershell
foreach($c in 'git','gh','uv','node','python','claude','winget','code','wsl'){ '{0,-8} {1}' -f $c, [bool](Get-Command $c -ErrorAction SilentlyContinue) }
```
Claude Code の状態:
```powershell
claude doctor
```

## 節約の場所(消すのは持ち主が画面で)
1. 設定 → システム → ストレージ → 一時ファイル(Windows Update のクリーンアップ・ごみ箱・一時ファイル)
2. 設定 → システム → ストレージ → ストレージ センサー(自動の片づけ)
3. 設定 → アプリ → スタートアップ(起動時に動くものを止める)
4. ダウンロード フォルダの古いインストーラー

## この PC で組めるもの(目安〔推定〕。Claude Code の 4GB と Windows Sandbox は公式。pc_ai_inspect.ps1 が同じ基準で判定する)
| やりたいこと | 目安 |
|---|---|
| Claude Code でアプリを作る | メモリ 4GB 以上(考えるのはクラウド) |
| 社内資料の検索(RAG・答えはクラウド) | メモリ 8GB 以上 |
| ローカルの AI(Ollama) | NVIDIA の GPU 8GB 以上で 7〜8B。GPU 無しはメモリ 16GB で遅い |
| 文字起こし(Whisper を手元で) | NVIDIA の GPU 6GB 以上。無ければ CPU で small まで |
| 画像生成を手元で | NVIDIA の GPU 8GB 以上。無ければ Colab |
| WSL2・Docker | BIOS の仮想化あり・メモリ 8GB 以上・C: の空き 20GB 以上 |
| Windows Sandbox | **Home では使えない**(Pro・Enterprise・Education だけ。公式) |
