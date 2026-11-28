#Requires -Version 7
<#
.SYNOPSIS
  image_extract_text_windows.py（スクリーンショットの OCR と月フォルダへの移動）を定期実行するタスクを
  タスクスケジューラに登録・解除し、状態を表示する。

.DESCRIPTION
  自分のターミナル（PowerShell 7）で実行する。管理者権限は要らない。
  タスクは現在のユーザーで、ログオン中だけ動く（パスワードは保存しない）。
  1 本のタスクで OCR と移動をまとめて行う（既定の引数は --archive。OCR を済ませてから、14 日たった画像を JSON ごと月フォルダへ移す）。
  トリガーは 2 つ。定期実行は「登録の 1 分後から -IntervalMinutes ごとに繰り返す」1 本だけが担う。
  もう 1 本の「ログオン時」は繰り返さず、ログオン直後に 1 回だけ動かす。
  コンソールが出ないよう、conhost.exe --headless から pwsh を起動してスクリプトを呼ぶ（OCR のワーカーの powershell.exe も窓を作らない）。
  conhost は子の終了コードを返さないため、タスクの「前回の結果」は常に 0 になる。実際の結果は
  ログ（%LOCALAPPDATA%\screenshot-ocr\task.log。毎回上書き）の末尾の exit code を見る（-Status で表示する）。
  pwsh・Python・スクリプト・フォルダはフルパスで登録するので、どれかを動かしたり消したりすると、タスクは動かなくなる。
  -Status は登録したパスがあるかを確かめ、無ければ警告して終了コード 1 を返す。そのときは登録し直す。
  バッテリー駆動でも動き、1 回の実行は 1 時間で打ち切り、前の実行が残っていれば新しい実行は始めない。
  -WhatIf を付けると、登録する内容（実行内容・トリガー）を表示するだけで登録しない。

.PARAMETER Folder
  スクリーンショットのフォルダ。登録するときは必ず渡す。

.PARAMETER Python
  Python（3.10 以上）の実行ファイル。省くと py（Python Launcher）か python を探し、その実体のパスを登録する。

.EXAMPLE
  ./register-screenshot-ocr-task.ps1 -Folder D:\Pictures\Screenshots              # 15 分ごとに OCR と移動をするタスクを登録（登録済みなら置き換える）
  ./register-screenshot-ocr-task.ps1 -Folder D:\Pictures\Screenshots -WhatIf      # 登録する内容を表示するだけ
  ./register-screenshot-ocr-task.ps1 -Folder D:\Pictures\Screenshots -Arguments ''   # 移動はせず、OCR だけをするタスクにする
  ./register-screenshot-ocr-task.ps1 -Status                                      # 登録状況・トリガー・前回のログを表示
  ./register-screenshot-ocr-task.ps1 -Unregister                                  # 登録を解除
#>
[CmdletBinding(DefaultParameterSetName = 'Register', SupportsShouldProcess)]
param(
    [Parameter(ParameterSetName = 'Register', Mandatory)]
    [string]$Folder,

    [Parameter(ParameterSetName = 'Register')]
    [string]$Python,

    [Parameter(ParameterSetName = 'Register')]
    [ValidateRange(5, 1440)]
    [int]$IntervalMinutes = 15,

    [Parameter(ParameterSetName = 'Register')]
    [string]$Arguments = '--archive',

    [Parameter(ParameterSetName = 'Register')]
    [switch]$RunNow,

    [Parameter(ParameterSetName = 'Unregister', Mandatory)]
    [switch]$Unregister,

    [Parameter(ParameterSetName = 'Status', Mandatory)]
    [switch]$Status,

    [string]$TaskName = 'screenshot-ocr'
)

$ErrorActionPreference = 'Stop'
$Script = Join-Path $PSScriptRoot 'image_extract_text_windows.py'
$UserId = "$env:USERDOMAIN\$env:USERNAME"
$LogPath = Join-Path $env:LOCALAPPDATA 'screenshot-ocr\task.log'
$Conhost = Join-Path $env:WINDIR 'System32\conhost.exe'

function Get-OcrTask {
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}

function Format-Trigger($trigger) {
    $kind = switch ($trigger.CimClass.CimClassName) {
        'MSFT_TaskLogonTrigger' { 'ログオン時' }
        'MSFT_TaskTimeTrigger' { "$($trigger.StartBoundary) から" }
        default { $trigger.CimClass.CimClassName }
    }
    $rep = $trigger.Repetition
    if ($rep -and $rep.Interval) {
        $duration = if ($rep.Duration) { $rep.Duration } else { '無期限' }
        "$kind、$($rep.Interval) ごとに繰り返す（期間: $duration）"
    } else {
        "$kind、1 回だけ"
    }
}

