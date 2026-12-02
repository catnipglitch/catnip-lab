# japan-map — 都道府県を数字で塗り分ける HyperFrames のブロック

[HyperFrames](https://github.com/heygen-com/hyperframes)（HTML を動画にする道具）で使う、日本の都道府県のコロプレス地図のブロックです。47 都道府県に数字を入れると、区切りごとの色で塗り分け、指定した県に吹き出しで数字を出します（1920×1080・10 秒）。

例として、ふるさと納税の受け入れ額（令和 7 年度、都道府県と県内の市区町村の合計）を入れてあります。数字・区切り・色・文字は、ブロックの外から入れ替えられます（「数字と色を入れ替える」）。

カタログの `spain-map` ブロックを参考に作った派生物です。見た目（太い輪郭・陸の影・吹き出し）は spain-map とは違います。

## ファイル

| ファイル | 中身 |
| --- | --- |
| `compositions/japan-map.html` | ブロック本体。数字と文字は `<html>` の `data-composition-variables` で受け取る |
| `assets/japan-map.js` | 都道府県の地図を SVG に描く部分（`window.JapanMap.draw`） |
| `assets/data/japan-prefs.js` | 都道府県の形（TopoJSON、`window.JAPAN_TOPO`）。国土数値情報 行政区域から作った |
| `assets/fonts/` | Dela Gothic One・Zen Kaku Gothic New Bold（woff2）と、それぞれの OFL |
| `index.html` | ブロックを 1 つ置いただけの見本 |
| `hyperframes.json`・`package.json` | HyperFrames のプロジェクトの設定（CLI は hyperframes@0.9.45 で確かめた） |
| `LICENSE-hyperframes-Apache-2.0.txt` | heygen-com/hyperframes の `LICENSE` の写し |

## 動かす

Node.js が要ります。このフォルダで次を打ちます。

```bash
npx --yes hyperframes@0.9.45 preview
```

```bash
npx --yes hyperframes@0.9.45 render
```

HyperFrames の CLI は利用状況を送る設定が既定で入っています。送らないなら、先に `npx --yes hyperframes@0.9.45 telemetry disable` を打つか、環境変数 `HYPERFRAMES_NO_TELEMETRY=1` を付けて打ちます。

自分のプロジェクトへ入れるときは、`compositions/japan-map.html` と `assets/` の 3 つ（`japan-map.js`・`data/japan-prefs.js`・`fonts/`）を同じ並びで写し、`index.html` と同じように `data-composition-src` で置きます。

## 数字と色を入れ替える

ブロックを置く要素の `data-variable-values` に、替えたい値だけを JSON で書きます。書かなかった値は、`compositions/japan-map.html` の既定値（ふるさと納税の受け入れ額）のままです。

```html
<div data-composition-id="japan-map" data-composition-src="compositions/japan-map.html"
     data-start="0" data-duration="10" data-track-index="1"
     data-variable-values='{"title":"人口あたりの受け入れ額","unit":"円","bins":"5000,10000,20000,40000","highlight":"19,45,13","values":"01:37780,02:8315,…,47:11961"}'></div>
```

| 変数 | 中身 | 既定値 |
| --- | --- | --- |
| `values` | 数字。`コード:値` をカンマでつなぐ。コードは全国地方公共団体コードの上 2 桁（`01` 北海道〜`47` 沖縄県） | ふるさと納税の受け入れ額（億円） |
| `bins` | 色の区切り。昇順で 4 つまで | `100,200,400,800` |
| `color1`〜`color5` | 少ない → 多いの色。区切りが n 個なら `color1`〜`color(n+1)` を使う | クリーム → 濃い朱の 5 色 |
| `highlight` | 吹き出しを出す県のコード。カンマでつなぎ、3 つまで | `01,45,40`（北海道・宮崎県・福岡県） |
| `kicker`・`title`・`subtitle` | 見出しの上の札・見出し・副題 | ふるさと納税の文言 |
| `unit` | 凡例と吹き出しに付ける単位 | `億円` |
| `source` | 下に出す出典 | 総務省と国土数値情報の出典 |

数字を替えたら、`source` も替えた数字の出典に書き替えてください。地図の出典（国土数値情報）は、地図を使う限り残します（「出典とライセンス」）。

人口あたり（受け入れ額 ÷ 住民基本台帳人口、円/人）で塗るときの `values` は次のとおりです。

```text
01:37780,02:8315,03:20734,04:17054,05:20764,06:41745,07:5875,08:15895,09:9840,10:7928,11:1949,12:4689,13:1151,14:2827,15:21128,16:4542,17:9273,18:26674,19:64691,20:14396,21:14002,22:16487,23:5324,24:8935,25:14211,26:10477,27:5387,28:6598,29:3691,30:26300,31:12800,32:10317,33:6996,34:2514,35:4637,36:6416,37:10109,38:16018,39:24639,40:11860,41:46247,42:13749,43:23913,44:11745,45:60295,46:28538,47:11961
```

## 県を指す点（自分で吹き出しや札を付けるとき）

`JapanMap.draw()` の戻り値の `els` には、県ごとに 2 つの点（SVG の座標）があります。

| 点 | 中身 | 使いどころ |
| --- | --- | --- |
| `els[県].p` | 本島の内側に必ず入る点。本島の外接の重心が内側にあり、輪郭から十分に離れていればそれを、そうでなければ本島の中でいちばん輪郭から遠い点を使う | 吹き出しの先・札・ピンなど、県を指すとき |
| `els[県].c` | 本島の外接の重心 | 県を北から南へ並べるなど、順番を決めるとき。形がいびつな県では、県の外や隣の県の上に出る |

```js
var M = JapanMap.draw({ svg: "#map", topo: window.JAPAN_TOPO, width: 964, height: 884, values: values, bins: bins, colors: colors });
var p = M.els["19"].p; // 山梨県を指す点 [x, y]
```

吹き出しの先を `c` に向けると、山梨県が長野県を指すように、隣の県を指してしまうことがあります。県を指すときは `p` を使ってください。点を求める関数は `JapanMap.labelPoint(rings, c)` として外からも呼べます（`rings` は画面の座標の輪の配列で、最初が外周、残りが穴）。

## 動作の制限

- gsap・d3・topojson-client を jsDelivr から読みます。プレビューと書き出しの間はネットにつながっている必要があります
- 小笠原村は地図に入っていません（本土と離れすぎて、地図が小さくなるため）。数字は小笠原村の分を含めたまま入れられます
- 沖縄県は左上の枠に分けて描きます。枠は沖縄本島と先島諸島に合わせてあり、大東諸島は枠の外で切れます
- `values` に無い県は薄い紫（`#c9c5e6`）で塗ります
- 吹き出しの先は、県の本島の内側に必ず入る点（`els[県].p`。下の「県を指す点」）を指します。吹き出しの本体は、その点の上・下・左・右の順に、ほかの吹き出しとほかの吹き出しが指す点にかからない所を探して置きます。本体がまわりの県の上に重なるのは避けられないので、近い県を 3 つ選ぶと、吹き出しが近くの県を覆うことがあります
- 吹き出しの先が指すのは本島だけです。離れた島（北海道の離島・伊豆諸島など）は指しません
- 見出しが長いと 2 行に折り返します。文字の大きさは自動では縮みません
- 書体は全体を woff2 にしたもの（2 つで約 2.2 MB）で、絞り込んでいません
- 確かめたのは hyperframes@0.9.45 の `check`（エラー 0）と `snapshot` だけです。ほかの版では動きが変わることがあります

## 出典とライセンス

このフォルダの中で、ファイルごとにライセンスが違います。

| ファイル | ライセンス |
| --- | --- |
| `compositions/japan-map.html`・`assets/japan-map.js` | Apache License 2.0（spain-map の派生物。下の「spain-map」） |
| `assets/data/japan-prefs.js` | 公共データ利用規約（第 1.0 版）（PDL1.0）。下の「地図のデータ」 |
| `assets/fonts/` | SIL Open Font License 1.1（各 `*-OFL.txt`） |
| そのほか（`index.html`・設定ファイル・この README） | リポジトリの MIT License |

### 地図のデータ

「国土数値情報（行政区域データ）」（国土交通省）（<https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-2026.html>）をもとに catnipglitch が加工して作成。

- 使った版: 2026 年（令和 8 年）1 月 1 日時点、全国（`N03-20260101_GML.zip`）
- 加工したこと: mapshaper で、市区町村の境界を都道府県ごとにまとめ、小笠原村を除き、線を間引いて（0.6%）TopoJSON にした
- 利用条件: [公共データ利用規約（第 1.0 版）](https://www.digital.go.jp/resources/open_data/public_data_license_v1.0)。[国土数値情報ダウンロードサイトの利用規約](https://nlftp.mlit.go.jp/ksj/other/agreement.html)に従い、使うときは出典と、加工したことを書く。加工したものを国が作ったように見せない
- `japan-prefs.js` をさらに加工して使うときは、上の出典に加えて、加工したことを書いてください

### 例の数字（ふるさと納税）

- 受け入れ額: 「ふるさと納税に関する現況調査」（総務省）（<https://www.soumu.go.jp/main_sosiki/jichi_zeisei/czaisei/czaisei_seido/furusato/archive/>）の令和 8 年度調査「各自治体の令和7年度受入額等」を加工して作成。令和 7 年度（2025-04〜2026-03）の受入額で、決算見込み。1,788 団体の金額を、団体コードの上 2 桁で足した（都道府県そのもの＋県内の市区町村）。億円に丸めた
- 人口（人口あたりの例）: 「住民基本台帳に基づく人口、人口動態及び世帯数」（総務省）（<https://www.soumu.go.jp/main_sosiki/jichi_gyousei/daityo/jinkou_jinkoudoutai-setaisuu.html>）の令和 8 年 1 月 1 日現在、都道府県別の人口の計を使い、受入額 ÷ 人口を円に丸めた
- 利用条件: 総務省のサイトの[著作権についての案内](https://www.soumu.go.jp/menu_kyotsuu/policy/tyosaku.html)により、公共データ利用規約（第 1.0 版）に準拠
- 値は「受け入れた額」で、その県に住む人が寄附した額ではありません

### spain-map（Apache License 2.0）

```text
Copyright 2026 HeyGen, Inc.
Licensed under the Apache License, Version 2.0
```

- 元: heygen-com/hyperframes の `registry/blocks/spain-map/spain-map.html`
- ライセンスの本文: `LICENSE-hyperframes-Apache-2.0.txt`
- 流用したのは「TopoJSON → `d3.geoConicConformal` → `d3.geoPath` で地域を描き、コードで値を引いて塗る」仕組みです。spain-map から変えたこと（Apache License 2.0 の 4 条 b）は次のとおりで、`assets/japan-map.js` と `compositions/japan-map.html` の先頭にも書いてあります

| 部分 | spain-map | japan-map |
| --- | --- | --- |
| 地図のデータ | es-atlas の自治州の TopoJSON を、実行中に jsDelivr から `fetch` | 国土数値情報から作った TopoJSON を `assets/data/japan-prefs.js` から読む |
| タイムラインの登録 | `fetch` の後（非同期） | 同期で登録 |
| 投影 | `d3.geoConicConformal()`、中心 0°・39.5° | 標準緯線 33°・44°、中心経度 136° |
| 離島 | カナリア諸島を実際の位置に描く | 沖縄県を枠に分け、小笠原村を省く |
| 数字 | 19 地域の値と最小・最大を HTML に直書き | HyperFrames の変数で外から入れる |
| 塗り分け | 連続のグラデーション | 区切りで段に切った色 |
| 見た目 | 暗い紺の背景・細い境界線・地域の略称 | 太い輪郭・陸の影・白い海岸線・吹き出し |
| 動き | 見出しのワイプ → 地域が表れる → ラベル → 凡例 → 3 地域が光る | 県が北から跳ねて表れる → 少ない県から塗る → 吹き出しが出る |

### 書体

- Dela Gothic One（Copyright 2020 The Dela Gothic Project Authors）: `assets/fonts/DelaGothicOne-OFL.txt`
- Zen Kaku Gothic New（Copyright 2022 The Zen Kaku Gothic Project Authors）: `assets/fonts/ZenKakuGothicNew-OFL.txt`
- どちらも TTF を woff2 に変えただけで、字は絞っていません
