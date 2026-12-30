/* KoPatch 한글패치 런타임 (HTML5 / Electron 게임용)
 * - 화면의 HTML 텍스트와 캔버스 글자를 '그 자리에서' 한국어로 교체 (오버레이 아님)
 * - 숫자가 바뀌는 문장은 틀로 번역:  "Day ⟨0⟩" → "⟨0⟩일차"
 * - 사전에 없는 문장은 KoPatch 번역 서버(켜져 있을 때)에 물어봄
 * - 게임 폰트는 그대로 두고 한글 글자만 한글 폰트로 표시
 */
(function () {
  "use strict";
  if (window.__kopatchLoaded) return;
  window.__kopatchLoaded = true;

  var DATA = window.__KOPATCH || {};
  var D = DATA.d || {};          // 정확히 일치하는 문장
  var T = DATA.t || {};          // 숫자 틀 문장
  var PORT = DATA.port || 18765;
  var LIVE = DATA.live !== false;
  var NUM = /\d+(?:[.,]\d+)*/g;
  var OUT = new Set();
  Object.keys(D).forEach(function (k) { OUT.add(D[k]); });

  var script = document.currentScript;
  var BASE = DATA.base || (script && script.src ? script.src.replace(/[^\/]*$/, "") : "kopatch/");

  // ───────────── 번역 조회 ─────────────
  function hasLatin(s) { return /[A-Za-z]{2,}/.test(s); }

  function variant(core) {
    var v = D[core];
    if (v != null) return v;
    if (core.length < 40) {
      var low = core.toLowerCase(), cap = low.charAt(0).toUpperCase() + low.slice(1);
      v = D[cap]; if (v != null) return v;
      v = D[low]; if (v != null) return v;
      if (core !== core.toUpperCase()) { v = D[core.toUpperCase()]; if (v != null) return v; }
    }
    return null;
  }

  // 틀 문장 → 정규식 ("Dear ⟨0⟩, welcome" 은 "Dear MG, welcome" 과 일치)
  var RX = null;
  function buildRx() {
    RX = [];
    Object.keys(T).forEach(function (k) {
      var parts = k.split(/\u27e8(\d+)\u27e9/);
      if (parts.length < 3) return;
      var src = "^", order = [], longest = "";
      for (var i = 0; i < parts.length; i++) {
        if (i % 2 === 0) {
          src += parts[i].replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
          if (parts[i].length > longest.length) longest = parts[i];
        } else { src += "(.+?)"; order.push(+parts[i]); }
      }
      if (longest.replace(/\s/g, "").length < 3) return;   // 고정 글자가 너무 짧으면 오매칭 위험
      RX.push({ re: new RegExp(src + "$"), order: order, key: k, hint: longest });
    });
    RX.sort(function (a, b) { return b.hint.length - a.hint.length; });
  }
  function rxLookup(core) {
    if (!RX) buildRx();
    for (var i = 0; i < RX.length; i++) {
      var r = RX[i];
      if (core.indexOf(r.hint) < 0) continue;
      var m = r.re.exec(core);
      if (!m) continue;
      var vals = [];
      for (var j = 0; j < r.order.length; j++) vals[r.order[j]] = m[j + 1];
      return T[r.key].replace(/\u27e8(\d+)\u27e9/g, function (_, n) { return vals[+n] != null ? vals[+n] : ""; });
    }
    return null;
  }
  // 사전에 없다고 확인된 문장 → 번역 요청에 쓸 key (캔버스는 매 프레임 다시 그리므로 재검색 방지)
  var MISS = new Map();

  var lastKey = null;   // 방금 번역에 쓴 사전 key (숫자 틀이면 틀 key)
  function lookup(core) {
    lastKey = core;
    var mk = MISS.get(core);
    if (mk !== undefined) { ask(mk); return null; }   // ask 는 재시도 시각 전이면 아무것도 안 함
    var v = variant(core);
    if (v != null) return v;
    var key = core, nums = [];
    if (/\d/.test(core)) {
      key = core.replace(NUM, function (m) { nums.push(m); return "\u27e8" + (nums.length - 1) + "\u27e9"; });
      var tv = T[key];
      if (tv != null) {
        lastKey = key;
        return tv.replace(/\u27e8(\d+)\u27e9/g, function (_, i) { return nums[+i] != null ? nums[+i] : ""; });
      }
    }
    var rv = rxLookup(core);
    if (rv != null) return rv;
    MISS.set(core, key);
    ask(key);
    return null;
  }

  function tr(s) {
    if (!s || typeof s !== "string" || s.length > 2000 || OUT.has(s) || !hasLatin(s)) return null;
    var m = /^(\s*)([\s\S]*?)(\s*)$/.exec(s);
    if (!m[2]) return null;
    var r = lookup(m[2]);
    if (r == null) return null;
    noteSeen(lastKey || m[2]);
    var out = m[1] + r + m[3];
    OUT.add(out);
    return out;
  }
  window.__kopatchTranslate = tr;

  // ───────────── 실시간 번역 서버 ─────────────
  // 실패해도 포기하지 않고 간격을 늘려 재시도. 동시에 보내는 요청 수를 제한해 번역기 요청 제한을 피함.
  var SERVER = "http://127.0.0.1:" + PORT;
  var asked = Object.create(null);   // key → {tries, next}
  var queue = [], inflight = 0, MAXFLIGHT = 40, timer = null, missed = Object.create(null), missedN = 0;

  function ask(key) {
    if (!LIVE) return;
    var a = asked[key];
    var now = Date.now();
    if (a && (a.busy || a.tries >= 5 || now < a.next)) return;
    if (!a) { a = asked[key] = { tries: 0, next: 0, busy: false }; noteMissed(key); }
    a.busy = true;
    queue.push(key);
    pump();
  }

  function pump() {
    while (inflight < MAXFLIGHT && queue.length) send(queue.shift());
    if (queue.length && !timer) timer = setTimeout(function () { timer = null; pump(); }, 200);
  }

  function retryLater(key) {
    var a = asked[key];
    a.busy = false;
    a.tries++;
    a.next = Date.now() + Math.min(60000, 3000 * Math.pow(2, a.tries));  // 6초, 12초, 24초 …
  }

  // 통신 방식: KoPatch 가 게임을 실행한 경우 디버깅 통로(__kopatchBridge) — 게임의 네트워크 정책과 무관.
  // 그 외(파일 패치 방식)는 로컬 번역 서버에 fetch.
  // 통로는 문서가 만들어진 뒤에 붙을 수 있으므로 매번 확인한다
  function bridge() { return typeof window.__kopatchBridge === "function" ? window.__kopatchBridge : null; }
  var waiting = Object.create(null);   // 통로로 보낸 key → 보낸 시각

  function accept(key, ko) {
    var a = asked[key];
    if (!a) return;
    if (!ko || ko === key) { retryLater(key); return; }
    a.busy = false;
    a.tries = 99;
    if (key.indexOf("\u27e8") >= 0) { T[key] = ko; RX = null; } else { D[key] = ko; OUT.add(ko); }
    MISS.clear();
    rescanSoon();
  }

  window.__kopatchReceive = function (res) {
    var keys = Object.keys(res || {});
    for (var i = 0; i < keys.length; i++) {
      if (waiting[keys[i]]) { delete waiting[keys[i]]; inflight = Math.max(0, inflight - 1); }
      accept(keys[i], res[keys[i]]);
    }
    pump();
  };

  // 통로 응답이 너무 늦으면 재시도 대상으로
  setInterval(function () {
    var now = Date.now();
    Object.keys(waiting).forEach(function (k) {
      if (now - waiting[k] > 90000) { delete waiting[k]; inflight = Math.max(0, inflight - 1); retryLater(k); }
    });
    if (bridge()) pump();
  }, 5000);

  function send(key) {
    inflight++;
    var B = bridge();
    if (B) {
      waiting[key] = Date.now();
      try { B(JSON.stringify({ t: "tr", keys: [key] })); }
      catch (e) { delete waiting[key]; inflight--; retryLater(key); }
      return;
    }
    fetch(SERVER + "/translate?from=auto&to=ko&text=" + encodeURIComponent(key))
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (ko) { accept(key, ko); })
      .catch(function () { retryLater(key); })
      .then(function () { inflight--; pump(); });
  }

  // 화면에 실제로 나온 문장 기록 → '번역 준비'/'다시 번역' 때 가장 먼저 처리 (AI 사용량 절약)
  var seenSent = new Set(), seenBuf = [];
  function noteSeen(key) {
    if (seenSent.has(key) || seenSent.size > 30000) return;
    seenSent.add(key);
    seenBuf.push(key);
  }
  setInterval(function () {
    if (!seenBuf.length) return;
    var keys = seenBuf; seenBuf = [];
    var B = bridge();
    if (B) { try { B(JSON.stringify({ t: "seen", keys: keys })); } catch (e) { /* 무시 */ } return; }
    fetch(SERVER + "/seen", { method: "POST", body: JSON.stringify(keys) }).catch(function () {});
  }, 5000);

  // 번역 못 한 문장을 KoPatch 에 알려 둠 → 다음 '번역 준비' 때 함께 번역
  function noteMissed(key) {
    if (missedN < 20000) { missed[key] = 1; missedN++; }
  }
  setInterval(function () {
    var keys = Object.keys(missed);
    if (!keys.length) return;
    missed = Object.create(null);
    var B = bridge();
    if (B) { try { B(JSON.stringify({ t: "missed", keys: keys })); } catch (e) { /* 무시 */ } return; }
    fetch(SERVER + "/missed", { method: "POST", body: JSON.stringify(keys) }).catch(function () {});
  }, 5000);

  // 연결 확인 (KoPatch 로그에 표시됨)
  // (통로가 아직 안 붙었으면 잠시 기다렸다가 인사)
  setTimeout(function () {
    var B = bridge();
    if (B) {
      try { B(JSON.stringify({ t: "hello", u: location.href, n: Object.keys(D).length })); } catch (e) { /* 무시 */ }
    } else {
      fetch(SERVER + "/hello?u=" + encodeURIComponent(location.href) + "&n=" + Object.keys(D).length)
        .catch(function () {});
    }
  }, 300);

  // ───────────── HTML 텍스트 ─────────────
  var SKIP = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEXTAREA: 1, CODE: 1, svg: 0 };
  var ATTRS = ["placeholder", "title", "aria-label", "alt"];

  function doText(n) {
    var p = n.parentNode;
    if (!p || SKIP[p.nodeName] || p.isContentEditable) return;
    var r = tr(n.data);
    if (r != null && r !== n.data) n.data = r;
  }

  function doEl(el) {
    if (!el.getAttribute) return;
    for (var i = 0; i < ATTRS.length; i++) {
      var v = el.getAttribute(ATTRS[i]);
      if (v) { var r = tr(v); if (r != null && r !== v) el.setAttribute(ATTRS[i], r); }
    }
    if (el.tagName === "INPUT" && /^(button|submit|reset)$/i.test(el.type) && el.value) {
      var rv = tr(el.value);
      if (rv != null && rv !== el.value) el.value = rv;
    }
    if (el.shadowRoot) walk(el.shadowRoot);
  }

  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) return doText(root);
    if (root.nodeType === 1) { if (SKIP[root.nodeName]) return; doEl(root); }
    var w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    var n;
    while ((n = w.nextNode())) {
      if (n.nodeType === 3) doText(n); else if (!SKIP[n.nodeName]) doEl(n);
    }
  }

  var rescanTimer = null;
  function rescanSoon() {
    if (rescanTimer) return;
    rescanTimer = setTimeout(function () { rescanTimer = null; if (document.documentElement) walk(document.documentElement); }, 50);
  }

  var obs = new MutationObserver(function (muts) {
    for (var i = 0; i < muts.length; i++) {
      var m = muts[i];
      if (m.type === "childList") {
        for (var j = 0; j < m.addedNodes.length; j++) walk(m.addedNodes[j]);
      } else if (m.type === "characterData") {
        doText(m.target);
      } else if (m.type === "attributes") {
        doEl(m.target);
      }
    }
  });

  // 페이지가 그려지는 중에도 바로 감시 (번역 전 영어가 잠깐 보이는 깜빡임 방지)
  // (문서가 막 만들어진 시점엔 <html> 이 아직 없을 수 있어 document 자체를 감시)
  obs.observe(document, {
    childList: true, subtree: true, characterData: true,
    attributes: true, attributeFilter: ATTRS.concat(["value"])
  });

  function start() {
    if (document.documentElement) walk(document.documentElement);
    addKoreanFaces();
  }

  // ───────────── 캔버스 글자 (Phaser, Pixi, 직접 그리기 등) ─────────────
  function patchCtx(proto) {
    if (!proto) return;
    ["fillText", "strokeText", "measureText"].forEach(function (fn) {
      var orig = proto[fn];
      if (!orig || orig.__kopatch) return;
      var patched = function (text) {
        if (typeof text === "string") {
          var r = tr(text);
          if (r != null) {
            var args = Array.prototype.slice.call(arguments);
            args[0] = r;
            return orig.apply(this, args);
          }
        }
        return orig.apply(this, arguments);
      };
      patched.__kopatch = true;
      proto[fn] = patched;
    });
  }
  patchCtx(window.CanvasRenderingContext2D && window.CanvasRenderingContext2D.prototype);
  patchCtx(window.OffscreenCanvasRenderingContext2D && window.OffscreenCanvasRenderingContext2D.prototype);

  // ───────────── 한글 폰트: 게임 폰트 이름에 '한글 글자만' 추가 ─────────────
  var HANGUL = "U+1100-11FF, U+3130-318F, U+A960-A97F, U+AC00-D7AF, U+D7B0-D7FF";
  var faced = Object.create(null);
  var styleEl = null;

  function addFace(family) {
    family = String(family || "").replace(/^["']|["']$/g, "").trim();
    if (!family || faced[family] || /^(serif|sans-serif|monospace|cursive|fantasy|system-ui|inherit|initial)$/i.test(family)) return;
    faced[family] = 1;
    if (!styleEl) {
      styleEl = document.createElement("style");
      styleEl.id = "kopatch-fonts";
      (document.head || document.documentElement).appendChild(styleEl);
    }
    styleEl.appendChild(document.createTextNode(
      '@font-face{font-family:"' + family.replace(/"/g, "") + '";src:url("' + (DATA.fontData || (BASE + 'ko.ttf')) + '");unicode-range:' + HANGUL + ";}\n"));
  }

  function addKoreanFaces() {
    if (!DATA.font) return;
    try {
      for (var i = 0; i < document.styleSheets.length; i++) {
        var rules;
        try { rules = document.styleSheets[i].cssRules; } catch (e) { continue; }
        for (var j = 0; rules && j < rules.length; j++) {
          if (rules[j].type === 5 && rules[j].style) addFace(rules[j].style.getPropertyValue("font-family"));
        }
      }
      if (document.fonts && document.fonts.forEach) document.fonts.forEach(function (ff) { addFace(ff.family); });
    } catch (e) { /* 무시 */ }
  }
  if (document.fonts && document.fonts.addEventListener) {
    document.fonts.addEventListener("loadingdone", addKoreanFaces);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
  window.addEventListener("load", addKoreanFaces);
})();
