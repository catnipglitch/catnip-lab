# screenshot-ocr-search

ブログ記事「スクリーンショットのフォルダをOCRで文字検索できるようにした（Windows標準のOCR）」の配布物です。
<!-- TODO(記事の公開時): 記事の URL を入れる（https://catnipglitch.dev/<slug>/ の形） -->

フォルダの画像（主にスクリーンショット）を Windows 標準の OCR（`Windows.Media.Ocr`）で読み、画像ごとに文字と位置を JSON に書き出す Python スクリプトです。
AI のモデル・外部サービス・ネット通信は使いません。書き出した JSON を検索すれば、スクリーンショットを文字で探せます。
`--archive` を付けると、撮ってから日数のたった画像を JSON ごと月フォルダへ移して、フォルダを片付けます。

## ファイル

- `image_extract_text_windows.py` — 本体。Python の標準ライブラリだけで書いている
- `ocr_worker.ps1` — OCR のワーカー。本体が Windows PowerShell 5.1 で 1 つだけ起動する（人が直接打つものではない）
- `register-screenshot-ocr-task.ps1` — タスクスケジューラに定期実行を登録・解除し、状態を表示する
- `tests/test_image_extract_text_windows.py` — テスト（pytest）

3 つのスクリプトは同じフォルダに置いたまま使ってください。本体は同じフォルダの `ocr_worker.ps1` を、登録のスクリプトは同じフォルダの本体を呼びます。

## 動く環境

- Windows 11（Windows 10 でも `Windows.Media.Ocr` はありますが、確かめていません）
- 日本語の OCR 言語。入っていなければ、本体が入れ方を表示して止まります。入れ方は次のどちらかです（ダウンロードは Windows 自身が行います）
  - 設定: [設定] > [時刻と言語] > [言語と地域] > [言語を追加する] で「日本語」を追加する。追加済みなら、日本語の [...] > [言語のオプション] で「光学式文字認識」などの言語機能を入れる
  - 管理者の PowerShell: `Add-WindowsCapability -Online -Name 'Language.OCR~~~ja-JP~0.0.1.0'`
- Python 3.10 以上（追加のパッケージは要りません。テストだけ pytest を使います）
- Windows PowerShell 5.1（`powershell.exe`。Windows に最初から入っています）
- タスクの登録だけ PowerShell 7（`pwsh`）を使います

### Windows PowerShell 5.1 から WinRT を呼ぶ理由

`Windows.Media.Ocr` は WinRT の API です。Windows PowerShell 5.1 からは型を読み込むだけで呼べますが、PowerShell 7（.NET Core 以降）は WinRT をそのまま扱えません。
Python から直接呼ぶには標準外のパッケージ（winrt など）が要ります。そこで、本体は Python の標準ライブラリだけで書き、OCR だけを Windows に最初から入っている 5.1 のワーカーに任せています。

本体はワーカーを 1 つだけ起動し、標準入出力で 1 行に 1 つの JSON をやりとりします。画像ごとに PowerShell を起動しないので、枚数が多くても速く終わります。
OCR は画像を読み取りだけで開き、画像を書き換えません。

## 使い方

`D:\Pictures\Screenshots` は例です。スクリーンショットを保存しているフォルダに置き換えてください。フォルダは必ず渡します（`%USERPROFILE%` などの環境変数と `~` も使えます）。

```powershell
# フォルダの画像を OCR して、JSON を ocr\ に書く
python image_extract_text_windows.py D:\Pictures\Screenshots

# サブフォルダも見る。1 回に 50 枚まで
python image_extract_text_windows.py D:\Pictures\Screenshots -r --max-count 50

# OCR と月フォルダへの移動を、する予定の表示だけにする（何も書かない・動かさない）
python image_extract_text_windows.py D:\Pictures\Screenshots --archive --dry-run

# OCR してから、撮って 14 日たった画像を JSON ごと月フォルダへ移す
python image_extract_text_windows.py D:\Pictures\Screenshots --archive
```

ほかのオプションは `python image_extract_text_windows.py --help` で見られます。

