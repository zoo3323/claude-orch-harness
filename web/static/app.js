/* 관제 v2. /api/state 를 한 번 읽고 /api/stream(SSE)으로 바뀐 것만 다시 그린다.
   그릴 때는 조각마다 HTML 문자열을 만들어 전과 같으면 건드리지 않는다(쉬는 동안 깜빡임 없음). */
(function () {
  "use strict";

  var WORK = ["조사", "구현", "테스트", "검증", "검토", "수용"];
  var REVIEW = ["조사", "확인", "판정"];
  /* 일 묶음 색: 상태 색(빨강, 주황, 초록, 하늘)과 겹치지 않고 어두운·밝은 바탕 모두에서 3:1 이상 */
  var HUES = ["#3b82f6", "#a855f7", "#ec4899", "#0d9488", "#6366f1", "#c026d3", "#0891b2", "#64748b"];
  var STATE_WORD = {
    running: "도는 중", starting: "시작 중", waiting: "사람 확인 기다림", done: "끝남",
    failed: "실패", stopped: "멈춤"
  };
  var ORCH_WORD = { working: "일하는 중", waiting: "기다리는 중", idle: "쉬는 중" };
  var ORDER = { waiting: 0, running: 1, starting: 2, failed: 3, done: 4, stopped: 5 };

  var $ = function (id) { return document.getElementById(id); };
  var S = null;                      // 마지막 상태
  var prev = {};                     // 조각별 마지막 HTML
  var ui = load();                   // 사용자가 고른 보기

  function load() {
    var d = { by: "server", only: "", showDone: true, showArch: false, sel: "" };
    try { var x = JSON.parse(localStorage.getItem("orch-v2") || "{}"); for (var k in x) d[k] = x[k]; } catch (e) {}
    return d;
  }
  function save() { try { localStorage.setItem("orch-v2", JSON.stringify(ui)); } catch (e) {} }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function t(ts) { var v = ts ? Date.parse(ts) : NaN; return isNaN(v) ? null : v; }
  function ago(ts) {
    var v = t(ts); if (v == null) return "";
    var s = Math.max(0, (Date.now() - v) / 1000);
    if (s < 60) return "방금";
    var m = Math.floor(s / 60); if (m < 60) return m + "분";
    var h = Math.floor(m / 60); if (h < 48) return h + "시간" + (m % 60 && h < 10 ? " " + (m % 60) + "분" : "");
    return Math.floor(h / 24) + "일";
  }
  function agoSpan(ts, suffix) {
    if (!t(ts)) return "";
    return '<span class="tick" data-ts="' + esc(ts) + '" data-sfx="' + esc(suffix || "") + '">' + esc(ago(ts) + (suffix || "")) + "</span>";
  }

  /* ------------------------------------------------------------ 자료 정리 */
  function rid(r) { return (r.meta && r.meta.id) || (r.status && r.status.id) || ""; }
  function openNeeds(r) {
    return ((r.status && r.status.needs_human) || []).filter(function (i) { return i && typeof i === "object" && !i.resolved_at; });
  }
  function isHot(r) { return r.status && (r.status.state === "waiting" || openNeeds(r).length > 0); }
  function isQuiet(r) {
    var st = r.status && r.status.state;
    return st === "stopped" || (st === "done" && (r.stage === "수용" || r.stage === "판정"));
  }

  function flatten(s) {
    var runs = [];
    (s.servers || []).forEach(function (srv) {
      (srv.runs || []).forEach(function (r) { r._srv = srv.key; runs.push(r); });
    });
    return runs;
  }

  function projectColors(s, runs) {
    var map = {}, i = 0;
    (s.projects || []).forEach(function (p) { if (!(p.name in map)) map[p.name] = HUES[i++ % HUES.length]; });
    runs.forEach(function (r) { var p = r.project || ""; if (p && !(p in map)) map[p] = HUES[i++ % HUES.length]; });
    return map;
  }
  function pc(colors, p) { return p ? (colors[p] || "#64748b") : "var(--ink-3)"; }

  function sortRuns(list) {
    var sorted = baseSort(list);
    var ids = {};
    sorted.forEach(function (r) { ids[rid(r)] = r; });
    var kids = {}, out = [];
    sorted.forEach(function (r) {
      var tg = r.meta && r.meta.review_of;
      if (tg && ids[tg] && !isHot(r)) { (kids[tg] = kids[tg] || []).push(r); r._pair = true; }
      else r._pair = false;
    });
    sorted.forEach(function (r) {
      if (r._pair) return;
      out.push(r);
      (kids[rid(r)] || []).forEach(function (k) { out.push(k); });
    });
    return out;
  }
  function baseSort(list) {
    return list.slice().sort(function (a, b) {
      var ha = isHot(a) ? 0 : 1, hb = isHot(b) ? 0 : 1;
      if (ha !== hb) return ha - hb;
      var qa = isQuiet(a) ? 1 : 0, qb = isQuiet(b) ? 1 : 0;
      if (qa !== qb) return qa - qb;
      var oa = ORDER[a.status && a.status.state], ob = ORDER[b.status && b.status.state];
      oa = oa == null ? 9 : oa; ob = ob == null ? 9 : ob;
      if (oa !== ob) return oa - ob;
      return String((a.meta && a.meta.created_at) || "").localeCompare(String((b.meta && b.meta.created_at) || ""));
    });
  }

  /* ------------------------------------------------------------ 조각: 사람 확인 */
  function renderAttn(s, runs) {
    var items = [], seen = {};
    (s.needs_human || []).forEach(function (n) {
      seen[n.server + "/" + n.run_id] = 1;
      items.push({ server: n.server, id: n.run_id, name: n.name || n.run_id, ts: n.ts, kind: n.kind, text: n.text });
    });
    runs.forEach(function (r) {
      if (r.status && r.status.state === "waiting" && !seen[r._srv + "/" + rid(r)]) {
        items.push({ server: r._srv, id: rid(r), name: (r.meta && r.meta.name) || rid(r),
          ts: r.status.last_activity_at || r.status.updated_at, kind: "", text: r.desc || "" });
      }
    });
    if (!items.length) return "";
    var KIND = { question: "질문", permission: "권한", blocked: "막힘", review: "확인" };
    return '<h2>사람이 볼 차례 <span class="n">' + items.length + "</span></h2><ul>" + items.map(function (i) {
      return '<li data-jump="' + esc(i.server + "/" + i.id) + '"><span class="who">' + esc(i.name) +
        " <em>@" + esc(i.server) + "</em></span>" +
        '<span class="ago">' + agoSpan(i.ts, "째") + "</span>" +
        '<span class="q">' + (i.kind ? "<small>" + esc(KIND[i.kind] || i.kind) + "</small>" : "") +
        esc(i.text || "세션이 멈춰 기다리고 있음") + "</span></li>";
    }).join("") + "</ul>";
  }

  /* ------------------------------------------------------------ 조각: 오케스트레이터 */
  function renderOrch(s) {
    var o = s.orchestrator || {};
    return '<span class="hub" aria-hidden="true"></span><div><div class="lbl"><b>오케스트레이터</b> · ' +
      esc(ORCH_WORD[o.state] || o.state || "모름") + (o.last_activity_at ? " · " + agoSpan(o.last_activity_at, " 전") : "") +
      '</div><div class="now">' + esc(o.current || "하는 일 없음") + "</div></div>";
  }

  /* ------------------------------------------------------------ 조각: 일 묶음 */
  function renderLegend(s, runs, colors) {
    var names = Object.keys(colors);
    var stat = {};
    names.concat([""]).forEach(function (n) { stat[n] = { live: 0, hot: 0, all: 0 }; });
    runs.forEach(function (r) {
      var p = r.project || ""; if (!stat[p]) stat[p] = { live: 0, hot: 0, all: 0 };
      stat[p].all++;
      if (isHot(r)) stat[p].hot++;
      else if (r.status && (r.status.state === "running" || r.status.state === "starting")) stat[p].live++;
    });
    var chips = names.map(function (n) { return chip(n, n, colors[n], stat[n]); });
    if (stat[""].all) chips.push(chip("", "묶음 없음", "var(--ink-3)", stat[""]));
    var seg = '<span class="seg" role="group" aria-label="묶는 기준">' +
      '<button data-by="server" aria-pressed="' + (ui.by === "server") + '">서버별</button>' +
      '<button data-by="project" aria-pressed="' + (ui.by === "project") + '">일별</button></span>';
    return '<div class="chips">' + chips.join("") + "</div>" + seg;
  }
  function chip(key, label, color, st) {
    st = st || { live: 0, hot: 0, all: 0 };
    var on = ui.only !== "" && ui.only === "p:" + key;
    var ct = (st.live ? st.live + " 도는 중" : st.all ? st.all + "개" : "없음");
    return '<button class="chip" style="--c:' + color + '" data-only="p:' + esc(key) + '" aria-pressed="' + on + '">' +
      '<span class="sw"></span><span class="nm">' + esc(label) + '</span><span class="ct">' + esc(ct) + "</span>" +
      (st.hot ? '<span class="ct hot">확인 ' + st.hot + "</span>" : "") + "</button>";
  }

  /* ------------------------------------------------------------ 조각: 세션 하나 */
  function stageTrack(r) {
    var review = r.meta && r.meta.kind === "review";
    var stages = (r.stages && r.stages.length ? r.stages : (review ? REVIEW : WORK));
    var cur = stages.indexOf(r.stage);
    var st = r.status && r.status.state;
    var kind = isHot(r) ? "k-hot" : st === "failed" ? "k-bad" : (r.verdict === "반려" ? "k-hot" :
      (r.verdict === "통과" || r.stage === "수용") ? "k-ok" : (st === "done" || st === "stopped") ? "k-done" : "");
    var out = '<ol class="track" style="--n:' + stages.length + '" aria-label="단계: ' + esc(r.stage || "모름") + '">';
    stages.forEach(function (name, i) {
      var cls = cur < 0 ? "future" : i < cur ? "past" : i === cur ? "cur " + kind + (r.stage_guessed ? " guess" : "") : "future";
      var badge = "";
      if (i === cur && r.verdict) badge = '<span class="v' + (r.verdict === "통과" ? " ok" : "") + '">' + esc(r.verdict) + "</span>";
      else if (!review && name === "검토" && r.bounces > 0 && cur !== i) badge = '<span class="v">반려 ' + r.bounces + "</span>";
      if (i === cur && r.verdict === "반려" && r.bounces > 1) badge = '<span class="v">반려 ' + r.bounces + "</span>";
      out += '<li class="' + cls + '">' + badge + '<span class="d"></span><span class="l">' + esc(name) +
        (i === cur && r.stage_guessed ? "?" : "") + "</span></li>";
    });
    return out + "</ol>";
  }

  function linkLines(r, byId) {
    var lines = [];
    var have = {};
    (r.links || []).forEach(function (l) {
      have[l.peer] = 1;
      var loop = l.kind === "review_loop";
      var closed = l.state && l.state !== "open";
      var label = loop ? "검토 왕복 " + (l.rounds || 1) + (l.max_rounds ? "/" + l.max_rounds : "") :
        "주고받음 " + (l.rounds || 1) + "회";
      var dir = l.last_dir === "out" ? "→" : "←";
      var dirWord = l.last_dir === "out" ? "보냄" : "받음";
      lines.push('<li><span class="k ' + (closed ? "closed" : loop ? "loop" : "msg") + '">' + esc(label) +
        (closed ? " · 닫힘" : "") + '</span><span class="x"><b>' + esc(l.peer_name || l.peer) + "</b>" +
        (l.peer_server && l.peer_server !== r._srv ? " @" + esc(l.peer_server) : "") +
        '<span class="dir" title="' + dirWord + '">' + dir + "</span>" +
        (l.last_text ? "<q>" + esc(l.last_text) + "</q>" : "") + "</span></li>");
    });
    var m = r.meta || {};
    if (m.review_of && !have[m.review_of]) {
      var tg = byId[m.review_of];
      lines.push('<li><span class="k rev">검토 대상</span><span class="x"><b>' + esc(tg ? (tg.meta.name || m.review_of) : m.review_of) +
        "</b>" + (tg && tg._srv !== r._srv ? " @" + esc(tg._srv) : "") + "</span></li>");
    }
    (r.reviews || []).forEach(function (id) {
      if (have[id]) return;
      var rv = byId[id];
      if (!rv) return;
      lines.push('<li><span class="k rev">검토 받는 중</span><span class="x"><b>' + esc(rv.meta.name || id) + "</b>" +
        (rv._srv !== r._srv ? " @" + esc(rv._srv) : "") + (rv.verdict ? " <q>" + esc(rv.verdict) + "</q>" : "") + "</span></li>");
    });
    return lines.length ? '<ul class="links">' + lines.join("") + "</ul>" : "";
  }

  function renderLeaf(r, colors, byId, showServer) {
    var m = r.meta || {}, st = r.status || {};
    var id = rid(r), key = r._srv + "/" + id;
    var hot = isHot(r), quiet = isQuiet(r), sel = ui.sel === key;
    var state = st.state || "unknown";
    var glyph = state + (state === "done" && (r.stage === "수용" || r.verdict === "통과") ? " ok" : "");
    var stCls = hot ? "hot" : state === "failed" ? "bad" : "";
    var tag = showServer ? '<span class="tag" style="--c:var(--ink)">@' + esc(r._srv) + "</span>" :
      (r.project ? '<span class="tag" style="--c:' + pc(colors, r.project) + '">' + esc(r.project) + "</span>" : "");
    var since = r.stage_since || st.started_at;
    var needs = openNeeds(r).map(function (n) { return '<div class="ask">' + esc(n.text || "") + "</div>"; }).join("");
    var more = "";
    var modelLabel = m.agent === "agy" ? ("agy/" + (m.model || "-")) : [m.model, m.effort].filter(Boolean).join(" ");
    if (sel) {
      more = '<div class="more">' + (st.current ? '<div class="cur">' + esc(st.current) + "</div>" : "") +
        '<div class="meta">' + esc(id) + (modelLabel ? " · " + esc(modelLabel) : "") +
        (st.started_at ? " · 시작 " + agoSpan(st.started_at, " 전") : "") +
        (st.ended_at ? " · 끝 " + agoSpan(st.ended_at, " 전") : "") + "</div></div>";
    }
    return '<li class="leaf' + (hot ? " hot" : "") + (r._pair ? " pair" : "") + (quiet && !hot ? " quiet" : "") + (sel ? " sel" : "") +
      '" id="r-' + esc(key.replace(/[^A-Za-z0-9_-]/g, "_")) + '" data-key="' + esc(key) + '" data-id="' + esc(id) + '">' +
      '<div class="card" role="button" tabindex="0" aria-expanded="' + sel + '">' +
      '<span class="g ' + glyph + '" title="' + esc(STATE_WORD[state] || state) + '"></span>' +
      '<div class="t1"><span class="nm">' + esc(m.name || id) + "</span>" +
      '<span class="st ' + stCls + '">' + esc(STATE_WORD[state] || state) + "</span>" + tag +
      (m.agent === "agy" ? '<span class="st">' + esc("agy/" + (m.model || "-")) + "</span>" : "") +
      (m.kind === "review" ? '<span class="rv">검토 세션</span>' : "") + "</div>" +
      '<span class="ago" title="이 단계에 머문 시간">' + agoSpan(since) + "</span>" +
      (r.desc ? '<div class="desc">' + esc(r.desc) + "</div>" : '<div class="desc none">설명 없음</div>') +
      needs + stageTrack(r) + linkLines(r, byId) + more + "</div></li>";
  }

  /* ------------------------------------------------------------ 조각: 묶음 */
  function groups(s, runs, colors) {
    var visible = runs.filter(function (r) {
      if (!ui.showDone && isQuiet(r) && !isHot(r)) return false;
      if (ui.only && ui.only !== "p:" + (r.project || "")) return false;
      return true;
    });
    var out = [];
    if (ui.by === "project") {
      var names = Object.keys(colors).concat([""]);
      names.forEach(function (p) {
        var list = visible.filter(function (r) { return (r.project || "") === p; });
        if (!list.length) return;
        out.push({ key: "p:" + p, title: p || "묶음 없음", color: pc(colors, p), runs: list, showServer: true });
      });
    } else {
      (s.servers || []).forEach(function (srv) {
        var list = visible.filter(function (r) { return r._srv === srv.key; });
        out.push({ key: "s:" + srv.key, title: srv.label || srv.key, srv: srv, runs: list,
          total: (srv.runs || []).length });
      });
    }
    return out;
  }

  function renderGroup(g, colors, byId) {
    var live = 0, hot = 0;
    g.runs.forEach(function (r) {
      if (isHot(r)) hot++;
      else if (r.status && (r.status.state === "running" || r.status.state === "starting")) live++;
    });
    var node = "node", warn = "";
    if (g.srv) {
      var srv = g.srv;
      if (!srv.reachable) { node += " bad"; warn = "닿지 않음" + (srv.error ? ": " + srv.error : ""); }
      else if (srv.agent === "missing") { node += " err"; warn = "orch-agent 가 없어 세션을 볼 수 없음"; }
      else if (srv.agent && srv.agent !== "ok" && srv.agent !== "unknown") { node += " err"; warn = "세션 목록을 읽지 못함" + (srv.error ? ": " + srv.error : ""); }
      if (warn.length > 140) warn = warn.slice(0, 140) + "…";
    } else {
      node += " c";
    }
    var sub = [];
    if (hot) sub.push('<b style="color:var(--hot-ink)">확인 ' + hot + "</b>");
    if (live) sub.push("<b>" + live + "</b> 도는 중");
    var rest = g.runs.length - live - hot;
    if (rest > 0) sub.push(rest + " 쉼");
    var hidden = g.srv ? (g.total || 0) - g.runs.length : 0;
    if (hidden > 0) sub.push(hidden + " 가림");
    var h = '<section class="grp" data-g="' + esc(g.key) + '"' + (g.color ? ' style="--c:' + g.color + '"' : "") + ">" +
      '<div class="gh"><span class="' + node + '"></span><h2>' + esc(g.title) + "</h2>" +
      '<span class="sub">' + (sub.join(" · ") || "") + "</span>" +
      (warn ? '<span class="warn">' + esc(warn) + "</span>" : "") +
      (!g.runs.length && !warn ? '<span class="none">' + (hidden ? "보이는 세션 없음" : "세션 없음") + "</span>" : "") + "</div>";
    if (g.runs.length) {
      h += '<ol class="leaves">' + sortRuns(g.runs).map(function (r) { return renderLeaf(r, colors, byId, g.showServer); }).join("") + "</ol>";
    }
    return h + "</section>";
  }

  /* ------------------------------------------------------------ 조각: 발 */
  function renderFoot(s, runs) {
    var arch = s.archived || [];
    var quiet = runs.filter(function (r) { return isQuiet(r) && !isHot(r); }).length;
    var h = "";
    if (quiet) h += '<button data-toggle="showDone">' + (ui.showDone ? "끝난 세션 " + quiet + "개 접기" : "끝난 세션 " + quiet + "개 펼치기") + "</button>";
    if (arch.length) h += '<button data-toggle="showArch">' + (ui.showArch ? "보관 " + arch.length + "개 접기" : "보관된 세션 " + arch.length + "개") + "</button>";
    h += '<span class="key"><span><i class="g running"></i>도는 중</span><span><i class="g waiting"></i>사람 확인</span>' +
      '<span><i class="g done ok"></i>끝남</span><span><i class="g failed"></i>실패</span>' +
      '<span><i class="w"></i>검토 왕복</span><span><i class="w msg"></i>주고받기</span><span><i class="w rev"></i>검토</span></span>';
    if (ui.showArch && arch.length) {
      h += '<ul class="arch" style="flex-basis:100%;margin:0;list-style:none;padding:0">' + arch.slice(0, 60).map(function (a) {
        return '<li><span class="nm">' + esc(a.name || a.id) + '</span><span class="stg">' + esc(a.stage || a.state || "") +
          (a.verdict ? " · " + esc(a.verdict) : "") + "</span><span>" + esc(a.desc || "") + "</span></li>";
      }).join("") + "</ul>";
    }
    return h;
  }

  /* ------------------------------------------------------------ 그리기 */
  function put(id, html) {
    if (prev[id] === html) return false;
    prev[id] = html;
    $(id).innerHTML = html;
    return true;
  }

  function render() {
    if (!S) return;
    var s = S;
    var runs = flatten(s);
    var byId = {};
    runs.forEach(function (r) { byId[rid(r)] = r; });
    var colors = projectColors(s, runs);
    if (ui.only && ui.only !== "p:" && !(ui.only.slice(2) in colors)) ui.only = "";

    var changed = false;
    var a = renderAttn(s, runs);
    $("attn").hidden = !a;
    changed = put("attn", a) || changed;
    changed = put("orch", renderOrch(s)) || changed;
    $("orch").setAttribute("data-state", (s.orchestrator || {}).state || "");
    put("legend", renderLegend(s, runs, colors));
    $("legend").classList.toggle("filtering", !!ui.only);
    var nLive = 0, nHot = 0;
    runs.forEach(function (r) {
      if (isHot(r)) nHot++;
      else if (r.status && (r.status.state === "running" || r.status.state === "starting")) nLive++;
    });
    put("sum", "서버 <b>" + (s.servers || []).length + "</b> · 도는 세션 <b>" + nLive + "</b>" +
      (nHot ? ' · 확인 <b class="hot">' + nHot + "</b>" : ""));
    $("mode").hidden = s.mode !== "fixture";
    $("mode").textContent = s.mode === "fixture" ? "픽스처" : "";

    // 묶음은 하나씩 비교한다
    var gs = groups(s, runs, colors);
    var box = $("groups");
    var keys = gs.map(function (g) { return g.key; }).join("|");
    if (prev._gkeys !== keys) {
      prev._gkeys = keys;
      box.innerHTML = gs.map(function (g) { return '<div data-slot="' + esc(g.key) + '"></div>'; }).join("");
      Object.keys(prev).forEach(function (k) { if (k.indexOf("g:") === 0) delete prev[k]; });
      changed = true;
    }
    var slots = box.children;
    gs.forEach(function (g, i) {
      var html = renderGroup(g, colors, byId);
      if (prev["g:" + g.key] !== html) {
        prev["g:" + g.key] = html;
        slots[i].outerHTML = html;
        changed = true;
      }
    });
    // 슬롯 자리표가 section 으로 바뀌었으니 :last-child 가 맞게 걸린다
    if (!gs.length && !box.querySelector(".empty-all")) box.innerHTML = '<p class="empty-all">보이는 세션이 없다</p>';
    changed = put("foot", renderFoot(s, runs)) || changed;
    if (changed) wires(runs, byId);
  }

  /* ------------------------------------------------------------ 잇는 선 */
  function wires(runs, byId) {
    var svg = $("wires"), tree = $("tree");
    var pairs = {}, list = [];
    function add(a, b, kind, label) {
      if (!a || !b || a === b) return;
      var k = [a, b].sort().join("\u0000");
      if (pairs[k]) { if (kind === "loop") { pairs[k].kind = kind; pairs[k].label = label; } return; }
      pairs[k] = { a: a, b: b, kind: kind, label: label };
      list.push(pairs[k]);
    }
    runs.forEach(function (r) {
      var me = rid(r);
      (r.links || []).forEach(function (l) {
        if (l.state && l.state !== "open") return;
        add(me, l.peer, l.kind === "review_loop" ? "loop" : "msg", l.kind === "review_loop" ? String(l.rounds || 1) : "");
      });
      if (r.meta && r.meta.review_of && byId[r.meta.review_of]) add(me, r.meta.review_of, "rev", "");
    });
    var top = tree.getBoundingClientRect().top;
    var w = svg.getBoundingClientRect().width || 40;
    var segs = [];
    list.forEach(function (p) {
      var ea = rowY(p.a), eb = rowY(p.b);
      if (ea == null || eb == null) return;
      var y1 = Math.min(ea, eb) - top, y2 = Math.max(ea, eb) - top;
      segs.push({ y1: y1, y2: y2, p: p });
    });
    segs.sort(function (x, y) { return (x.y2 - x.y1) - (y.y2 - y.y1); });
    var lanes = [];
    segs.forEach(function (sg) {
      var lane = 0;
      while ((lanes[lane] || []).some(function (o) { return !(sg.y2 < o.y1 - 6 || sg.y1 > o.y2 + 6); })) lane++;
      (lanes[lane] = lanes[lane] || []).push(sg);
      sg.lane = lane;
    });
    var out = "";
    segs.forEach(function (sg) {
      var x0 = 2, reach = Math.min(w - 8, 14 + sg.lane * 9);
      var k = sg.p.kind;
      out += '<path class="' + k + '" d="M' + x0 + "," + sg.y1 + " C" + (x0 + reach) + "," + sg.y1 + " " + (x0 + reach) + "," + sg.y1 +
        " " + (x0 + reach) + "," + (sg.y1 + Math.min(14, (sg.y2 - sg.y1) / 2)) + " L" + (x0 + reach) + "," + (sg.y2 - Math.min(14, (sg.y2 - sg.y1) / 2)) +
        " C" + (x0 + reach) + "," + sg.y2 + " " + (x0 + reach) + "," + sg.y2 + " " + x0 + "," + sg.y2 + '"/>' +
        '<circle class="' + k + '" cx="' + x0 + '" cy="' + sg.y1 + '" r="2.5"/><circle class="' + k + '" cx="' + x0 + '" cy="' + sg.y2 + '" r="2.5"/>';
    });
    svg.setAttribute("height", tree.scrollHeight);
    svg.innerHTML = out;
  }
  function rowY(id) {
    var el = document.querySelector('.leaf[data-id="' + (window.CSS && CSS.escape ? CSS.escape(id) : id) + '"] .g');
    if (!el) return null;
    var b = el.getBoundingClientRect();
    return b.top + b.height / 2;
  }

  /* ------------------------------------------------------------ 시간 글자만 고친다 */
  setInterval(function () {
    var els = document.querySelectorAll(".tick");
    for (var i = 0; i < els.length; i++) {
      var e = els[i], txt = ago(e.getAttribute("data-ts")) + (e.getAttribute("data-sfx") || "");
      if (e.textContent !== txt) e.textContent = txt;
    }
  }, 20000);

  /* ------------------------------------------------------------ 누르기 */
  document.addEventListener("click", function (ev) {
    var el = ev.target.closest("[data-by],[data-only],[data-toggle],[data-jump],.card");
    if (!el) return;
    if (el.hasAttribute("data-by")) { ui.by = el.getAttribute("data-by"); }
    else if (el.hasAttribute("data-only")) { var v = el.getAttribute("data-only"); ui.only = ui.only === v ? "" : v; }
    else if (el.hasAttribute("data-toggle")) { var k = el.getAttribute("data-toggle"); ui[k] = !ui[k]; }
    else if (el.hasAttribute("data-jump")) {
      var target = document.querySelector('.leaf[data-key="' + el.getAttribute("data-jump").replace(/"/g, "") + '"]');
      if (target) target.scrollIntoView({ block: "center" });
      return;
    } else if (el.classList.contains("card")) {
      if (window.getSelection && String(window.getSelection())) return;
      var key = el.parentNode.getAttribute("data-key");
      ui.sel = ui.sel === key ? "" : key;
    }
    save();
    render();
  });
  document.addEventListener("keydown", function (ev) {
    if ((ev.key === "Enter" || ev.key === " ") && ev.target.classList && ev.target.classList.contains("card")) {
      ev.preventDefault(); ev.target.click();
    }
  });

  var rz;
  window.addEventListener("resize", function () {
    clearTimeout(rz);
    rz = setTimeout(function () { if (S) { var runs = flatten(S), byId = {}; runs.forEach(function (r) { byId[rid(r)] = r; }); wires(runs, byId); } }, 120);
  });

  /* ------------------------------------------------------------ 테마(기본 어두운 화면, 고른 값은 localStorage) */
  var THEME_KEY = "orch-theme", root = document.documentElement;
  function applyTheme(v) {
    root.setAttribute("data-theme", v === "light" ? "light" : "dark");
    var b = $("themeBtn");
    if (b) { b.title = root.getAttribute("data-theme") === "light" ? "어두운 화면으로" : "밝은 화면으로"; b.setAttribute("aria-label", b.title); }
  }
  $("themeBtn").addEventListener("click", function () {
    var v = root.getAttribute("data-theme") === "light" ? "dark" : "light";
    try { localStorage.setItem(THEME_KEY, v); } catch (e) {}
    applyTheme(v);
  });
  window.addEventListener("storage", function (e) { if (e.key === THEME_KEY) applyTheme(e.newValue); });
  applyTheme(root.getAttribute("data-theme"));

  /* ------------------------------------------------------------ 자료 받기 */
  function live(on, word) {
    var e = $("live"); e.setAttribute("data-on", on); e.querySelector("b").textContent = word;
  }
  function accept(s) { S = s; render(); }

  fetch("/api/state", { cache: "no-store" }).then(function (r) { return r.json(); }).then(accept).catch(function () {});
  function connect() {
    if (!window.EventSource) return;
    var es = new EventSource("/api/stream");
    es.addEventListener("state", function (e) {
      live(1, "실시간");
      try { accept(JSON.parse(e.data)); } catch (x) {}
    });
    es.onopen = function () { live(1, "실시간"); };
    es.onerror = function () { live(-1, "끊김, 다시 잇는 중"); };
  }
  connect();
})();
