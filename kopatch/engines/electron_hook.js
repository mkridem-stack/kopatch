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

  function lookup(core) {
    var v = variant(core);
    if (v != null) return v;
    if (/\d/.test(core)) {
      var nums = [];
      var key = core.replace(NUM, function (m) { nums.push(m); return "⟨" + (nums.length - 1) + "⟩"; });
      var tv = T[key];
      if (tv != null) {
        return tv.replace(/⟨(\d+)⟩/g, function (_, i) { return nums[+i] != null ? nums[+i] : ""; });
      }
      ask(key);
      return null;
    }
    ask(core);
    return null;
  }

  function tr(s) {
    if (!s || typeof s !== "string" || s.length > 2000 || OUT.has(s) || !hasLatin(s)) return null;
    var m = /^(\s*)([\s\S]*?)(\s*)$/.exec(s);
    if (!m[2]) return null;
    var r = lookup(m[2]);
    if (r == null) return null;
    var out = m[1] + r + m[3];
    OUT.add(out);
    return out;
  }
  window.__kopatchTranslate = tr;

  // ───────────── 실시간 번역 서버 ─────────────
  // 실패해도 포기하지 않고 간격을 늘려 재시도. 동시에 보내는 요청 수를 제한해 번역기 요청 제한을 피함.
  var SERVER = "http://127.0.0.1:" + PORT;
  var asked = Object.create(null);   // key → {tries, next}
  var queue = [], inflight = 0, MAXFLIGHT = 4, timer = null, missed = Object.create(null), missedN = 0;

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

  function send(key) {
    inflight++;
    fetch(SERVER + "/translate?from=auto&to=ko&text=" + encodeURIComponent(key))
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (ko) {
        if (!ko || ko === key) { retryLater(key); return; }
        asked[key].busy = false;
        asked[key].tries = 99;
        if (key.indexOf("\u27e8") >= 0) T[key] = ko; else { D[key] = ko; OUT.add(ko); }
        rescanSoon();
      })
      .catch(function () { retryLater(key); })
      .then(function () { inflight--; pump(); });
  }

  // 번역 못 한 문장을 KoPatch 에 알려 둠 → 다음 '번역 준비' 때 함께 번역
  function noteMissed(key) {
    if (missedN < 20000) { missed[key] = 1; missedN++; }
  }
  setInterval(function () {
    var keys = Object.keys(missed);
    if (!keys.length) return;
    missed = Object.create(null);
    fetch(SERVER + "/missed", { method: "POST", body: JSON.stringify(keys) }).catch(function () {});
  }, 5000);

  // 연결 확인 (KoPatch 로그에 표시됨)
  fetch(SERVER + "/hello?u=" + encodeURIComponent(location.href) + "&n=" + Object.keys(D).length)
    .catch(function () {});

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
    rescanTimer = setTimeout(function () { rescanTimer = null; if (document.documentElement) walk(document.documentElement); }, 300);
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
      '@font-face{font-family:"' + family.replace(/"/g, "") + '";src:url("' + BASE + 'ko.ttf");unicode-range:' + HANGUL + ";}\n"));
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