- 対象: `.png` `.jpg` `.jpeg` `.bmp` `.gif` `.tif` `.tiff` `.webp`（WebP は Windows 11 に最初から入っている「WebP 画像拡張機能」で読みます。HEIC は別売りの拡張機能が要るので対象にしていません）
- 処理済みは飛ばす: JSON があり、その `source.file_name` が画像の名前と同じで、画像のほうが新しくなければ読みません。2 回目からは新しい画像だけを読むので、すぐ終わります。`--overwrite` で全部読み直します
- このスクリプトが書いたものではない JSON（`schema` が違う）や、壊れている JSON は、`--overwrite` でも上書きしません。その 1 枚だけを失敗として数え、ほかの画像は続けます
- `-r` のときも、`ocr`・`Originals`・`Thumbnails` という名前のフォルダには入りません（`Originals` と `Thumbnails` は Screenpresso が編集用のデータとサムネイルに使うフォルダ）。`--exclude-dir 名前` で足せます
- 言語: 既定は `ja` です。`--language en-US` などで変えられます
- 優先度: 本体とワーカーのプロセスは既定で「通常以下」で動きます（`--priority idle` / `normal` で変えられます）。ほかのアプリが CPU を使うときは、そちらが先に動きます
- 長い画像: OCR が受け付ける大きさ（長辺 10000px）を超える縦長のキャプチャーなどは、縮めて読み、位置は元の画像の座標に戻して書きます（`image.ocr_scale` が縮めた倍率）
- 出力: 書いた JSON と移した画像のパスを stdout に 1 行に 1 つ出します。`--json` で集計を JSON で出します。進み具合と失敗の理由は stderr に出ます
- 終了コード: 0 = 全部できた（処理するものが無くても 0）/ 1 = 1 枚でも失敗した、または OCR を始められない / 2 = 引数エラー。途中の 1 枚が失敗しても止めず、最後に失敗した枚数と理由を出します

### JSON の置き場

- 画像と同じフォルダの `ocr\` に、画像と同じ名前で書きます（`foo.png` → `ocr\foo.json`）
- 同じフォルダで JSON の名前が別の画像とぶつかる画像は、拡張子ごと残した名前にします（大文字小文字は区別しません）。
  `foo.png` と `foo.jpg` なら `ocr\foo.png.json`・`ocr\foo.jpg.json`。さらに `foo.png.bmp` があれば、`ocr\foo.png.bmp.json` にします。
  ぶつからなくなるまで繰り返すので、2 枚の画像が同じ JSON に書くことはありません
- 後から拡張子違いの画像が増えると、前の `ocr\foo.json` は残ったまま `ocr\foo.png.json` を書きます（古いほうは手で消してください）

## JSON の形

```json
{
  "schema": "image-extract-text-windows/v1",
  "tool": {"name": "image-extract-text-windows", "version": "1.0.0"},
  "source": {
    "file_name": "2026-11-28_19h58_55.png",
    "size_bytes": 88626,
    "modified": "2026-11-28T19:58:55+09:00",
    "captured": "2026-11-28T19:58:55+09:00",
    "captured_from": "name"
  },
  "image": {"width": 1920, "height": 1080, "decoder": "PNG Decoder", "ocr_scale": 1},
  "ocr": {
    "engine": "Windows.Media.Ocr",
    "language": "ja",
    "text_angle": 0,
    "text": "設定を保存しました\nBuild 26100.2033 is ready to install",
    "lines": [
      {
        "text": "設定を保存しました",
        "bbox": {"x": 21, "y": 21, "width": 322, "height": 24},
        "words": [{"text": "設", "bbox": {"x": 21, "y": 22, "width": 21, "height": 19}}]
      }
    ]
  },
  "processed_at": "2026-11-28T20:10:02+09:00",
  "elapsed_ms": 132.4
}
```

- `source.modified` は画像の更新日時、`source.captured` は撮った日時です。`captured_from` はその出どころで、`name` = ファイル名の日時、`created` = ファイルの作成日時です
- `ocr.text` は行を改行でつないだ全文です。`lines[].bbox` と `words[].bbox` は元の画像のピクセル座標（左上が原点）です
- Windows の OCR は日本語を 1 文字ずつの単語で返し、そのまま並べると「設 定」のように空白が入ります。`lines[].text` は、日本語の文字に接する単語の間の空白を詰めてつないだものです（英数字どうしの間の空白は残します）
- 画像の場所は JSON に書きません（`--archive` で動くため）。JSON の場所（`<画像のフォルダ>\ocr\`）と `source.file_name` から画像がわかります

文字で探すときは、たとえば次のように `ocr\` の JSON を検索します（PowerShell 7）。

```powershell
Get-ChildItem D:\Pictures\Screenshots -Recurse -Filter *.json | Select-String '設定を保存' -List | Select-Object Path
```

## 古い画像を月フォルダへ移す（--archive）

- `--archive` を付けたときだけ画像を動かします。`--dry-run` と一緒に付けると、何をどこへ移すかを表示するだけになります
- 対象: フォルダの直下にある画像のうち、撮った日から `--archive-days` 日（既定 14 日）たったもの。サブフォルダ（移した後の月フォルダなど）の画像は動かしません
- 撮った日: ファイル名の日時を使います（Screenpresso の名前 `2026-11-28_19h58_55.png`、その前にウィンドウのタイトルなどを付けた名前、`yyyy-mm-dd`・`yyyymmdd` を拾います）。
  名前に日付が無いもの（`capture_01.png` など）だけ、ファイルの作成日時を使います。OneDrive などで別の PC に同期すると、作成日時が同期した日になることがあるので、名前を優先しています
- 移す先: `<フォルダ>\<yyyy-mm>\`（`--archive-unit day` なら `<フォルダ>\<yyyy-mm-dd>\`）。JSON も `<フォルダ>\<yyyy-mm>\ocr\` へ一緒に移します
- 移す前に OCR を済ませます。OCR に失敗した画像と、`--max-count` で次回に回した画像は、今回は移しません

## タスクスケジューラへの登録

OCR と移動を 1 本のタスクにまとめて、ログオン時と 15 分ごとに動かします。管理者権限は要りません（自分のユーザーのタスクとして登録します）。PowerShell 7 のターミナルで実行します。

初回は、登録する前に `--archive --dry-run` で移す内容を確かめ、`--archive` を手で 1 回動かしておくと安心です。

```powershell
# 登録する内容を表示するだけ
.\register-screenshot-ocr-task.ps1 -Folder D:\Pictures\Screenshots -WhatIf