function Get-LaunchFile($action) {
    # 登録した実行内容から、タスクが使うパス（pwsh・Python・スクリプト・フォルダ）を取り出す
    if ($action.Execute -like '*\conhost.exe') {
        if ($action.Arguments -match '^--headless\s+"([^"]+)"') { $Matches[1] }
    } else {
        $action.Execute
    }
    $q = "'((?:[^']|'')+)'"
    if ($action.Arguments -match "& $q $q $q") {
        1..3 | ForEach-Object { $Matches[$_].Replace("''", "'") }
    }
}

function Write-TaskConfig($action, $triggers) {
    Write-Host "  実行内容: $($action.Execute) $($action.Arguments)"
    foreach ($t in $triggers) { Write-Host "  トリガー: $(Format-Trigger $t)" }
    Write-Host "  ログ:     $LogPath"
}

function Resolve-Python {
    # py・python はストアのエイリアスや別の版を指すことがあるので、実際に起動して実体のパスと版を確かめる
    $probe = 'import sys; print(sys.executable); print(int(sys.version_info >= (3, 10)))'
    $candidates = if ($Python) {
        @([pscustomobject]@{ Exe = $Python; Pre = @() })
    } else {
        @([pscustomobject]@{ Exe = 'py'; Pre = @('-3') }, [pscustomobject]@{ Exe = 'python'; Pre = @() })
    }
    foreach ($c in $candidates) {
        if (-not (Get-Command $c.Exe -CommandType Application -ErrorAction SilentlyContinue)) { continue }
        $pre = $c.Pre
        $out = @(& $c.Exe @pre -c $probe 2>$null)
        if ($LASTEXITCODE -eq 0 -and $out.Count -ge 2 -and $out[1] -eq '1' -and (Test-Path -LiteralPath $out[0])) {
            return $out[0]
        }
    }
    $null
}

if ($Status) {
    $task = Get-OcrTask
    if (-not $task) {
        Write-Host "${TaskName}: 未登録"
        exit 0
    }
    $info = $task | Get-ScheduledTaskInfo
    Write-Host "${TaskName}: 登録済み（状態: $($task.State)）"
    Write-TaskConfig $task.Actions[0] $task.Triggers
    Write-Host "  前回の実行: $($info.LastRunTime)"
    Write-Host "  次回の実行: $($info.NextRunTime)"
    if (Test-Path -LiteralPath $LogPath) {
        Write-Host "  前回のログ（$((Get-Item -LiteralPath $LogPath).LastWriteTime)、末尾 5 行。exit code: 0 なら成功）:"
        Get-Content -LiteralPath $LogPath -Tail 5 | ForEach-Object { Write-Host "    $_" }
    } else {
        Write-Host '  前回のログ: まだありません'
    }
    # 登録したパスが消えると、タスクは動かないまま「前回の結果」0 で回り続け、ログも更新されない
    $missing = @(Get-LaunchFile $task.Actions[0] | Where-Object { -not (Test-Path -LiteralPath $_) })
    if ($missing) {
        foreach ($path in $missing) { Write-Warning "タスクが使うパスがありません: $path" }
        Write-Warning 'タスクは動いていません（ログは前回のまま）。このスクリプトで登録し直してください'
        exit 1
    }
    exit 0
}

if ($Unregister) {
    if (-not (Get-OcrTask)) {
        Write-Host "${TaskName}: 登録されていません"
        exit 0
    }
    if ($PSCmdlet.ShouldProcess($TaskName, '登録を解除')) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "${TaskName}: 登録を解除しました"
    }
    exit 0
}

