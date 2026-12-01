// 都道府県のコロプレス地図を SVG に描く（japan-map）。
//
// 参考: HyperFrames のカタログの spain-map ブロック（heygen-com/hyperframes、Copyright 2026 HeyGen, Inc.、Apache-2.0）。
// 流用したのは「topojson → d3.geoConicConformal → d3.geoPath で地域の path を描き、コードで値を引いて塗る」仕組み。
// spain-map から変えたこと（Apache-2.0 の 4 条 b の変更の表示。詳しくは README.md）:
//   - 地図の形を手元の JS（window.JAPAN_TOPO。国土数値情報から作った）から読む。spain-map は実行中に jsDelivr から fetch していた
//   - 値・区切り・色を外から渡す（spain-map は値と最小・最大を HTML に直書き）。recolor() で別の値に塗り替えられる
//   - 連続のグラデーションではなく、区切りで段に切った色で塗る
//   - 沖縄県を枠（inset）に分けて描く（spain-map はカナリア諸島を実際の位置に置くので、本土が小さくなる）
//   - 見た目: 太い輪郭・陸の影・白い海岸線（アニメ調）
//
// 使うもの: d3@7（window.d3）、topojson-client@3（window.topojson）、assets/data/japan-prefs.js（window.JAPAN_TOPO）
// 都道府県は全国地方公共団体コードの上 2 桁（"01" 北海道〜"47" 沖縄県）で引く。
(function () {
  "use strict";

  // opts: {
  //   id: clipPath の id の頭（同じページに 2 枚描くときは別にする）
  //   svg: 描く先の <svg>（要素かセレクタ）, topo: window.JAPAN_TOPO, width, height, pad: 余白
  //   values: { "01": 数, ... }  値が無い県は noData の色
  //   bins: 区切り（昇順。n 個）, colors: 色（n + 1 個。少ない → 多い）
  //   inset: { x, y, w, h }（沖縄の枠。省くと沖縄も本土と同じ投影で描く）
  //   ink: 県境の色, shadow: 陸の影の色, landBase: 塗る前の陸の色, coast: 海岸線の色, coastW: 海岸線の太さ, noData: 値が無い県の色
  // }
  // 戻り値: { projection, path, els: { "01": { el, c: [x, y]（本島の中心）, name } }, recolor(values, bins, colors) }
  function draw(opts) {
    var W = opts.width, H = opts.height, pad = opts.pad == null ? 16 : opts.pad;
    var idp = opts.id || "jm";
    var svg = d3.select(opts.svg).attr("viewBox", "0 0 " + W + " " + H).attr("width", W).attr("height", H);
    var all = topojson.feature(opts.topo, opts.topo.objects.prefs).features;
    var inset = opts.inset;
    var mainF = inset ? all.filter(function (f) { return f.properties.pref !== "47"; }) : all;
    var okiF = inset ? all.filter(function (f) { return f.properties.pref === "47"; }) : [];

    function conic() { return d3.geoConicConformal().parallels([33, 44]).rotate([-136, 0]); }
    var proj = conic().fitExtent([[pad, pad], [W - pad, H - pad]], { type: "FeatureCollection", features: mainF });
    var path = d3.geoPath().projection(proj);
    var okiPath = null;
    if (inset) {
      var ip = 16;
      // 枠には沖縄本島と先島諸島を合わせ（東経 130 度より西）、大東諸島は枠の外に出るので切る
      var okiFit = { type: "MultiPoint", coordinates: [[122.9, 24.0], [128.4, 27.0]] };
      var okiProj = conic().rotate([-126, 0]).fitExtent([[inset.x + ip, inset.y + ip], [inset.x + inset.w - ip, inset.y + inset.h - ip]], okiFit);
      svg.append("defs").append("clipPath").attr("id", idp + "-inset-clip").append("rect")
        .attr("x", inset.x).attr("y", inset.y).attr("width", inset.w).attr("height", inset.h).attr("rx", 14);
      okiPath = d3.geoPath().projection(okiProj);
    }
    function pathOf(f) { return f.properties.pref === "47" && okiPath ? okiPath : path; }

    function binOf(v, bins) { var b = 0; for (var i = 0; i < bins.length; i++) if (v >= bins[i]) b = i + 1; return b; }
    function fillOf(pref, vals, bins, colors) {
      var v = vals[pref];
      if (v == null || isNaN(v)) return opts.noData || "#c9c5e6";
      return colors[Math.min(binOf(v, bins), colors.length - 1)];
    }

    var cam = svg.append("g").attr("class", "cam");
    if (inset) {
      // 沖縄の枠（本土と縮尺が違うことを、枠で分けて見せる）
      cam.append("rect").attr("class", "inset-frame").attr("x", inset.x).attr("y", inset.y).attr("width", inset.w).attr("height", inset.h)
        .attr("rx", 14).attr("fill", "rgba(255,255,255,0.08)")
        .attr("stroke", opts.coast || "#f5f1ea").attr("stroke-width", 4).attr("stroke-dasharray", "12 8");
    }
    // 陸の影と、塗る前の陸（全部の都道府県を 1 つにまとめる。沖縄は枠の中で別に）
    [[mainF, path], [okiF, okiPath]].forEach(function (pair) {
      if (!pair[0].length) return;
      var land = topojson.merge(opts.topo, opts.topo.objects.prefs.geometries.filter(function (g) { return pair[0].some(function (f) { return f.properties.pref === g.properties.pref; }); }));
      var clip = pair[0] === okiF ? "url(#" + idp + "-inset-clip)" : null;
      cam.append("path").attr("class", "land-shadow").attr("clip-path", clip).attr("d", pair[1](land)).attr("fill", opts.shadow || "#141033").attr("transform", "translate(5,7)");
      cam.append("path").attr("class", "land-base").attr("clip-path", clip).attr("d", pair[1](land)).attr("fill", opts.landBase || "#f5f1ea")
        .attr("stroke", opts.coast || "#f5f1ea").attr("stroke-width", opts.coastW || 6).attr("stroke-linejoin", "round");
    });
    var g = cam.append("g").attr("class", "prefs");
    var els = {};
    all.forEach(function (f) {
      var pref = f.properties.pref, p = pathOf(f), d = p(f);
      if (!d) return;
      // 吹き出しの位置には、いちばん大きい形（本島）の中心を使う（離島の多い県で中心が海に出ないように）
      var polys = f.geometry.type === "Polygon" ? [f.geometry.coordinates] : f.geometry.coordinates;
      var big = polys.map(function (c) { return { type: "Polygon", coordinates: c }; }).sort(function (a, b) { return p.area(b) - p.area(a); })[0];
      var el = g.append("path").attr("class", "pref").attr("clip-path", pref === "47" && inset ? "url(#" + idp + "-inset-clip)" : null).attr("d", d).attr("data-pref", pref)
        .attr("fill", fillOf(pref, opts.values || {}, opts.bins, opts.colors))
        .attr("stroke", opts.ink || "#0b0816")
        .attr("stroke-width", 1.6).attr("stroke-linejoin", "round").attr("vector-effect", "non-scaling-stroke");
      els[pref] = { el: el.node(), c: p.centroid(big), name: f.properties.name };
    });
    function recolor(vals, bins, colors) {
      var out = {};
      Object.keys(els).forEach(function (k) { out[k] = fillOf(k, vals, bins || opts.bins, colors || opts.colors); });
      return out;
    }
    return { projection: proj, path: path, els: els, cam: cam.node(), recolor: recolor };
  }

  window.JapanMap = { draw: draw };
})();
