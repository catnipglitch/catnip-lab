# image-extract-text-windows の OCR ワーカー（Windows PowerShell 5.1 専用）。
#
# Windows.Media.Ocr（WinRT）は PowerShell 7 からはそのまま呼べないため、このファイルだけは
# powershell.exe（5.1）で動かす。人が直接打つものではなく、image_extract_text_windows.py が
# 1 プロセスだけ起動して、標準入出力で 1 行 1 JSON のやりとりをする。
#
#   起動直後に 1 行: {"type":"ready", ...} か {"type":"fatal", ...}
#   入力（stdin）:   {"id":1,"path":"D:\\...\\foo.png"}  を 1 行ずつ。空行か EOF で終わる
#   出力（stdout）:  {"type":"result","id":1, ...} か {"type":"error","id":1,"message":"..."}
#
# 文字化けを避けるため、出力の JSON は ASCII 以外を \uXXXX にして出す。
# 画像は読み取りだけで開く（FileAccessMode.Read）。書き込み・移動・削除はしない。
param(
    [string]$Language = 'ja'
)

$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

function Write-Message($obj) {
    $json = ConvertTo-Json -InputObject $obj -Depth 10 -Compress
    $ascii = [regex]::Replace($json, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
    [Console]::Out.WriteLine($ascii)
    [Console]::Out.Flush()
}

try {
    if ($PSVersionTable.PSVersion.Major -ne 5) {
        throw "Windows PowerShell 5.1（powershell.exe）で起動してください（今は $($PSVersionTable.PSVersion)）"
    }
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

    $asTaskMethod = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1

    function Await($operation, [Type]$resultType) {
        $task = $asTaskMethod.MakeGenericMethod($resultType).Invoke($null, @($operation))
        $null = $task.Wait(-1)
        $task.Result
    }

    $available = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag })
    $lang = New-Object Windows.Globalization.Language($Language)
    if (-not [Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
        Write-Message @{ type = 'fatal'; reason = 'language_unavailable'; language = $Language; available = $available
            message = "OCR の言語 '$Language' が入っていません" }
        exit 3
    }
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    if ($null -eq $engine) {
        Write-Message @{ type = 'fatal'; reason = 'language_unavailable'; language = $Language; available = $available
            message = "OCR の言語 '$Language' でエンジンを作れませんでした" }
        exit 3
    }
    $maxDim = [int][Windows.Media.Ocr.OcrEngine]::MaxImageDimension
    Write-Message @{ type = 'ready'; language = $engine.RecognizerLanguage.LanguageTag; available = $available
        max_image_dimension = $maxDim; powershell = $PSVersionTable.PSVersion.ToString() }
} catch {
    Write-Message @{ type = 'fatal'; reason = 'startup'; message = $_.Exception.Message }
    exit 2
}

function Convert-Rect($r, [double]$inv) {
    [ordered]@{
        x = [math]::Round($r.X * $inv, 1); y = [math]::Round($r.Y * $inv, 1)
        width = [math]::Round($r.Width * $inv, 1); height = [math]::Round($r.Height * $inv, 1)
    }
}

function Invoke-Ocr([string]$path) {
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $width = [int]$decoder.PixelWidth
        $height = [int]$decoder.PixelHeight
        # OCR は MaxImageDimension（通常 10000px）を超える画像を受け付けない。縦長のスクロールキャプチャーなどは縮めて読み、
        # 位置は元の画像の座標に戻して返す
        $scale = 1.0
        $longest = [math]::Max($width, $height)
        if ($longest -gt $maxDim) { $scale = $maxDim / $longest }
        $transform = New-Object Windows.Graphics.Imaging.BitmapTransform
        if ($scale -lt 1.0) {
            $transform.ScaledWidth = [uint32][math]::Floor($width * $scale)
            $transform.ScaledHeight = [uint32][math]::Floor($height * $scale)
            $transform.InterpolationMode = [Windows.Graphics.Imaging.BitmapInterpolationMode]::Fant
        }
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync(
                [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
                [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied,
                $transform,
                [Windows.Graphics.Imaging.ExifOrientationMode]::IgnoreExifOrientation,
                [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        } finally {
            $bitmap.Dispose()
        }
    } finally {
        $stream.Dispose()
    }

    $inv = 1.0 / $scale
    $lines = @()
    foreach ($line in $result.Lines) {
        $words = @()
        $minX = [double]::MaxValue; $minY = [double]::MaxValue; $maxX = 0.0; $maxY = 0.0
        foreach ($w in $line.Words) {
            $r = $w.BoundingRect
            $minX = [math]::Min($minX, $r.X); $minY = [math]::Min($minY, $r.Y)
            $maxX = [math]::Max($maxX, $r.X + $r.Width); $maxY = [math]::Max($maxY, $r.Y + $r.Height)
            $words += , ([ordered]@{ text = $w.Text; bbox = (Convert-Rect $r $inv) })
        }
        $bbox = if ($words.Count -gt 0) {
            Convert-Rect ([pscustomobject]@{ X = $minX; Y = $minY; Width = $maxX - $minX; Height = $maxY - $minY }) $inv
        } else { $null }
        $lines += , ([ordered]@{ text = $line.Text; bbox = $bbox; words = $words })
    }
    [ordered]@{
        width = $width; height = $height; scale = [math]::Round($scale, 6)
        decoder = $decoder.DecoderInformation.FriendlyName
        text_angle = $result.TextAngle
        lines = $lines
    }
}

while ($true) {
    $raw = [Console]::In.ReadLine()
    if ($null -eq $raw -or $raw.Trim() -eq '') { break }
    $id = $null
    try {
        $req = ConvertFrom-Json $raw
        $id = $req.id
        $watch = [System.Diagnostics.Stopwatch]::StartNew()
        $r = Invoke-Ocr $req.path
        $watch.Stop()
        $r['type'] = 'result'
        $r['id'] = $id
        $r['elapsed_ms'] = [math]::Round($watch.Elapsed.TotalMilliseconds, 1)
        Write-Message $r
    } catch {
        $e = $_.Exception
        while ($e.InnerException) { $e = $e.InnerException }
        Write-Message @{ type = 'error'; id = $id; message = $e.Message.Trim() }
    }
}
exit 0
