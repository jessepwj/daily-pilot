/* The pixel town. Two parts:
   1. PixelPeople: little people, a cat and thought bubbles drawn from colour tables (no picture files),
      so every person can have their own hair, skin and clothes, by day and by night.
   2. The stage: one day replayed on the town map: walk, arrive, talk, move on; the clock runs and night falls.
   Everything the page shows is also in the HTML below the stage; this script only adds the replay. */
(function (root) {
  "use strict";
  var W = 16, H = 22;
  var HEAD = {
    d: ["................", "................", "....oooooooo....", "...ohhhhhhhho...", "..ohhHhhhhhhho..", "..ohhhhhhhhhho..",
        "..ohhsssssshho..", "..ohssssssssho..", "..ossessssesso..", "..ossessssesso..", "..oscsssssscso..", "...osssssssso..."],
    u: ["................", "................", "....oooooooo....", "...ohhhhhhhho...", "..ohhHhhhhhhho..", "..ohhhhhhhhhho..",
        "..ohhhhhhhhhho..", "..ohhhhhhhhhho..", "..ohhhhhhhhhho..", "..oshhhhhhhhso..", "..oshhhhhhhhso..", "...oshhhhhhso..."],
    r: ["................", "................", "....oooooooo....", "...ohhhhhhhho...", "..ohhHhhhhhhho..", "..ohhhhhhhhhho..",
        "..ohhhhhhsssso..", "..ohhhhhssssso..", "..ohhhhsssesso..", "..ohhhhsssesso..", "..ohhhssssssso..", "...ohhsssssso..."]
  };
  var TORSO = {
    d: ["....otttttto....", "...otttttttto...", "..otTttttttTto..", "..otTttttttTto..", "..osTttttttTso.."],
    r: [".....otttto.....", "....otttttto....", "....ottTTtto....", "....ottTTtto....", "....ottsstto...."]
  };
  TORSO.u = TORSO.d;
  var LEGS = {
    d: [["...oppppppppo...", "...opppoopppo...", "...opppoopppo...", "...obbboobbbo...", "....ooo..ooo...."],
        ["...oppppppppo...", "...opppoopppo...", "...opppoobbbo...", "...obbbo.ooo....", "....ooo........."]],
    r: [["....oppppppo....", ".....oppppo.....", ".....oppppo.....", ".....obbbbbo....", "......ooooo....."],
        ["....oppppppo....", "...opppoopppo...", "..opppo..opppo..", "..obbo....obbbo.", "...oo......ooo.."]]
  };
  function mirror(rows) { return rows.map(function (r) { return r.split("").reverse().join(""); }); }
  LEGS.d.push(mirror(LEGS.d[1]));
  LEGS.u = LEGS.d;

  /* hair styles: extra pixels painted over the plain head (rows counted from the top of the head) */
  var STYLE = {
    short: {},
    long: {
      d: [[10, "..hh........hh.."], [11, "..hho......ohh.."], [12, "..hho......ohh.."], [13, "..oho......oho.."], [14, "...o........o..."]],
      u: [[11, "..ohhhhhhhhhho.."], [12, "..ohhhhhhhhhho.."], [13, "...ohhhhhhhho..."], [14, "....oooooooo...."]],
      r: [[10, "..ohhh.........."], [11, "..ohhh.........."], [12, "..ohhho........."], [13, "..ohho.........."], [14, "...oo..........."]]
    },
    bun: {
      d: [[0, "......oooo......"], [1, ".....ohhhho....."]],
      u: [[0, "......oooo......"], [1, ".....ohhhho....."]],
      r: [[0, "....oooo........"], [1, "...ohhhho......."]]
    },
    cap: {
      d: [[2, "....oooooooo...."], [3, "...okkkkkkkko..."], [4, "..okkkkkkkkkko.."], [5, "..oKKKKKKKKKKo.."]],
      u: [[2, "....oooooooo...."], [3, "...okkkkkkkko..."], [4, "..okkkkkkkkkko.."], [5, "..okkkkkkkkkko.."]],
      r: [[2, "....oooooooo...."], [3, "...okkkkkkkko..."], [4, "..okkkkkkkkkko.."], [5, "..okkkkkkKKKKKo."]]
    },
    thin: {
      d: [[3, "...osssssssso..."], [4, "..ohssssssssho.."], [5, "..ohssssssssho.."], [6, "..ohssssssssho.."]],
      u: [[3, "...osssssssso..."], [4, "..ohssssssssho.."], [5, "..ohhsssssshho.."]],
      r: [[3, "...ohsssssso...."], [4, "..ohhssssssso..."], [5, "..ohhhssssssso.."]]
    }
  };
  var GLASSES = { d: [[8, "...ogggssgggo..."], [9, "..osgwgssgwgso.."]], r: [[8, ".........ggg...."], [9, ".........gwg...."]] };

  function rgb(hex) { var n = parseInt(String(hex).slice(1), 16) || 0; return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
  function tone(hex, k, night) {
    var c = rgb(hex).map(function (v) { return Math.max(0, Math.min(255, Math.round(v * k))); });
    if (night) c = [Math.round(c[0] * .46 + 10), Math.round(c[1] * .52 + 16), Math.round(c[2] * .78 + 44)];
    return "rgb(" + c[0] + "," + c[1] + "," + c[2] + ")";
  }
  function palette(look, night) {
    var cap = look.cap || "#d95763";
    return {
      o: tone("#2a2238", 1, night), h: tone(look.hair, 1, night), H: tone(look.hair, 1.35, night), s: tone(look.skin, 1, night), S: tone(look.skin, .82, night),
      c: tone(look.skin, .9, night), e: tone("#2a2238", 1, night), t: tone(look.top, 1, night), T: tone(look.top, .78, night),
      p: tone(look.pants, 1, night), P: tone(look.pants, .8, night), b: tone(look.shoes || "#3b3349", 1, night),
      k: tone(cap, 1, night), K: tone(cap, .78, night), a: tone(look.scarf || look.top, 1, night), g: tone("#2a2238", 1, night), w: tone("#e8f6ff", 1, night)
    };
  }
  function paint(ctx, rows, y0, pal, x0) {
    for (var y = 0; y < rows.length; y++) {
      var row = rows[y];
      for (var x = 0; x < row.length; x++) {
        var ch = row.charAt(x);
        if (ch === ".") continue;
        ctx.fillStyle = pal[ch] || "#f0f";
        ctx.fillRect((x0 || 0) + x, y0 + y, 1, 1);
      }
    }
  }

  /* One sheet per person: 3 frames across (stand, step, step), rows = facing down, up, right (left is drawn mirrored). */
  function makeSheet(look, night) {
    var cv = document.createElement("canvas");
    cv.width = W * 3; cv.height = H * 3;
    var ctx = cv.getContext("2d"), pal = palette(look, night), kid = !!look.kid;
    ["d", "u", "r"].forEach(function (dir, di) {
      for (var f = 0; f < 3; f++) {
        var legs = LEGS[dir][Math.min(f, LEGS[dir].length - 1)], torso = TORSO[dir].slice();
        if (look.scarf) {
          torso[0] = torso[0].replace(/t/g, "a");
          if (dir === "d") torso[1] = torso[1].substring(0, 5) + "a" + torso[1].substring(6);
        }
        if (kid) torso = [torso[0], torso[2], torso[4]];           /* a child: the same head on a shorter body */
        var legRows = kid ? [legs[0], legs[3], legs[4]] : legs;
        var bodyH = torso.length + legRows.length, top = H - bodyH - 12 + (f === 0 ? 0 : 1);
        ctx.save(); ctx.translate(f * W, di * H);
        paint(ctx, legRows, H - legRows.length, pal);
        paint(ctx, torso, H - bodyH, pal);
        paint(ctx, HEAD[dir], top, pal);
        ((STYLE[look.style || "short"] || {})[dir] || []).forEach(function (it) { paint(ctx, [it[1]], top + it[0], pal); });
        if (look.glasses && GLASSES[dir]) GLASSES[dir].forEach(function (it) { paint(ctx, [it[1]], top + it[0], pal); });
        ctx.restore();
      }
    });
    cv.headTop = kid ? 4 : 0;
    return cv;
  }

  /* The cat (the narrator who follows you around): two walking frames from the side, one sitting, facing you. */
  var CAT_SIDE = [
    ["........o...o.", ".o.....oOo.oOo", "oOo....oOOOOOo", "oOo....oggOggo", "oOo....oOeOOeo", ".oOoooooOOwwOo", ".oOOODOODaaaao", ".oOOODOODOOOo.", ".oOOOOOOOOOo..", "..oOo.oOooOo..", "..ooo.ooo.oo.."],
    ["........o...o.", "o......oOo.oOo", "oOo....oOOOOOo", ".oOo...oggOggo", ".oOo...oOeOOeo", ".oOoooooOOwwOo", ".oOOODOODaaaao", ".oOOODOODOOOo.", ".oOOOOOOOOOo..", ".oOo..oOo.oOo.", ".ooo..ooo.ooo."]
  ];
  var CAT_SIT = [".o.......o.", "oOo.....oOo", "oOOoooooOOo", "oOOOOOOOOOo", "ogggOOOgggo", "oOeOOOOOeOo", "oOOOwpwOOOo", ".oaaaaaaao.", ".oOOwwwOOo.", ".oOOwwwOOo.", "..ooooooo.."];
  function makeCat(night) {
    var cv = document.createElement("canvas");
    cv.width = 14 * 2 + 11; cv.height = 11;
    var ctx = cv.getContext("2d");
    var pal = { o: tone("#3a2418", 1, night), O: tone("#f08a24", 1, night), D: tone("#c9661a", 1, night), w: tone("#fff4e2", 1, night),
                g: tone("#2ec4b6", 1, night), a: tone("#2ec4b6", 1, night), e: tone("#2a2238", 1, night), p: tone("#ff9aa2", 1, night) };
    paint(ctx, CAT_SIDE[0], 0, pal, 0); paint(ctx, CAT_SIDE[1], 0, pal, 14); paint(ctx, CAT_SIT, 0, pal, 28);
    return cv;
  }

  /* Thought bubbles: a 13x14 white bubble with a 7x7 picture inside. */
  var ICONS = {
    dots:  [".......", ".......", ".......", ".k.k.k.", ".......", ".......", "......."],
    chat:  [".......", "kkkkkk.", ".......", "kkkk...", ".......", "kkkkk..", "......."],
    phone: [".kk....", "kkk....", "kk.....", ".kk....", "..kk.kk", "...kkkk", "....kk."],
    bulb:  ["..yyy..", ".yyyyy.", ".yyyyy.", ".yyyyy.", "..yyy..", "..kkk..", "...k..."],
    sweat: ["...b...", "...b...", "..bbb..", ".bbbbb.", ".bbbbb.", ".bbbbb.", "..bbb.."],
    check: ["......g", ".....gg", "g...gg.", "gg.gg..", ".ggg...", "..g....", "......."],
    heart: [".rr.rr.", "rrrrrrr", "rrrrrrr", "rrrrrrr", ".rrrrr.", "..rrr..", "...r..."],
    cloud: [".......", ".kkk...", "k...k..", "k.kkkk.", ".k....k", "..kkkk.", "......."],
    anger: ["..r.r..", ".rr.rr.", ".......", ".rr.rr.", "..r.r..", ".......", "......."],
    note:  ["...ppp.", "...p.p.", "...p.p.", "...p...", ".ppp...", "pppp...", ".pp...."],
    star:  ["...y...", "...y...", "yyyyyyy", ".yyyyy.", ".yyyyy.", ".yy.yy.", "y.....y"],
    coin:  ["..yyy..", ".yoooy.", "yoyyyoy", "yoyyyoy", "yoyyyoy", ".yoooy.", "..yyy.."],
    zzz:   ["bbbb...", "..b....", ".b..bbb", "bbbb.b.", "....bbb", ".......", "......."],
    moon:  ["..yyy..", ".yy....", "yy.....", "yy.....", "yy.....", ".yy...y", "..yyyy."],
    sun:   ["o..o..o", "..yyy..", ".yyyyy.", "oyyyyyo", ".yyyyy.", "..yyy..", "o..o..o"],
    bowl:  [".k.k.k.", "..k.k..", ".......", "rrrrrrr", "rrrrrrr", ".rrrrr.", "..rrr.."],
    cup:   [".k.k...", "..k.k..", "nnnnn..", "nnnnnnn", "nnnnn.n", "nnnnnn.", ".nnn..."],
    bag:   ["..kkk..", ".k...k.", "ttttttt", "ttttttt", "ttttttt", "ttttttt", "ttttttt"],
    book:  [".......", "bbb.bbb", "bkkbkkb", "b..b..b", "bkkbkkb", "bbbbbbb", "......."],
    plus:  ["..ggg..", "..ggg..", "ggggggg", "ggggggg", "ggggggg", "..ggg..", "..ggg.."],
    pen:   [".....kk", "....kyk", "...kyk.", "..kyk..", ".kyk...", "kkk....", "kk....."],
    drop:  ["b...b..", "b...b..", "..b...b", "..b...b", "b...b..", "b...b..", "......."]
  };
  var ICON_PAL = { k: "#2a2238", r: "#e5484d", y: "#ffc21a", o: "#f08a24", b: "#3b82f6", g: "#22a85a", p: "#8b5cf6", n: "#8a5a3a", t: "#2ec4b6" };
  var BW = 13, BH = 14;
  function makeBubbles() {
    var names = Object.keys(ICONS), cv = document.createElement("canvas"), at = {};
    cv.width = BW * names.length; cv.height = BH;
    var ctx = cv.getContext("2d");
    names.forEach(function (name, i) {
      var x0 = i * BW;
      ctx.fillStyle = "#2a2238"; ctx.fillRect(x0 + 1, 0, 11, 12); ctx.fillRect(x0, 1, 13, 10);
      ctx.fillRect(x0 + 5, 12, 3, 1); ctx.fillRect(x0 + 6, 13, 1, 1);
      ctx.fillStyle = "#ffffff"; ctx.fillRect(x0 + 1, 1, 11, 10); ctx.fillRect(x0 + 6, 11, 1, 2);
      paint(ctx, ICONS[name], 2, ICON_PAL, x0 + 3);
      at[name] = x0;
    });
    return { cv: cv, at: at };
  }

  root.PixelPeople = { W: W, H: H, BW: BW, BH: BH, makeSheet: makeSheet, makeCat: makeCat, makeBubbles: makeBubbles };
})(window);

(function () {
  "use strict";
  var doc = document, html = doc.documentElement, PP = window.PixelPeople;
  function $(id) { return doc.getElementById(id); }
  var stage = $("px-stage"), cv = $("px-canvas"), dataEl = $("px-data");
  if (!stage || !cv || !dataEl || !cv.getContext || !PP) return;
  var D;
  try { D = JSON.parse(dataEl.textContent || "null"); } catch (e) { return; }
  if (!D || !D.town || !D.stops || !D.stops.length || !D.town.day) return;

  var motion = html.getAttribute("data-motion") || "full";
  var T = D.town, MW = T.w, MH = T.h, CELL = T.cell, COLS = Math.floor(MW / CELL), ROWS = Math.floor(MH / CELL), PAD_B = 64;
  var stops = D.stops, ctx = cv.getContext("2d");

  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
  function ease(t) { return t < .5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2; }
  function hhmm(m) { m = ((Math.round(m) % 1440) + 1440) % 1440; var h = Math.floor(m / 60), mm = m % 60; return (h < 10 ? "0" : "") + h + ":" + (mm < 10 ? "0" : "") + mm; }
  function placeOf(id) { return T.places[id] || T.places[T.home]; }
  function standOf(id) { var p = placeOf(id); return p.stand || p.spot; }

  /* ---------- streets: which 8px cells can be walked on, and the way between two points ---------- */
  var walk = new Uint8Array(COLS * ROWS), pen = new Float32Array(COLS * ROWS), cells = [];
  (T.walk || []).forEach(function (row, y) { for (var x = 0; x < COLS && x < row.length; x++) walk[y * COLS + x] = row.charCodeAt(x) === 49 ? 1 : 0; });
  function ok(x, y) { return x >= 0 && y >= 0 && x < COLS && y < ROWS && walk[y * COLS + x] === 1; }
  for (var gy = 0; gy < ROWS; gy++) for (var gx = 0; gx < COLS; gx++) {
    if (!ok(gx, gy)) continue;
    /* keep to the lower half of a street: lamp posts stand along the top edge, and walkers should pass in front of them */
    pen[gy * COLS + gx] = (ok(gx, gy - 1) ? 0 : 1.6) + (ok(gx, gy + 1) ? 0 : .2) + (ok(gx - 1, gy) ? 0 : .7) + (ok(gx + 1, gy) ? 0 : .7);
    if (ok(gx, gy - 1) && ok(gx, gy + 1) && ok(gx - 1, gy) && ok(gx + 1, gy)) cells.push([gx, gy]);
  }
  function nearest(cx, cy) {
    cx = clamp(cx, 0, COLS - 1); cy = clamp(cy, 0, ROWS - 1);
    if (ok(cx, cy)) return [cx, cy];
    for (var r = 1; r < 30; r++) for (var dy = -r; dy <= r; dy++) for (var dx = -r; dx <= r; dx++) {
      if (Math.max(Math.abs(dx), Math.abs(dy)) === r && ok(cx + dx, cy + dy)) return [cx + dx, cy + dy];
    }
    return [cx, cy];
  }
  var DX = [1, -1, 0, 0], DY = [0, 0, 1, -1];
  function findPath(ax, ay, bx, by) {
    var a = nearest(Math.floor(ax / CELL), Math.floor(ay / CELL)), b = nearest(Math.floor(bx / CELL), Math.floor(by / CELL));
    var N = COLS * ROWS, start = a[1] * COLS + a[0], goal = b[1] * COLS + b[0];
    function centre(c) { return [(c % COLS) * CELL + CELL / 2, Math.floor(c / COLS) * CELL + CELL / 2]; }
    if (start === goal) return [centre(goal)];
    var g = new Float32Array(N * 4), from = new Int32Array(N * 4), heap = [], i;
    for (i = 0; i < N * 4; i++) { g[i] = 1e9; from[i] = -1; }
    function push(k, f) {
      heap.push([f, k]); var n = heap.length - 1;
      while (n > 0) { var p = (n - 1) >> 1; if (heap[p][0] <= heap[n][0]) break; var t = heap[p]; heap[p] = heap[n]; heap[n] = t; n = p; }
    }
    function pop() {
      var top = heap[0], last = heap.pop();
      if (heap.length) {
        heap[0] = last; var n = 0;
        for (;;) { var l = n * 2 + 1, r = l + 1, m = n; if (l < heap.length && heap[l][0] < heap[m][0]) m = l; if (r < heap.length && heap[r][0] < heap[m][0]) m = r; if (m === n) break; var t = heap[m]; heap[m] = heap[n]; heap[n] = t; n = m; }
      }
      return top;
    }
    for (i = 0; i < 4; i++) { g[start * 4 + i] = 0; push(start * 4 + i, 0); }
    var tx = b[0], ty = b[1], end = -1;
    while (heap.length) {
      var cur = pop(), k = cur[1], c = k >> 2, d = k & 3, cx = c % COLS, cy = Math.floor(c / COLS), gk = g[k];
      if (c === goal) { end = k; break; }
      if (cur[0] - Math.abs(cx - tx) - Math.abs(cy - ty) > gk + 1e-3) continue;
      for (var nd = 0; nd < 4; nd++) {
        var nx = cx + DX[nd], ny = cy + DY[nd];
        if (!ok(nx, ny)) continue;
        var nc = ny * COLS + nx, nk = nc * 4 + nd, cost = gk + 1 + pen[nc] + (nd === d ? 0 : .9);
        if (cost < g[nk]) { g[nk] = cost; from[nk] = k; push(nk, cost + Math.abs(nx - tx) + Math.abs(ny - ty)); }
      }
    }
    if (end < 0) return [];
    var pts = [];
    for (var kk = end; kk >= 0; kk = from[kk]) { pts.push(centre(kk >> 2)); if ((kk >> 2) === start) break; }
    pts.reverse();
    return tidy(pts);
  }
  function tidy(pts) {       /* drop repeated points and the middle of straight runs */
    var out = [];
    pts.forEach(function (p) {
      var n = out.length;
      if (n && Math.abs(out[n - 1][0] - p[0]) < .01 && Math.abs(out[n - 1][1] - p[1]) < .01) return;
      if (n >= 2) {
        var a = out[n - 2], b = out[n - 1];
        if ((Math.abs(a[0] - b[0]) < .01 && Math.abs(b[0] - p[0]) < .01) || (Math.abs(a[1] - b[1]) < .01 && Math.abs(b[1] - p[1]) < .01)) { out[n - 1] = p; return; }
      }
      out.push(p);
    });
    return out;
  }
  function lengthOf(pts, from) { var L = 0, x = from[0], y = from[1]; pts.forEach(function (p) { L += Math.hypot(p[0] - x, p[1] - y); x = p[0]; y = p[1]; }); return L; }
  function cutAt(pts, from, frac) {       /* the first `frac` of a path, as a path */
    var want = lengthOf(pts, from) * frac, out = [], x = from[0], y = from[1];
    for (var i = 0; i < pts.length; i++) {
      var seg = Math.hypot(pts[i][0] - x, pts[i][1] - y);
      if (seg >= want) { var t = seg ? want / seg : 0; out.push([x + (pts[i][0] - x) * t, y + (pts[i][1] - y) * t]); return out; }
      out.push(pts[i]); want -= seg; x = pts[i][0]; y = pts[i][1];
    }
    return out;
  }

  /* ---------- the day's legs: from home, stop to stop, and home again (worked out once) ---------- */
  function legBetween(fromId, fromPos, toId) {
    var fp = fromId ? placeOf(fromId) : null, tp = placeOf(toId), pts = [], cur = fromPos;
    if (fromId === toId) return [];
    if (fp && fp.spot[0] === tp.spot[0] && fp.spot[1] === tp.spot[1]) return [standOf(toId)];     /* two corners of the same park */
    if (fp) { (fp.path || []).slice().reverse().forEach(function (p) { pts.push(p); }); pts.push(fp.spot); cur = fp.spot; }
    pts = pts.concat(findPath(cur[0], cur[1], tp.spot[0], tp.spot[1]));
    pts.push(tp.spot);
    (tp.path || []).forEach(function (p) { pts.push(p); });
    pts.push(standOf(toId));
    return tidy(pts);
  }
  var homePos = standOf(T.home), legs = [], stopPos = [], legHome = [];
  (function () {
    var at = T.home, pos = homePos;
    stops.forEach(function (s, i) {
      var leg, to;
      if (s.place === "road" || !T.places[s.place]) {
        var next = null;
        for (var j = i + 1; j < stops.length; j++) if (stops[j].place !== "road" && T.places[stops[j].place]) { next = stops[j].place; break; }
        if (next && next !== at) { var whole = legBetween(at, pos, next); leg = cutAt(whole, pos, .5); }
        else leg = legBetween(at, pos, "road");
        to = leg.length ? leg[leg.length - 1] : pos; at = null;
      } else { leg = legBetween(at, pos, s.place); to = standOf(s.place); at = s.place; }
      legs.push(leg); stopPos.push(to); pos = to;
    });
    legHome = legBetween(at, pos, T.home);
  })();
  var route = [homePos];
  legs.forEach(function (l) { route = route.concat(l); });

  /* ---------- who is on stage ---------- */
  var bubbles = PP.makeBubbles(), catDay = PP.makeCat(false), catNight = PP.makeCat(true);
  function Actor(look, name) {
    this.x = 0; this.y = 0; this.dir = "d"; this.step = 0; this.moving = false; this.alpha = 1; this.name = name || "";
    this.emote = ""; this.kid = !!(look && look.kid); this.cat = !look; this.sit = false; this.tag = null;
    if (look) { this.sheet = PP.makeSheet(look, false); this.sheetN = PP.makeSheet(look, true); }
  }
  var player = new Actor(D.player || {}, "你"), cat = new Actor(null, D.narrator || "小航"), actors = [player, cat], npcs = [], walkers = [];
  var trail = [];

  function* wait(sec) { var t = 0; while (t < sec) t += (yield) || 0; }
  function* moveAlong(a, pts, speed) {
    a.moving = true;
    for (var i = 0; i < pts.length; i++) {
      for (;;) {
        var dx = pts[i][0] - a.x, dy = pts[i][1] - a.y, dist = Math.hypot(dx, dy);
        if (dist < .6) { a.x = pts[i][0]; a.y = pts[i][1]; break; }
        a.dir = Math.abs(dx) >= Math.abs(dy) ? (dx > 0 ? "r" : "l") : (dy > 0 ? "d" : "u");
        var dt = (yield) || 0, s = Math.min(dist, speed * dt);
        a.x += dx / dist * s; a.y += dy / dist * s; a.step += s;
      }
    }
    a.moving = false;
  }
  function* fade(a, to, sec) { var from = a.alpha, t = 0; while (t < sec) { t += (yield) || 0; a.alpha = from + (to - from) * clamp(t / sec, 0, 1); } a.alpha = to; }
  function* all(gens) { gens.forEach(function (g) { g.next(); }); var live = gens; while (live.length) { var dt = (yield) || 0; live = live.filter(function (g) { return !g.next(dt).done; }); } }

  /* ---------- camera, clock, sky ---------- */
  var cw = 2, ch = 2, dpr = 1, zFollow = 3, zOver = 1, cam = { x: MW / 2, y: MH / 2, z: 1, mode: "over" };
  var clock = stops[0].mins - 30, nightFixed = -1, rain = false, routeT = 0, routeA = 0, lift = 0, zPose = 0, shotDx = 0;
  function nightAt(m) { m = ((m % 1440) + 1440) % 1440; if (m < 300) return 1; if (m < 420) return 1 - (m - 300) / 120; if (m < 1020) return 0; if (m < 1170) return (m - 1020) / 150; return 1; }
  function warmAt(m) { m = ((m % 1440) + 1440) % 1440; return Math.max(0, 1 - Math.abs(m - 1085) / 85, 1 - Math.abs(m - 365) / 60); }
  function resize() {
    var r = stage.getBoundingClientRect();
    dpr = Math.min(3, window.devicePixelRatio || 1);
    cw = Math.max(2, Math.round(r.width * dpr)); ch = Math.max(2, Math.round(r.height * dpr));
    if (cv.width !== cw || cv.height !== ch) { cv.width = cw; cv.height = ch; }
    zFollow = zPose || Math.max(1, Math.round((r.width < 560 ? 1.7 : r.width < 1000 ? 2 : 2.4) * dpr));
    zOver = Math.min(cw / MW, ch / MH, zFollow);
  }
  function camGoal() {
    if (cam.mode === "over") return [MW / 2, MH / 2, zOver];
    var z = zFollow, vw = cw / z, vh = ch / z, fx = player.x + shotDx, fy = player.y - 8 + lift * dpr / z;
    var pad = Math.min(PAD_B, 10 + lift * dpr / z);      /* room below the map: only as much as the dialogue box needs */
    return [vw >= MW ? MW / 2 : clamp(fx, vw / 2, MW - vw / 2), vh >= MH + pad ? (MH + pad) / 2 : clamp(fy, vh / 2, MH + pad - vh / 2), z];
  }
  function camStep(dt, snap) {
    var g = camGoal();
    if (snap) { cam.x = g[0]; cam.y = g[1]; cam.z = g[2]; return; }
    var k = 1 - Math.exp(-dt * 5), kz = 1 - Math.exp(-dt * 3.2);
    cam.x += (g[0] - cam.x) * k; cam.y += (g[1] - cam.y) * k; cam.z += (g[2] - cam.z) * kz;
    if (Math.abs(g[2] - cam.z) < .01) cam.z = g[2];
  }

  /* ---------- drawing ---------- */
  var imgDay = new Image(), imgNight = new Image(), ready = 0;
  function drawActor(a, n) {
    if (a.alpha <= .01) return;
    var x = Math.round(a.x), y = Math.round(a.y);
    ctx.globalAlpha = a.alpha * .28; ctx.fillStyle = "#000"; ctx.fillRect(x - (a.cat ? 5 : 6), y - 1, a.cat ? 10 : 12, 2); ctx.fillRect(x - (a.cat ? 4 : 5), y + 1, a.cat ? 8 : 10, 1);
    ctx.globalAlpha = a.alpha;
    var top;
    if (a.cat) {
      var sx = a.sit ? 28 : (Math.floor(a.step / 5) % 2) * 14, sw = a.sit ? 11 : 14, flip = !a.sit && a.dir === "l";
      top = y - 10;
      ctx.save(); ctx.translate(x, 0); if (flip) ctx.scale(-1, 1);
      ctx.drawImage(catDay, sx, 0, sw, 11, -Math.floor(sw / 2), top, sw, 11);
      if (n > 0) { ctx.globalAlpha = a.alpha * n; ctx.drawImage(catNight, sx, 0, sw, 11, -Math.floor(sw / 2), top, sw, 11); }
      ctx.restore();
    } else {
      var f = a.moving ? [0, 1, 0, 2][Math.floor(a.step / 5) % 4] : 0, row = a.dir === "d" ? 0 : a.dir === "u" ? 1 : 2;
      top = y - 21;
      ctx.save(); ctx.translate(x, 0); if (a.dir === "l") ctx.scale(-1, 1);
      ctx.drawImage(a.sheet, f * 16, row * 22, 16, 22, -8, top, 16, 22);
      if (n > 0) { ctx.globalAlpha = a.alpha * n; ctx.drawImage(a.sheetN, f * 16, row * 22, 16, 22, -8, top, 16, 22); }
      ctx.restore();
      if (a.kid) top += 4;
    }
    ctx.globalAlpha = a.alpha;
    if (a.emote && bubbles.at[a.emote] != null) {
      var bob = Math.round(Math.sin(now * 4 + a.x) * 1);
      ctx.drawImage(bubbles.cv, bubbles.at[a.emote], 0, PP.BW, PP.BH, x - 6, top - PP.BH - 1 + bob, PP.BW, PP.BH);
    }
    ctx.globalAlpha = 1;
  }
  function drawRoute(n) {
    var total = lengthOf(route.slice(1), route[0]), upto = total * routeT, x = route[0][0], y = route[0][1], run = 0, next = 0;
    ctx.globalAlpha = routeA;
    for (var i = 1; i < route.length && run < upto; i++) {
      var dx = route[i][0] - x, dy = route[i][1] - y, seg = Math.hypot(dx, dy);
      while (next <= run + seg && next <= upto) {
        var t = seg ? (next - run) / seg : 0, px = Math.round(x + dx * t), py = Math.round(y + dy * t);
        ctx.fillStyle = "#3b2a12"; ctx.fillRect(px - 2, py - 2, 4, 4);
        ctx.fillStyle = n > .5 ? "#ffe9a8" : "#ffd24a"; ctx.fillRect(px - 1, py - 1, 2, 2);
        next += 7;
      }
      run += seg; x = route[i][0]; y = route[i][1];
    }
    ctx.globalAlpha = 1;
  }
  function drawPins(z, ox, oy) {
    var total = lengthOf(route.slice(1), route[0]) || 1, run = 0, groups = {}, order = [], pos = homePos, r = Math.round(9 * dpr);
    stops.forEach(function (s, i) {
      run += lengthOf(legs[i], pos); pos = stopPos[i];
      if (run / total > routeT + .001) return;
      var key = Math.round(pos[0]) + "," + Math.round(pos[1]);
      if (!groups[key]) { groups[key] = { pos: pos, nums: [] }; order.push(key); }
      groups[key].nums.push(s.n || i + 1);
    });
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    order.forEach(function (key) {
      var g = groups[key], nums = g.nums, sx = Math.round(g.pos[0] * z + ox), sy = Math.round((g.pos[1] - 26) * z + oy);
      ctx.globalAlpha = routeA;
      if (nums.length === 1) {
        ctx.font = "bold " + Math.round(11 * dpr) + "px sans-serif";
        ctx.fillStyle = "#1a1c2c"; ctx.beginPath(); ctx.arc(sx, sy, r + 2 * dpr, 0, 7); ctx.fill();
        ctx.beginPath(); ctx.moveTo(sx - 4 * dpr, sy + r); ctx.lineTo(sx + 4 * dpr, sy + r); ctx.lineTo(sx, sy + r + 6 * dpr); ctx.fill();
        ctx.fillStyle = "#ffd866"; ctx.beginPath(); ctx.arc(sx, sy, r, 0, 7); ctx.fill();
        ctx.fillStyle = "#1a1c2c"; ctx.fillText(String(nums[0]), sx, sy + dpr);
      } else {
        /* 同一建筑多站聚合成一枚清晰胶囊徽章（如 ×7），不再叠成一串盖住周围建筑 */
        var label = "×" + nums.length, pw = Math.round(28 * dpr), ph = Math.round(18 * dpr), rad = Math.round(9 * dpr);
        var x0 = sx - pw / 2, y0 = sy - ph / 2;
        ctx.fillStyle = "#1a1c2c";
        ctx.beginPath(); ctx.roundRect ? ctx.roundRect(x0 - 2 * dpr, y0 - 2 * dpr, pw + 4 * dpr, ph + 4 * dpr, rad + 2 * dpr) : ctx.rect(x0 - 2 * dpr, y0 - 2 * dpr, pw + 4 * dpr, ph + 4 * dpr); ctx.fill();
        ctx.beginPath(); ctx.moveTo(sx - 4 * dpr, y0 + ph); ctx.lineTo(sx + 4 * dpr, y0 + ph); ctx.lineTo(sx, y0 + ph + 6 * dpr); ctx.fill();
        ctx.fillStyle = "#ffd866";
        ctx.beginPath(); ctx.roundRect ? ctx.roundRect(x0, y0, pw, ph, rad) : ctx.rect(x0, y0, pw, ph); ctx.fill();
        ctx.font = "bold " + Math.round(10.5 * dpr) + "px sans-serif";
        ctx.fillStyle = "#1a1c2c"; ctx.fillText(label, sx, sy + dpr * .5);
      }
    });
    ctx.globalAlpha = 1;
  }
  var drops = [], now = 0;
  function drawRain() {
    if (!drops.length) for (var i = 0; i < 90; i++) drops.push([Math.random(), Math.random(), .7 + Math.random() * .6]);
    ctx.fillStyle = "rgba(190,215,255,.75)";
    drops.forEach(function (d) {
      var y = ((d[1] + now * d[2] * 1.4) % 1) * ch, x = ((d[0] - now * .12 * d[2]) % 1 + 1) % 1 * cw;
      ctx.fillRect(Math.round(x), Math.round(y), Math.max(1, Math.round(dpr)), Math.round(7 * dpr));
    });
  }
  function render() {
    if (ready < 2) return;
    var z = cam.z, ox = Math.round(cw / 2 - cam.x * z), oy = Math.round(ch / 2 - cam.y * z), n = nightFixed >= 0 ? nightFixed : nightAt(clock);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = "#0d0f20"; ctx.fillRect(0, 0, cw, ch);
    ctx.setTransform(z, 0, 0, z, ox, oy);
    ctx.imageSmoothingEnabled = false;
    var c = [252 + (52 - 252) * n, 219 + (58 - 219) * n, 186 + (112 - 186) * n];
    var pad = clamp((z - zOver) / Math.max(.01, zFollow - zOver), 0, 1);      /* the strip below the map only shows once we are close in */
    if (pad > 0) { ctx.globalAlpha = pad; ctx.fillStyle = "rgb(" + Math.round(c[0]) + "," + Math.round(c[1]) + "," + Math.round(c[2]) + ")"; ctx.fillRect(0, MH, MW, PAD_B); ctx.globalAlpha = 1; }
    if (n < 1) ctx.drawImage(imgDay, 0, 0, MW, MH);
    if (n > 0) { ctx.globalAlpha = n; ctx.drawImage(imgNight, 0, 0, MW, MH); ctx.globalAlpha = 1; }
    var warm = nightFixed >= 0 ? .5 : warmAt(clock);
    if (warm > 0) { ctx.fillStyle = "rgba(255,128,48," + (.17 * warm).toFixed(3) + ")"; ctx.fillRect(0, 0, MW, MH + PAD_B); }
    if (rain) { ctx.fillStyle = "rgba(24,34,80,.25)"; ctx.fillRect(0, 0, MW, MH + PAD_B); }
    if (routeA > .01) drawRoute(n);
    if (n > .05 && player.alpha > .5) {       /* a little warm light around you after dark */
      var gr = ctx.createRadialGradient(player.x, player.y - 8, 2, player.x, player.y - 8, 40);
      gr.addColorStop(0, "rgba(255,214,130," + (.3 * n).toFixed(3) + ")"); gr.addColorStop(1, "rgba(255,214,130,0)");
      ctx.fillStyle = gr; ctx.fillRect(player.x - 42, player.y - 50, 84, 84);
    }
    actors.slice().sort(function (a, b) { return a.y - b.y; }).forEach(function (a) { drawActor(a, n); });
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    if (routeA > .01) drawPins(z, ox, oy);
    if (rain) drawRain();
    /* name tags ride along in the page, so the words stay sharp */
    actors.forEach(function (a) {
      if (!a.tag) return;
      var show = a.alpha > .6 && cam.mode === "follow" && Math.abs(cam.z - zFollow) < .3;
      a.tag.style.opacity = show ? "1" : "0";
      if (!show) return;
      var topY = a.y - (a.kid ? 19 : 23) - (a.emote ? PP.BH + 1 : 0);
      a.tag.style.transform = "translate(" + ((a.x * z + ox) / dpr).toFixed(1) + "px," + ((topY * z + oy) / dpr - 2).toFixed(1) + "px) translate(-50%,-100%)";
    });
  }

  /* ---------- the page around the stage ---------- */
  var elClock = $("px-clock"), elSky = $("px-sky"), elBanner = $("px-banner"), elCard = $("px-card"), elDialog = $("px-dialog"), elFace = $("px-face"),
      elWho = $("px-who"), elText = $("px-text"), elResult = $("px-result"), elTags = $("px-tags"), elStart = $("px-start"),
      btnPlay = $("px-play"), btnSpeed = $("px-speed"), btnAgain = $("px-again"), btnReplay = $("px-replay");
  var links = [].slice.call(doc.querySelectorAll("#px-line a")), logStops = [].slice.call(doc.querySelectorAll(".log .stop"));
  var shown = doc.createElement("span"), ghost = doc.createElement("span");
  ghost.className = "ghost"; elText.appendChild(shown); elText.appendChild(ghost);
  var cast = {};
  function actorFor(name) { if (!cast[name]) cast[name] = new Actor(D.cast[name] || { hair: "#4a3a2a", skin: "#f4c9a0", top: "#5B7DB1", pants: "#3d5a80" }, name); return cast[name]; }
  function tagFor(a, me) { if (!a.tag) { a.tag = doc.createElement("span"); a.tag.className = "px-tag" + (me ? " is-me" : ""); a.tag.textContent = a.name; a.tag.style.opacity = "0"; elTags.appendChild(a.tag); } }
  function dropTag(a) { if (a.tag) { elTags.removeChild(a.tag); a.tag = null; } }
  function face(who) {
    var f = elFace.getContext("2d");
    f.clearRect(0, 0, 16, 14);
    if (who === "cat") f.drawImage(catDay, 28, 0, 11, 11, 2, 2, 11, 11);
    else f.drawImage(who.sheet, 0, who.sheet.headTop, 16, 14, 0, 0, 16, 14);
  }
  var lastClock = "", bannerT = 0, tapped = false, curStop = -1;
  function hud() {
    var t = hhmm(clock);
    if (t !== lastClock) { lastClock = t; elClock.textContent = t; }
    var n = nightAt(clock), w = warmAt(clock);
    elSky.className = "px-sky" + (n > .6 ? " is-night" : (w > .35 || n > .15) ? " is-dusk" : "");
  }
  function banner(text) { if (!text) return; elBanner.textContent = text; elBanner.classList.add("is-on"); bannerT = 1.7; }
  function mark(i) {
    curStop = i;
    links.forEach(function (a, k) { a.classList.toggle("is-on", k === i); a.classList.toggle("is-done", k < i); });
    logStops.forEach(function (el, k) { el.classList.toggle("is-on", k === i); });
    var on = links[i];
    if (on && on.parentNode && on.parentNode.parentNode) { var bar = on.parentNode.parentNode; bar.scrollLeft = Math.max(0, on.parentNode.offsetLeft - bar.clientWidth / 2 + 30); }
  }
  function showLine(name, who, text, cls) {
    elWho.textContent = name; face(who); elDialog.className = "px-dialog" + (cls ? " " + cls : "");
    shown.textContent = ""; ghost.textContent = text; elDialog.hidden = false;
    lift = (elDialog.offsetHeight + 18) / 2;
  }
  function hideLine() { elDialog.hidden = true; lift = 0; }

  /* ---------- the play ---------- */
  function* walkLeg(pts, toMins) {
    var L = lengthOf(pts, [player.x, player.y]), spd = clamp(L / 2.4, 80, 240), dur = Math.max(.6, L / spd), c0 = clock, t = 0;
    if (toMins < c0) c0 = toMins;
    var mv = moveAlong(player, pts, spd); mv.next();
    var moving = pts.length > 0;
    while (t < dur || moving) {
      var dt = (yield) || 0; t += dt;
      if (moving) moving = !mv.next(dt).done;
      clock = c0 + (toMins - c0) * ease(clamp(t / dur, 0, 1));
    }
    clock = toMins;
  }
  function spots(n, pos, place) {
    var off = [[18, 0], [-18, 0], [32, 8], [-32, 8]], out = [];
    for (var i = 0; i < n; i++) {
      var to = [pos[0] + off[i % 4][0], pos[1] + off[i % 4][1]], side = off[i % 4][0] > 0 ? 1 : -1;
      out.push({ to: to, from: place && place.door ? [place.door[0] + side * 4, place.door[1] + 6] : [to[0] + side * 36, to[1]], face: side > 0 ? "l" : "r" });
    }
    return out;
  }
  function* comeIn(a, sp) { a.x = sp.from[0]; a.y = sp.from[1]; a.alpha = 0; yield* all([fade(a, 1, .25), moveAlong(a, [sp.to], 70)]); a.dir = sp.face; tagFor(a); }
  function* goOut(a, sp) { dropTag(a); yield* all([moveAlong(a, [sp.from], 80), fade(a, 0, .4)]); var i = actors.indexOf(a); if (i >= 0) actors.splice(i, 1); }
  function* speak(line, s) {
    var who = line.who ? actorFor(line.who) : null, here = who && npcs.indexOf(who) >= 0;
    if (!line.who && !line.me) showLine(cat.name, "cat", line.text, "");
    else if (line.me) showLine("你", player, line.text, "is-me");
    else showLine(line.who + (line.via ? " · " + line.via : ""), who, line.text, "is-npc");
    if (here) { who.emote = "chat"; player.dir = who.x > player.x ? "r" : "l"; }
    else if (line.me) { player.dir = "d"; player.emote = "chat"; }
    else if (line.via) player.emote = line.via === "电话里" ? "phone" : "chat";
    var full = line.text, n = 0, t = 0;
    tapped = false;
    while (n < full.length) { t += (yield) || 0; if (tapped) { tapped = false; break; } var k = Math.min(full.length, Math.floor(t * 28)); if (k !== n) { n = k; shown.textContent = full.slice(0, n); ghost.textContent = full.slice(n); } }
    shown.textContent = full; ghost.textContent = ""; elDialog.classList.add("is-done");
    var hold = 1.1 + full.length * .05; t = 0;
    while (t < hold) { t += (yield) || 0; if (tapped) { tapped = false; break; } }
    elDialog.classList.remove("is-done");
    if (here) who.emote = "";
    player.emote = "";
    player.dir = "d";
  }
  function* playStop(i) {
    var s = stops[i], place = T.places[s.place];
    mark(i);
    yield* walkLeg(legs[i], s.mins);
    player.dir = "d";
    if (i === 0 || stops[i - 1].place !== s.place) banner(s.place_name);
    rain = s.fx === "rain";
    var sp = spots(s.npcs.length, stopPos[i], place);
    npcs = s.npcs.map(function (name) { var a = actorFor(name); if (actors.indexOf(a) < 0) actors.push(a); return a; });
    if (npcs.length) yield* all(npcs.map(function (a, k) { return comeIn(a, sp[k]); }));
    player.emote = s.emote || "";
    yield* wait(.3);
    for (var j = 0; j < s.lines.length; j++) { if (j === 1) player.emote = ""; yield* speak(s.lines[j], s); }
    hideLine(); player.emote = ""; rain = false;
    if (npcs.length) { var gone = npcs, at = sp; npcs = []; yield* all(gone.map(function (a, k) { return goOut(a, at[k]); })); }
  }
  function* intro() {
    var home = placeOf(T.home), door = home.door || homePos;
    cam.mode = "over"; camStep(0, true);
    player.alpha = 0; cat.alpha = 0; player.x = door[0]; player.y = door[1] + 4; cat.x = door[0] - 8; cat.y = door[1] + 6; trail = [];
    clock = stops[0].mins - 30; routeT = 0; routeA = 1;
    elCard.classList.add("is-on");
    var t = 0; while (t < 1.9) { t += (yield) || 0; routeT = ease(clamp(t / 1.9, 0, 1)); }
    yield* wait(1.1);
    elCard.classList.remove("is-on");
    cam.mode = "follow";
    yield* all([fade(player, 1, .4), fade(cat, 1, .4), moveAlong(player, [homePos], 46), (function* () { var k = 0; while (k < .8) { k += (yield) || 0; routeA = 1 - clamp(k / .8, 0, 1); } routeA = 0; })()]);
    player.dir = "d"; tagFor(player, true);
  }
  function* outro() {
    var last = stops[stops.length - 1].mins, bed = Math.max(last + 40, 22 * 60 + 30), home = placeOf(T.home), door = home.door || homePos;
    mark(stops.length);
    if (legHome.length) { banner("回家"); yield* walkLeg(legHome, bed - 12); }
    dropTag(player);
    yield* all([moveAlong(player, [[door[0], door[1] + 4]], 40), fade(player, 0, .7), fade(cat, 0, .7), (function* () { var c0 = clock, k = 0; while (k < 1) { k += ((yield) || 0) / .9; clock = c0 + (bed - c0) * clamp(k, 0, 1); } })()]);
    banner("晚安");
    yield* wait(.9);
    cam.mode = "over"; routeT = 1;
    var k = 0; while (k < 1) { k += ((yield) || 0) / .8; routeA = clamp(k, 0, 1); }
    yield* wait(.9);
    elResult.hidden = false;
  }
  function* show(from) {
    if (from <= 0) yield* intro();
    for (var i = Math.max(0, from); i < stops.length; i++) yield* playStop(i);
    yield* outro();
  }

  var director = null, paused = false, speed = 1, running = false, visible = true, lastTs = 0;
  function clear() {
    npcs.concat(Object.keys(cast).map(function (k) { return cast[k]; })).forEach(function (a) { dropTag(a); var i = actors.indexOf(a); if (i >= 0) actors.splice(i, 1); a.emote = ""; });
    npcs = []; hideLine(); elResult.hidden = true; elCard.classList.remove("is-on"); elBanner.classList.remove("is-on");
    rain = false; player.emote = ""; player.moving = false; cat.moving = false; nightFixed = -1;
  }
  function start(from) {
    clear();
    if (from > 0) {
      var p = stopPos[from - 1];
      player.x = p[0]; player.y = p[1]; player.alpha = 1; player.dir = "d"; cat.x = p[0] - 10; cat.y = p[1] + 3; cat.alpha = 1; trail = [];
      clock = stops[from - 1].mins; routeA = 0; cam.mode = "follow"; camStep(0, true); tagFor(player, true);
    }
    director = show(from); director.next();
    paused = false; btnPlay.textContent = "Ⅱ";
    if (!running) { running = true; lastTs = 0; requestAnimationFrame(frame); }
  }
  function stepCat(dt) {       /* the cat trots a few steps behind and sits down when you stop */
    var last = trail[trail.length - 1];
    if (!last || Math.hypot(last[0] - player.x, last[1] - player.y) > 3) { trail.push([player.x, player.y]); if (trail.length > 40) trail.shift(); }
    var goal = trail.length > 6 ? trail[trail.length - 6] : [player.x - 11, player.y + 3];
    if (!player.moving) goal = [player.x - 12, player.y + 4];
    var dx = goal[0] - cat.x, dy = goal[1] - cat.y, dist = Math.hypot(dx, dy);
    if (dist > 1.2) {
      var s = Math.min(dist, (player.moving ? 250 : 60) * dt);
      cat.x += dx / dist * s; cat.y += dy / dist * s; cat.step += s; cat.sit = false;
      if (Math.abs(dx) > .4) cat.dir = dx > 0 ? "r" : "l";
    } else cat.sit = !player.moving;
  }
  function frame(ts) {
    if (!running) return;
    var dt = lastTs ? Math.min(.05, (ts - lastTs) / 1000) : 0; lastTs = ts;
    if (visible) {
      now += dt;
      var sdt = paused ? 0 : dt * speed;
      if (director && sdt > 0 && director.next(sdt).done) director = null;
      walkers.forEach(function (w) { w.go.next(paused ? 0 : dt); w.a.alpha += ((nightAt(clock) > .9 ? 0 : 1) - w.a.alpha) * Math.min(1, dt * 2); });
      stepCat(sdt);
      if (bannerT > 0) { bannerT -= sdt; if (bannerT <= 0) elBanner.classList.remove("is-on"); }
      camStep(dt); hud(); render();
    }
    requestAnimationFrame(frame);
  }

  /* people of the town going about their day (not part of the story: no name over their heads) */
  var LOOKS = [
    { hair: "#2f2430", skin: "#f6d2b0", top: "#e9785e", pants: "#3d5a80", style: "long" }, { hair: "#5a3825", skin: "#eec4a0", top: "#8db580", pants: "#4a4e69", style: "short" },
    { hair: "#1f1f2e", skin: "#e0a878", top: "#d9a441", pants: "#2b2d42", style: "cap", cap: "#3a86ff" }, { hair: "#c9c9d2", skin: "#f4c9a0", top: "#b07cc6", pants: "#354f52", style: "bun" },
    { hair: "#7a4a2a", skin: "#f6d2b0", top: "#4fa3b8", pants: "#5b4b8a", style: "short", glasses: true }
  ];
  function* wander(a) {
    for (;;) {
      var c = cells[Math.floor(Math.random() * cells.length)], pts = findPath(a.x, a.y, c[0] * CELL + 4, c[1] * CELL + 4);
      if (pts.length) yield* moveAlong(a, pts, 24 + Math.random() * 10);
      a.dir = "d";
      yield* wait(1.5 + Math.random() * 4);
    }
  }
  function townsfolk(n) {
    for (var i = 0; i < n && cells.length; i++) {
      var a = new Actor(LOOKS[i % LOOKS.length], ""), c = cells[Math.floor(Math.random() * cells.length)];
      a.x = c[0] * CELL + 4; a.y = c[1] * CELL + 4;
      var go = wander(a); go.next();
      walkers.push({ a: a, go: go }); actors.push(a);
    }
  }

  function still() {       /* one picture of the whole day: the town at dusk, the way you went, every stop numbered */
    resize(); cam.mode = "over"; camStep(0, true);
    var p = stopPos[stopPos.length - 1];
    player.x = p[0]; player.y = p[1]; player.alpha = 1; player.dir = "d"; cat.x = p[0] - 12; cat.y = p[1] + 4; cat.alpha = 1; cat.sit = true;
    nightFixed = .42; routeT = 1; routeA = 1; clock = stops[stops.length - 1].mins;
    render();
  }

  function pose(i, opt) {       /* one still moment: stop i as it looks once you are there (the pack's scene pictures are made with this) */
    opt = opt || {};
    clear();
    if (opt.shot) { zFollow = opt.z; zOver = Math.min(cw / MW, ch / MH, zFollow); } else { zPose = opt.z || 0; resize(); }
    var s = stops[i], p = stopPos[i], sp = spots(s.npcs.length, p, T.places[s.place]);
    player.x = p[0]; player.y = p[1]; player.alpha = 1; player.dir = "d"; player.emote = s.emote || "";
    cat.x = p[0] - (opt.shot ? 17 : 12); cat.y = p[1] + 4; cat.alpha = 1; cat.sit = true; shotDx = opt.dx || 0;
    npcs = s.npcs.map(function (name, k) { var a = actorFor(name); if (actors.indexOf(a) < 0) actors.push(a); a.x = sp[k].to[0]; a.y = sp[k].to[1]; a.alpha = 1; a.dir = sp[k].face; return a; });
    clock = s.mins; nightFixed = -1; rain = s.fx === "rain"; routeA = 0; lift = opt.shot ? -6 * zFollow / dpr : 0;
    cam.mode = opt.over ? "over" : "follow"; camStep(0, true); render();
  }
  window.PixelTown = { pose: pose, count: stops.length };

  /* a small picture above every stop of the written record: that moment (place, people, hour) drawn by the same engine */
  function shots() {
    var els = [].slice.call(doc.querySelectorAll(".log .shot")), keep = [ctx, cw, ch], seen = {}, DX = [0, 20, -20, 10, -10];
    els.forEach(function (el, i) {
      if (i >= stops.length) return;
      var k = seen[stops[i].place] = (seen[stops[i].place] || 0) + 1;      /* back at the same place: stand the camera a little to one side */
      el.classList.add("is-on");
      var w = Math.max(120, Math.round(el.clientWidth * dpr)), h = Math.round(w / 2);
      el.width = w; el.height = h; ctx = el.getContext("2d"); cw = w; ch = h;
      pose(i, { shot: true, z: Math.max(2, Math.round(w / 150)), dx: DX[(k - 1) % DX.length] });      /* about 150 map pixels across */
    });
    ctx = keep[0]; cw = keep[1]; ch = keep[2]; lift = 0; shotDx = 0; clear();
  }

  /* faces for the people listed under the stage */
  [].forEach.call(doc.querySelectorAll(".party .face[data-name]"), function (el) {
    var look = D.cast[el.getAttribute("data-name")];
    if (!look) return;
    var sheet = PP.makeSheet(look, false), c = doc.createElement("canvas");
    c.width = 16; c.height = 14; c.getContext("2d").drawImage(sheet, 0, sheet.headTop, 16, 14, 0, 0, 16, 14);
    el.textContent = ""; el.appendChild(c);
  });

  function boot() {
    stage.classList.add("is-live");
    resize(); shots(); resize();
    if (motion === "off") { stage.classList.add("is-still"); still(); return; }
    townsfolk(motion === "full" ? (cw / dpr < 560 ? 3 : 5) : 0);
    if (motion === "calm") {
      stage.classList.add("is-still"); still(); elStart.hidden = false;
      elStart.addEventListener("click", function () { elStart.hidden = true; stage.classList.remove("is-still"); start(0); });
      return;
    }
    start(0);
  }
  imgDay.onload = imgNight.onload = function () { ready++; if (ready === 2) boot(); };
  imgNight.onerror = function () { imgNight = imgDay; ready++; if (ready === 2) boot(); };
  imgDay.src = T.day; imgNight.src = T.night || T.day;

  stage.addEventListener("click", function (e) { if (e.target.closest && e.target.closest("button,a")) return; tapped = true; });
  btnPlay.addEventListener("click", function () { paused = !paused; btnPlay.textContent = paused ? "▶" : "Ⅱ"; });
  btnSpeed.addEventListener("click", function () { speed = speed === 1 ? 2 : speed === 2 ? 3 : 1; btnSpeed.textContent = speed + "×"; });
  btnAgain.addEventListener("click", function () { start(0); });
  if (btnReplay) btnReplay.addEventListener("click", function () { start(0); });
  links.forEach(function (a, i) {
    a.addEventListener("click", function (e) {
      if (motion === "off" || !stage.classList.contains("is-live")) return;
      e.preventDefault();
      if (stage.classList.contains("is-still")) { stage.classList.remove("is-still"); elStart.hidden = true; }
      start(i);
    });
  });
  window.addEventListener("resize", function () { resize(); if (stage.classList.contains("is-still")) { camStep(0, true); render(); } });
  doc.addEventListener("visibilitychange", function () { visible = !doc.hidden; lastTs = 0; });
  if (window.IntersectionObserver) new IntersectionObserver(function (es) { visible = es[0].isIntersecting && !doc.hidden; lastTs = 0; }, { threshold: .05 }).observe(stage);
})();