# ログオン時と 15 分ごとに image_extract_text_windows.py --archive を動かすタスクを登録する（登録済みなら置き換える）
.\register-screenshot-ocr-task.ps1 -Folder D:\Pictures\Screenshots

# 移動はせず、OCR だけにする
.\register-screenshot-ocr-task.ps1 -Folder D:\Pictures\Screenshots -Arguments ''

# 登録状況・トリガー・前回のログ（exit code）を見る
.\register-screenshot-ocr-task.ps1 -Status

# 登録を解除する
.\register-screenshot-ocr-task.ps1 -Unregister
```

- タスク名は既定で `screenshot-ocr` です（`-TaskName` で変えられます。`-Status`・`-Unregister` にも同じ名前を渡します）
- 間隔は `-IntervalMinutes`（5〜1440 分。既定 15 分）で変えられます。`-RunNow` を付けると、登録してすぐ 1 回動かします
- Python は `py`（Python Launcher）か `python` を探して、実体のパスを登録します。別の Python を使うときは `-Python <python.exe のパス>` を渡します
- 15 分ごとにコンソールの窓が開かないよう、`conhost.exe --headless` から `pwsh` を起動します。そのため、タスクの「前回の結果」は常に 0 になります。
  実際の結果は `%LOCALAPPDATA%\screenshot-ocr\task.log`（毎回上書き）の末尾の exit code で確かめます（`-Status` で表示します）
- 1 回の実行は 1 時間で打ち切り、前の実行が残っていれば新しい実行は始めません。バッテリー駆動でも動きます
- pwsh・Python・スクリプト・フォルダはフルパスで登録します。どれかを動かしたり消したりするとタスクは動かなくなり、ログも更新されません。
  `-Status` はそれらのパスが無いと警告して終了コード 1 を返すので、そのときは登録し直してください

## 注意

- OneDrive の「オンラインだけ」のファイル（属性が Offline・RecallOnOpen・RecallOnDataAccess のどれか。開くとダウンロードが始まるもの）は、既定で読まずに飛ばし、件数だけを出します。
  `--include-online-only` を付けると読みます（そのファイルがダウンロードされます）。スクリーンショットのフォルダを OneDrive に置いているときは、「常にこのデバイス上に保持」にしておくと全部読めます
- `--archive` の移動は上書きしません。移す先に同じ名前の画像か JSON があれば、その 1 枚は移さずに失敗として数えます（終了コード 1）。JSON を移せなかったときは、画像も元に戻します
- このスクリプトが書き換えるのは `ocr\` の JSON と、`--archive` での移動だけです。画像の中身は変えません

## テスト

このフォルダで実行します。pytest が要ります（OCR のワーカーを実際に起動するテストは Windows だけで動きます）。

```powershell
python -m pytest tests
```

## ライセンス

MIT License です。リポジトリの [LICENSE](../../../LICENSE) を参照してください。

## 凍結ポリシー

このフォルダは記事公開時点のスナップショットで、公開後は更新しません。不具合が見つかった場合はこの README に errata として追記します。
