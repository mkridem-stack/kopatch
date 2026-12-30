"""HTML5 / Electron 게임 (resources/app.asar).

1) 추출: app.asar 와 resources 안의 .js/.json/.html 에서 사람이 읽는 영어 문장을 골라낸다 (게임은 건드리지 않음)
2) 적용: app.asar 를 resources/app 폴더로 풀고(원본 asar 는 이름만 바꿔 보관),
         게임 HTML 에 번역 스크립트(kopatch.js)와 번역 사전(kopatch_dict.js)을 넣는다.
3) 실행 중: 화면의 HTML 텍스트/캔버스 글자를 사전으로 교체. 사전에 없는 문장은
            KoPatch 번역 서버가 켜져 있으면 실시간 번역 (숫자가 바뀌는 문장은 틀로 번역)
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Iterator

from .. import textutil as tu
from ..translator import Entry
from . import asar as asarlib
from .base import EngineHandler

HOOK_SRC = Path(__file__).with_name("electron_hook.js")
PATTERNS_HTML5 = [
    r"⟨\d+⟩",                        # 숫자 자리 (런타임 틀)
    r"</?[a-zA-Z][^<>]*>",           # HTML 태그
    r"\{\{[^{}]*\}\}",               # {{count}}
    r"\{[A-Za-z_][\w.]*\}",          # {name}
    r"\$\{[^}]*\}",                  # ${value}
    r"%[sdif]",
    r"\\n",
]
TEXT_EXT = (".js", ".mjs", ".cjs", ".json", ".html", ".htm")
SKIP_PARTS = {"node_modules", "kopatch", ".git", "locales"}
MAX_FILE = 40 * 1024 * 1024
MAX_STRINGS = 20000
NUM = re.compile(r"\d+(?:[.,]\d+)*")

_JS_STR = re.compile(r'"((?:[^"\\\n]|\\.){2,400})"|\'((?:[^\'\\\n]|\\.){2,400})\'|`((?:[^`\\$]|\\.){2,400})`')
_CODEY = re.compile(r"=>|&&|\|\||\bfunction\b|\breturn\b|\bvar\b|\bconst\b|\blet\b|\bnew [A-Z]\w*\(|\w\(|\)\s*\{|;\s*$|^\s*[.#][\w-]+|"
                    r"\d+(?:px|em|rem|vh|vw|ms|deg)\b|rgba?\(|://|^[\w/.-]+\.(?:png|jpe?g|gif|webp|svg|json|js|css|mp3|ogg|wav|"
                    r"m4a|ttf|otf|woff2?|html?|atlas|fnt)$|\\[a-z]|^\s*$")
_ESC = re.compile(r"\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)")


def _unescape_js(s: str) -> str:
    def sub(m: re.Match) -> str:
        c = m.group(1)
        if c[0] in "ux" and len(c) > 1:
            return chr(int(c[1:], 16))
        return {"n": "\n", "t": "\t", "r": "", "0": "\0"}.get(c, c)
    return _ESC.sub(sub, s)


def looks_human(s: str) -> bool:
    """코드/식별자가 아니라 사람이 읽는 문장(또는 UI 단어)인지."""
    s = s.strip()
    if len(s) < 2 or len(s) > 400 or "\0" in s:
        return False
    if not re.search(r"[A-Za-z]{2}", s):
        return False
    core = re.sub(r"</?[a-zA-Z][^<>]*>|\{\{?[\w.]+\}\}?|\$\{[^}]*\}|%[sdif]", " ", s)
    if re.search(r"[{}\[\]=;|\\@^~<>_]", core) or _CODEY.search(core):
        return False
    letters = sum(c.isalpha() for c in core)
    if letters < len(core.replace(" ", "")) * 0.6:
        return False
    words = core.split()
    if len(words) == 1:
        # 한 단어는 'Start', 'Settings', 'Research!' 같은 대문자로 시작하는 일반 단어만
        return bool(re.fullmatch(r"[A-Z][a-z]{2,}[!?.:]?|[A-Z]{2,10}|[A-Z][a-z]+'s", words[0])) and \
            not re.search(r"[a-z][A-Z]", words[0])
    # CSS 클래스 목록 (tailwind 등): 소문자 토큰 + '-' ':' '/'
    if all(re.fullmatch(r"[a-z0-9:/.\-!]+", w) for w in words) and any(re.search(r"[-:/]", w) for w in words):
        return False
    # camelCase / snake 식별자 나열
    if sum(1 for w in words if re.search(r"[a-z][A-Z]|_|\.\w", w)) > len(words) / 3:
        return False
    return True


# 라이브러리/개발자용 문구에 자주 나오는 말 (게임 화면에는 거의 안 나옴). JS 코드에서 뽑은 문장에만 적용.
# 잘못 걸러진 게임 문장은 화면에 나올 때 실시간 번역 + missed.json 에 기록되므로 손해가 작다.
_DEV_WORDS = re.compile(
    r"%[sdifoO]|`|\b(?:props?|propTypes|component(?:s|Did\w*|Will\w*)?|hydrat\w*|fiber|react\w*|"
    r"webgl\d?|gl_\w+|shaders?|uniforms?|vertex|vertices|framebuffers?|polyfill\w*|deprecat\w*|undefined|null|"
    r"NaN|callbacks?|promises?|async|await|instanceof|typeof|prototype|constructor|arguments?|parameters?|"
    r"invalid|unsupported|not supported|is not a function|expected|must be an?|did you mean|dev ?tools|"
    r"failed to|unable to|cannot|can't find|could not|infinite loop|stack|context|provider|listeners?|"
    r"handlers?|re-?render\w*|render(?:ing|ed|er)?|mount\w*|unmount\w*|use[A-Z]\w+|hooks?|suspen\w+|"
    r"boundar\w+|refs?|DOM|nodes?|element type|attributes?|codec|mime|blob|buffers?|workers?|threads?|"
    r"decod\w+|encod\w+|json|xml|https?|urls?|uri|cors|fetch|XMLHttpRequest|localStorage|sessionStorage|"
    r"cookies?|browsers?|firefox|chrome|safari|webkit|iOS|android|pixi|phaser|howler|three\.js|babylon|"
    r"textures?|sprites? ?sheet|atlas|bitmap ?font|canvas|tween|easing|loader|cache[ds]?|scenes? manager|"
    r"devicePixelRatio|resolution|viewport|instance|object|string|number|boolean|array|function|method|"
    r"module|namespace|plugin|config|initiali[sz]\w*|deprecated|experimental|recursive|overflow|"
    r"exception|assert\w*|debug\w*|verbose|warning|throw\w*|syntax|parse\w*|serializ\w*|schema|"
    r"enum|struct|regex\w*|matrix|vector|quaternion|radians|degrees)\b",
    re.I)
# 대문자 한 단어 중 UI 로 흔한 것 (그 외 'CCW', 'RED' 같은 상수는 제외)
_CAPS_UI = {"OK", "YES", "NO", "START", "QUIT", "EXIT", "BACK", "NEXT", "SAVE", "LOAD", "PLAY", "MENU",
            "PAUSE", "RESUME", "CONTINUE", "OPTIONS", "SETTINGS", "CREDITS", "NEW", "DONE", "SKIP", "CLOSE"}


_DEV_PHRASES = re.compile(
    r"\b(?:bug|key code|already exists|not found|missing|skipp\w+|abort\w*|owner|child(?:ren)?|parent|API|"
    r"releases?|whitespace|tags?|operators?|identifier|orientation|landscape|portrait|origin|frame with|"
    r"core plugins?|mesh|blitter|composite|constraint|body part|resource|transform)\b", re.I)


def looks_dev(s: str) -> bool:
    """JS 코드 속 문자열 중 라이브러리/개발자용 문구로 보이는 것."""
    st = s.strip()
    if re.fullmatch(r"[A-Z]{2,10}", st):
        return st not in _CAPS_UI
    # 문자열 이어붙이기 파편, 코드 조각, 주석
    if re.search(r"\s\+\s|^[+).,'\"(:;]|[+(,'\":]$|\bif \(|/\*|\*/|\n\s{2,}|\n\s*\*", s):
        return True
    if s != s.strip() and s.strip()[:1].islower():
        return True   # ' already exists in Sound' 같은 앞뒤 공백 붙은 소문자 파편
    return bool(_DEV_WORDS.search(st) or _DEV_PHRASES.search(st))


_JS_TPL = re.compile(r"`((?:[^`\\]|\\.){4,400})`")


def template_key(raw: str) -> str | None:
    """`Dear ${name}, welcome` → 'Dear ⟨0⟩, welcome' (사람이 읽는 문장일 때만)."""
    if "${" not in raw:
        return None
    parts, i, n, depth, start = [], 0, 0, 0, 0
    out = []
    while i < len(raw):
        if raw.startswith("${", i) and depth == 0:
            out.append(raw[start:i])
            depth, i = 1, i + 2
            while i < len(raw) and depth:
                depth += {"{": 1, "}": -1}.get(raw[i], 0)
                i += 1
            if depth:
                return None
            out.append(f"⟨{n}⟩")
            n += 1
            start = i
            continue
        i += 1
    out.append(raw[start:])
    key = _unescape_js("".join(out))
    static = re.sub(r"⟨\d+⟩", " ", key)
    if n > 4 or len(static.split()) < 2 or not looks_human(static):
        return None
    return key


_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"(?m)^[ \t]*//.*$")


def strip_js_comments(text: str) -> str:
    """주석 제거: 주석 속 아포스트로피(it's, don't)가 따옴표로 잘못 인식되는 것을 막는다.
    (문자열 안의 '/*' 는 드물고, 줄 중간의 // 는 URL 일 수 있어 줄 맨 앞의 // 만 지운다)"""
    return _LINE_COMMENT.sub("", _BLOCK_COMMENT.sub(" ", text))


def strings_from_js(text: str) -> Iterator[str]:
    text = strip_js_comments(text)
    for m in _JS_STR.finditer(text):
        raw = m.group(1) or m.group(2) or m.group(3) or ""
        s = _unescape_js(raw)
        if looks_human(s) and not looks_dev(s):
            yield s
    for m in _JS_TPL.finditer(text):
        key = template_key(m.group(1))
        if key and not looks_dev(key):
            yield key


def strings_from_json(text: str) -> Iterator[str]:
    try:
        data = json.loads(text)
    except ValueError:
        yield from strings_from_js(text)
        return
    stack = [data]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            stack.extend(x.values())
        elif isinstance(x, list):
            stack.extend(x)
        elif isinstance(x, str) and looks_human(x):
            yield x


def strings_from_html(text: str) -> Iterator[str]:
    text = re.sub(r"<script\b.*?</script>|<style\b.*?</style>", " ", text, flags=re.S | re.I)
    for m in re.finditer(r">([^<>]{2,400})<", text):
        s = re.sub(r"\s+", " ", m.group(1)).strip()
        if looks_human(s):
            yield s
    for m in re.finditer(r'\b(?:placeholder|title|alt|aria-label)="([^"]{2,200})"', text):
        if looks_human(m.group(1)):
            yield m.group(1)
    yield from strings_from_js("\n".join(re.findall(r"<script\b[^>]*>(.*?)</script>", text, flags=re.S | re.I)))


def to_template(src: str, dst: str) -> tuple[str, str] | None:
    """'Day 5' → '5일차' 를 'Day ⟨0⟩' → '⟨0⟩일차' 틀로."""
    nums = NUM.findall(src)
    if not nums:
        return None
    out = dst
    for i, n in enumerate(nums):
        if n not in out:
            return None
        out = out.replace(n, f"\x00{i}\x00", 1)
    it = iter(range(len(nums)))
    key = NUM.sub(lambda m: f"⟨{next(it)}⟩", src)
    return key, re.sub(r"\x00(\d+)\x00", r"⟨\1⟩", out)


class ElectronHandler(EngineHandler):
    name = "electron"
    label = "HTML5/Electron"
    patterns = PATTERNS_HTML5
    live = True           # 실시간 번역 서버 사용 가능
    merge_cache = True    # 서버로 번역된 문장도 사전에 포함

    def __init__(self, game_dir: Path):
        super().__init__(game_dir)
        self.res = self.game_dir / "resources"
        self.asar = self.res / "app.asar"
        self.asar_orig = self.res / "app.asar.kopatch-orig"
        self.app_dir = self.res / "app"
        self.exe = self._find_exe()

    @classmethod
    def detect(cls, game_dir: Path) -> bool:
        r = Path(game_dir) / "resources"
        return (r / "app.asar").exists() or (r / "app.asar.kopatch-orig").exists() or \
            (r / "app" / "package.json").exists()

    def _find_exe(self) -> Path | None:
        exes = sorted(self.game_dir.glob("*.exe"), key=lambda p: p.stat().st_size, reverse=True)
        return exes[0] if exes else None

    @property
    def needs_launcher(self) -> bool:
        """게임 파일 수정이 막혀 있으면(무결성 검사) KoPatch 가 게임을 실행하며 번역을 넣는다."""
        if not hasattr(self, "_fuses"):
            self._fuses = asarlib.read_fuses(self.exe) if self.exe else {}
        return self._fuses.get("EnableEmbeddedAsarIntegrityValidation") == "1" and not self.backup.has_patch

    def describe(self) -> str:
        if self.needs_launcher:
            return ("HTML5/Electron (파일 보호됨) — 게임 파일은 그대로 두고, "
                    "KoPatch 의 [한글로 게임 실행] 으로 켜면 한국어로 표시됩니다")
        return "HTML5/Electron — 화면 텍스트를 실행 중에 바꿔치기 (번역 서버를 켜면 새 문장도 실시간 번역)"

    # ───────────────────────────── 파일 순회 ─────────────────────────────
    def _source_asar(self) -> Path | None:
        if self.asar_orig.exists():
            return self.asar_orig
        return self.asar if self.asar.exists() else None

    @staticmethod
    def _want(path: str, size: int) -> bool:
        parts = set(Path(path).parts)
        return path.lower().endswith(TEXT_EXT) and size <= MAX_FILE and not (parts & SKIP_PARTS)

    def _iter_sources(self) -> Iterator[tuple[str, bytes]]:
        src = self._source_asar()
        if src:
            yield from asarlib.read_files(src, self._want)
        elif self.app_dir.is_dir():
            yield from self._iter_dir(self.app_dir)
        # asar 밖의 게임 데이터 (예: resources/game-assets)
        for d in self.res.iterdir() if self.res.is_dir() else []:
            if d.is_dir() and d.name not in ("app", "app.asar.unpacked") and d.name not in SKIP_PARTS:
                yield from self._iter_dir(d)

    def _iter_dir(self, d: Path) -> Iterator[tuple[str, bytes]]:
        for p in d.rglob("*"):
            if p.is_file():
                rel = p.relative_to(d).as_posix()
                if self._want(rel, p.stat().st_size):
                    yield f"{d.name}/{rel}", p.read_bytes()

    # ───────────────────────────── 추출 ─────────────────────────────
    def _read_list(self, name: str) -> list[str]:
        p = self.work / name
        try:
            return [s for s in json.loads(p.read_text(encoding="utf-8")) if isinstance(s, str)] if p.exists() else []
        except ValueError:
            return []

    def extract(self) -> list[Entry]:
        # 우선순위: 0 = 게임 중 화면에 실제로 나온 문장, 1 = 게임 데이터 파일(JSON/HTML), 2 = 코드 속 문장
        seen: dict[str, int] = {}
        for s in self._read_list("seen.json") + self._read_list("missed.json"):
            seen.setdefault(s, 0)
        for path, data in self._iter_sources():
            text = data.decode("utf-8", errors="replace")
            low = path.lower()
            if low.endswith(".json"):
                it, prio = strings_from_json(text), 1
            elif low.endswith((".html", ".htm")):
                it, prio = strings_from_html(text), 1
            else:
                it, prio = strings_from_js(text), 2
            for s in it:
                s = s.strip()
                if s not in seen or seen[s] > prio:
                    seen[s] = prio
                if len(seen) >= MAX_STRINGS:
                    break
        if not seen:
            raise RuntimeError("게임 파일에서 번역할 문장을 찾지 못했습니다. "
                               "'실시간 번역 서버'를 켜고 게임을 실행하면 화면에 나오는 문장을 바로 번역합니다.")
        out = []
        for s, prio in seen.items():
            kind = "dialogue" if len(s) > 45 or re.search(r"[.!?]\s", s) else "ui"
            out.append(Entry(s, s, kind, priority=prio))
        return out

    # ───────────────────────────── 적용 ─────────────────────────────
    def _prepare(self) -> Path:
        """게임이 읽는 앱 폴더를 준비하고 그 경로를 돌려준다."""
        if self.app_dir.is_dir() and (self.asar_orig.exists() or not self.asar.exists()):
            return self.app_dir
        fuses = asarlib.read_fuses(self.exe) if self.exe else {}
        if fuses.get("EnableEmbeddedAsarIntegrityValidation") == "1":
            raise RuntimeError("이 게임은 app.asar 무결성 검사가 켜져 있어 파일을 수정할 수 없습니다. "
                               "'실시간 번역 서버' 방식도 사용할 수 없습니다.")
        if fuses.get("OnlyLoadAppFromAsar") == "1":
            work = self.work / "asar_app"
            if not work.exists():
                asarlib.extract(self.asar, work)
            self._repack = True
            return work
        self.backup.add_dir(self.app_dir)
        asarlib.extract(self.asar, self.app_dir)
        self.backup.rename(self.asar, self.asar_orig)  # Electron 은 app.asar 가 없으면 app 폴더를 읽는다
        return self.app_dir

    def _html_files(self, app: Path) -> list[Path]:
        files = []
        for base in [app] + [d for d in self.res.iterdir() if d.is_dir() and d.name not in ("app", "app.asar.unpacked")]:
            for p in base.rglob("*.htm*"):
                if p.is_file() and not (set(p.relative_to(base).parts) & SKIP_PARTS):
                    files.append(p)
        return files

    def build_dict(self, translations: dict[str, str]) -> dict:
        d, t = {}, {}
        for src, dst in translations.items():
            if not src or not dst or src == dst:
                continue
            if "⟨" in src:
                t[src] = dst
                continue
            d[src] = dst
            tpl = to_template(src, dst)
            if tpl:
                t.setdefault(tpl[0], tpl[1])
        return {"d": d, "t": t}

    def apply(self, translations: dict[str, str], font_path: Path | None, port: int = 18765) -> str:
        if self.needs_launcher:
            n = len([1 for k, v in translations.items() if v and k != v])
            return (f"{n}개 문장 번역 준비 완료.\n이 게임은 파일 수정이 막혀 있어 게임 파일은 건드리지 않았습니다.\n"
                    "[▶ 한글로 게임 실행] 버튼으로 게임을 켜면 한국어로 표시됩니다.")
        self._repack = False
        app = self._prepare()
        data = self.build_dict(translations)
        data.update(port=port, live=True, font=bool(font_path))
        dict_js = "window.__KOPATCH = " + json.dumps(data, ensure_ascii=False) + ";\n"
        hook_js = HOOK_SRC.read_text(encoding="utf-8")
        htmls = self._html_files(app)
        if not htmls:
            raise RuntimeError("게임 화면(HTML) 파일을 찾지 못했습니다. 진단 정보를 보내주세요.")
        tag = '<script charset="utf-8" src="kopatch/kopatch_dict.js"></script>' \
              '<script charset="utf-8" src="kopatch/kopatch.js"></script>'
        for html in htmls:
            kp = html.parent / "kopatch"
            for name, content in (("kopatch_dict.js", dict_js), ("kopatch.js", hook_js)):
                self.backup.write_text(kp / name, content)
            if font_path:
                self.backup.write_bytes(kp / "ko.ttf", Path(font_path).read_bytes())
            text = html.read_text(encoding="utf-8", errors="replace")
            if "kopatch/kopatch.js" not in text:
                m = re.search(r"<head\b[^>]*>", text, re.I)
                pos = m.end() if m else (re.search(r"<html\b[^>]*>", text, re.I) or re.match("", text)).end()
                text = text[:pos] + tag + text[pos:]
                self.backup.write_text(html, text)
        if self._repack:
            self.backup.before_write(self.asar)
            asarlib.pack(app, self.asar)
        return (f"사전 {len(data['d'])}문장 + 숫자 틀 {len(data['t'])}개 적용 완료 (HTML5/Electron)\n"
                "화면에서 영어로 남는 문장은 '실시간 번역 서버'를 켜고 게임을 하면 바로 번역됩니다.")


    # ───────────────────────── 실행기 방식 (파일 수정 없음) ─────────────────────────
    def launch(self, translations: dict[str, str], translate_fn, font_path: Path | None,
               log=print, missed_fn=None, stop: threading.Event | None = None,
               seen_fn=None) -> subprocess.Popen:
        """게임을 원격 디버깅 모드로 실행하고, 열리는 모든 창에 번역 스크립트를 넣는다.

        번역 요청/결과는 디버깅 통로(CDP 바인딩)로 주고받으므로 게임의 네트워크 보안 정책
        (CSP, 로컬 네트워크 접근 차단 등)의 영향을 받지 않는다.
        translate_fn(list[str]) -> list[str] : 처음 보는 문장 번역
        missed_fn(list[str])                  : 화면에 나왔던 미번역 문장 기록
        """
        import base64
        from concurrent.futures import ThreadPoolExecutor
        from .. import cdp
        if not self.exe:
            raise RuntimeError("게임 실행 파일(.exe)을 찾지 못했습니다.")
        data = self.build_dict(translations)
        data.update(live=True, font=bool(font_path))
        if font_path:
            data["fontData"] = "data:font/ttf;base64," + base64.b64encode(Path(font_path).read_bytes()).decode()
        source = ("window.__KOPATCH = " + json.dumps(data, ensure_ascii=False) + ";\n" +
                  HOOK_SRC.read_text(encoding="utf-8"))
        dbg = _free_port()
        proc = subprocess.Popen([str(self.exe), f"--remote-debugging-port={dbg}"], cwd=str(self.game_dir))
        log(f"게임 실행 (사전 {len(data['d'])}문장). 창이 뜨면 자동으로 한국어가 적용됩니다…")
        stop = stop or threading.Event()
        pool = ThreadPoolExecutor(max_workers=8)

        def on_message(conn, ctx, msg):
            kind = msg.get("t")
            if kind == "hello":
                log(f"✔ 게임 화면에 번역 스크립트 연결됨 (사전 {msg.get('n')}문장)")
            elif kind == "missed" and missed_fn:
                pool.submit(missed_fn, [k for k in msg.get("keys", []) if isinstance(k, str)])
            elif kind == "seen" and seen_fn:
                pool.submit(seen_fn, [k for k in msg.get("keys", []) if isinstance(k, str)])
            elif kind == "tr":
                keys = [k for k in msg.get("keys", []) if isinstance(k, str)]

                def work():
                    try:
                        outs = translate_fn(keys)
                    except Exception as e:  # noqa: BLE001
                        log(f"번역 실패 (잠시 후 재시도): {e}")
                        outs = keys
                    cdp.reply(conn, ctx, {k: v for k, v in zip(keys, outs)})
                pool.submit(work)

        def watch():
            done: dict[str, object] = {}   # 대상 ID → 열린 연결 (닫으면 번역 스크립트가 사라짐)
            t0, connected = time.time(), False
            while proc.poll() is None and not stop.is_set():
                try:
                    targets = cdp.list_targets(dbg)
                    connected = True
                except OSError:
                    if not connected and time.time() - t0 > 90:
                        log("✖ 게임에 연결하지 못했습니다. 게임이 이미 켜져 있었다면 완전히 끄고 다시 시도하세요. "
                            "그래도 안 되면 이 게임은 실행기 방식을 막고 있을 수 있습니다.")
                        return
                    time.sleep(1)
                    continue
                for tid in [k for k, c in done.items() if c.closed.is_set()]:
                    done.pop(tid)   # 창이 닫히거나 재생성되면 다시 연결
                for t in targets:
                    if t.get("type") in ("page", "webview") and t.get("id") not in done \
                            and t.get("webSocketDebuggerUrl") and not t.get("url", "").startswith("devtools://"):
                        try:
                            done[t["id"]] = cdp.attach_bridge(t["webSocketDebuggerUrl"], source, on_message)
                            log(f"한글 적용됨: {t.get('title') or t.get('url', '')[:60]}")
                        except (OSError, cdp.CDPError, TimeoutError) as e:
                            log(f"적용 재시도 중… ({e})")
                time.sleep(1)
            for c in done.values():
                c.close()
            pool.shutdown(wait=False)
            log("게임이 종료되었습니다.")

        threading.Thread(target=watch, daemon=True).start()
        return proc


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