# ---- 登録
# 引数は -Command の文字列にそのまま埋め込むので、引用符などを含むものは受け付けない
if ($Arguments -notmatch '^[A-Za-z0-9 _.=-]*$') {
    Write-Error "-Arguments に使えるのは英数字・空白・- _ . = だけです: $Arguments" -ErrorAction Continue
    exit 2
}
if (-not (Test-Path -LiteralPath $Folder -PathType Container)) {
    Write-Error "フォルダがありません: $Folder" -ErrorAction Continue
    exit 2
}
$folderPath = (Resolve-Path -LiteralPath $Folder).ProviderPath
foreach ($p in @($Script, (Join-Path $PSScriptRoot 'ocr_worker.ps1'))) {
    if (-not (Test-Path -LiteralPath $p)) {
        Write-Error "このスクリプトと同じフォルダに $(Split-Path -Leaf $p) がありません" -ErrorAction Continue
        exit 1
    }
}
$pythonExe = Resolve-Python
if (-not $pythonExe) {
    Write-Error 'Python 3.10 以上が見つかりません。Python を入れるか、-Python で実行ファイルを渡してください' -ErrorAction Continue
    exit 1
}
$pwsh = (Get-Command pwsh -CommandType Application | Select-Object -First 1).Source
if ($pwsh -match '\\WindowsApps\\Microsoft\.PowerShell_') {
    # Microsoft Store 版はバージョン入りのフォルダに解決され、更新で消える。実行エイリアスのほうを登録する
    # （エイリアスも Store 版を外すと消える。消えたら -Status が警告する）
    $alias = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Microsoft\WindowsApps\pwsh.exe'
    if (Test-Path -LiteralPath $alias) { $pwsh = $alias }
}

# -Command の中ではパスを '...' で囲む（パス中の ' は '' にする）。stdout と stderr をログに書き、
# 最後に終了コードを追記する（conhost は終了コードを返さないため、ここが唯一の結果の記録になる）。
# スクリプトは UTF-8 で出力するので、pwsh がそれを UTF-8 として読むようにしてからログに書く。
# Python が消えたときなど、起動できなければ例外のメッセージを書き、exit code は 1 にする
$esc = { param($s) $s.Replace("'", "''") }
$template = @'
[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ErrorActionPreference = 'Stop'; $PSNativeCommandUseErrorActionPreference = $false; $code = 1; try { & '{PY}' '{SCRIPT}' '{FOLDER}' {ARGS} *> '{LOG}'; if ($null -ne $LASTEXITCODE) { $code = $LASTEXITCODE } } catch { Set-Content -LiteralPath '{LOG}' -Value ('error: ' + $_.Exception.Message) }; Add-Content -LiteralPath '{LOG}' -Value ('exit code: ' + $code + ' (' + (Get-Date -Format s) + ')'); exit $code
'@
$inner = $template.Trim()
$inner = $inner.Replace('{PY}', (& $esc $pythonExe)).Replace('{SCRIPT}', (& $esc $Script)).Replace('{FOLDER}', (& $esc $folderPath))
$inner = $inner.Replace('{LOG}', (& $esc $LogPath)).Replace('{ARGS}', $Arguments)
$pwshArgs = "-NoProfile -NonInteractive -Command `"$inner`""
if (Test-Path -LiteralPath $Conhost) {
    # conhost --headless はコンソールのウィンドウを作らない（pwsh -WindowStyle Hidden は一瞬ウィンドウが出る）
    $action = New-ScheduledTaskAction -Execute $Conhost -Argument "--headless `"$pwsh`" $pwshArgs"
} else {
    $action = New-ScheduledTaskAction -Execute $pwsh -Argument "-WindowStyle Hidden $pwshArgs"
}

# 定期実行はこの 1 本だけ。-RepetitionDuration を省くと、繰り返しは無期限になる
$every = New-TimeSpan -Minutes $IntervalMinutes
$periodic = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval $every
# ログオン直後に 1 回だけ動かす（繰り返さない）
$atLogOn = New-ScheduledTaskTrigger -AtLogOn -User $UserId
$triggers = @($periodic, $atLogOn)

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType Interactive -RunLevel Limited

if (-not $PSCmdlet.ShouldProcess($TaskName, "$IntervalMinutes 分ごとに実行するタスクとして登録")) {
    Write-Host "${TaskName}: 登録する内容（-WhatIf のため登録していません）"
    Write-TaskConfig $action $triggers
    exit 0
}

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LogPath) | Out-Null
Register-ScheduledTask -TaskName $TaskName `
    -Description "スクリーンショットを $IntervalMinutes 分ごとに OCR する（image_extract_text_windows.py $Arguments）" `
    -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Force | Out-Null

Write-Host "${TaskName}: 登録しました（$IntervalMinutes 分ごと）"
Write-TaskConfig $action $triggers

if ($RunNow) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "${TaskName}: 実行を開始しました（結果は -Status で確認）"
}
