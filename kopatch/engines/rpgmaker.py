"""RPG Maker MV / MZ (data/*.json).

화면 보존 포인트
  * 대화창 폭을 원문 줄 길이 통계로 추정해 한글을 어절 단위로 다시 줄바꿈 → 글자가 창 밖으로 안 나감
  * 4줄을 넘으면 엔진이 자동으로 다음 페이지로 넘김 (MV/MZ 기본 동작)
  * 폰트는 '교체'가 아니라 '한글만 추가' → 영문/숫자는 원래 폰트 그대로
      MV: CSS unicode-range,  MZ: fallbackFonts + 폰트 로더 플러그인
"""
from __future__ import annotations

import json
import re
import statistics
from pathlib import Path
from typing import Callable

from .. import textutil as tu
from ..translator import Entry
from .base import EngineHandler

CODE_RE = re.compile("|".join(f"(?:{p})" for p in tu.PATTERNS_RPGMAKER))
HANGUL_RANGES_CSS = "U+1100-11FF, U+3130-318F, U+A960-A97F, U+AC00-D7AF, U+D7B0-D7FF"
KO_FONT_FILE = "KoPatch-Korean.ttf"

DB_FIELDS = {
    "Actors.json": [("name", "name"), ("nickname", "name"), ("profile", "description")],
    "Classes.json": [("name", "name")],
    "Skills.json": [("name", "name"), ("description", "description"), ("message1", "system"), ("message2", "system")],
    "Items.json": [("name", "name"), ("description", "description")],
    "Weapons.json": [("name", "name"), ("description", "description")],
    "Armors.json": [("name", "name"), ("description", "description")],
    "Enemies.json": [("name", "name")],
    "States.json": [("name", "name"), ("message1", "system"), ("message2", "system"),
                    ("message3", "system"), ("message4", "system")],
}
GLOSSARY_FILES = {"Actors.json", "Classes.json", "Enemies.json"}


def _code_width(code: str) -> int:
    c = code[1:2].upper()
    if c in ("N", "P"):
        return 8   # 캐릭터 이름 (한글 4글자 가정)
    if c == "I":
        return 3   # 아이콘
    if c == "V":
        return 4   # 변수 숫자
    return 0       # 색, 대기 등은 폭 없음


class _Block:
    """대화 블록(401/405 줄들)의 자리표시자."""
    def __init__(self, orig: list):
        self.orig = orig
        self.new: list | None = None


def units(s: str) -> int:
    return tu.display_units(s, CODE_RE, _code_width)


class RPGMakerHandler(EngineHandler):
    name = "rpgmaker"
    label = "RPG Maker MV/MZ"
    patterns = tu.PATTERNS_RPGMAKER

    def __init__(self, game_dir: Path):
        super().__init__(game_dir)
        self.root = self._find_root(self.game_dir)
        self.data_dir = self.root / "data"
        self.is_mz = (self.root / "js" / "rmmz_core.js").exists()
        self.label = "RPG Maker MZ" if self.is_mz else "RPG Maker MV"
        self._cap: dict[str, int] = {}

    @staticmethod
    def _find_root(d: Path) -> Path:
        for cand in (d / "www", d):
            if (cand / "data" / "System.json").exists() and (cand / "js").is_dir():
                return cand
        return d

    @classmethod
    def detect(cls, game_dir: Path) -> bool:
        r = cls._find_root(Path(game_dir))
        js = r / "js"
        return (r / "data" / "System.json").exists() and (
            (js / "rpg_core.js").exists() or (js / "rmmz_core.js").exists())

    # ───────────────────────────── 순회 ─────────────────────────────
    def _files(self) -> list[Path]:
        names = ["System.json", "CommonEvents.json", "Troops.json"] + list(DB_FIELDS)
        files = [self.data_dir / n for n in names]
        files += sorted(self.data_dir.glob("Map[0-9][0-9][0-9].json"))
        return [f for f in files if f.exists()]

    def _walk(self, fname: str, data, visit: Callable) -> None:
        """visit(id, text, kind, speaker, setter, meta) 를 모든 번역 대상에 호출."""
        if fname == "System.json":
            self._walk_system(data, visit)
            return
        if fname in DB_FIELDS:
            for obj in data:
                if not obj:
                    continue
                for field, kind in DB_FIELDS[fname]:
                    val = obj.get(field)
                    if isinstance(val, str) and val.strip():
                        visit(f"{fname}|{obj['id']}|{field}", val, kind, "",
                              lambda v, o=obj, f=field: o.__setitem__(f, v), {"file": fname, "field": field})
            return
        if fname == "CommonEvents.json":
            for ev in data:
                if ev:
                    self._walk_list(f"{fname}|{ev['id']}", ev["list"], visit, lambda new, e=ev: e.__setitem__("list", new))
            return
        if fname == "Troops.json":
            for tr in data:
                if tr:
                    for pi, page in enumerate(tr["pages"]):
                        self._walk_list(f"{fname}|{tr['id']}|{pi}", page["list"], visit,
                                        lambda new, p=page: p.__setitem__("list", new))
            return
        if fname.startswith("Map"):
            if data.get("displayName"):
                visit(f"{fname}|displayName", data["displayName"], "name", "",
                      lambda v: data.__setitem__("displayName", v), {"file": fname, "field": "displayName"})
            for ev in data.get("events") or []:
                if not ev:
                    continue
                for pi, page in enumerate(ev["pages"]):
                    self._walk_list(f"{fname}|{ev['id']}|{pi}", page["list"], visit,
                                    lambda new, p=page: p.__setitem__("list", new))

    def _walk_system(self, s: dict, visit: Callable) -> None:
        def item(key: str, container, idx, kind="ui"):
            val = container[idx]
            if isinstance(val, str) and val.strip():
                visit(f"System.json|{key}", val, kind, "",
                      lambda v, c=container, i=idx: c.__setitem__(i, v), {"file": "System.json"})

        for k in ("gameTitle", "currencyUnit"):
            if k in s:
                item(k, s, k)
        for arr in ("elements", "skillTypes", "weaponTypes", "armorTypes", "equipTypes"):
            for i in range(len(s.get(arr) or [])):
                item(f"{arr}.{i}", s[arr], i)
        terms = s.get("terms") or {}
        for arr in ("basic", "commands", "params"):
            for i in range(len(terms.get(arr) or [])):
                if terms[arr][i]:
                    item(f"terms.{arr}.{i}", terms[arr], i)
        for k in (terms.get("messages") or {}):
            item(f"terms.messages.{k}", terms["messages"], k, "system")

    def _walk_list(self, base: str, cmds: list, visit: Callable, replace_list: Callable) -> None:
        """이벤트 명령 리스트. 대화(101+401*)는 블록 단위로 묶어서 번역, 줄 수가 바뀌면 리스트 재구성."""
        new_list: list = []
        changed = {"flag": False}
        i = 0
        while i < len(cmds):
            c = cmds[i]
            code = c.get("code")
            if code in (101, 105):
                line_code = 401 if code == 101 else 405
                new_list.append(c)
                j = i + 1
                lines = []
                while j < len(cmds) and cmds[j].get("code") == line_code:
                    lines.append(cmds[j]["parameters"][0])
                    j += 1
                if lines and any(l.strip() for l in lines):
                    speaker = ""
                    if code == 101 and len(c["parameters"]) > 4 and c["parameters"][4]:
                        speaker = c["parameters"][4]
                        visit(f"{base}|{i}|speaker", speaker, "name", "",
                              lambda v, cc=c: cc["parameters"].__setitem__(4, v), {})
                    has_face = code == 101 and bool(c["parameters"][0])
                    cat = "scroll" if code == 105 else ("face" if has_face else "plain")
                    indent = cmds[i + 1].get("indent", c.get("indent", 0))
                    placeholder = _Block(cmds[i + 1:j])
                    new_list.append(placeholder)

                    def setter(v, ph=placeholder, lc=line_code, ind=indent, cat=cat):
                        ph.new = [{"code": lc, "indent": ind, "parameters": [line]}
                                  for line in self._rewrap(v, cat)]
                        changed["flag"] = True
                    visit(f"{base}|{i}", self._join(lines), "dialogue", speaker, setter,
                          {"lines": lines, "cat": cat})
                else:
                    new_list.extend(cmds[i + 1:j])
                i = j
                continue
            if code == 102:
                for k, ch in enumerate(c["parameters"][0]):
                    if isinstance(ch, str) and ch.strip():
                        visit(f"{base}|{i}|{k}", ch, "choice", "",
                              lambda v, cc=c, kk=k: cc["parameters"][0].__setitem__(kk, v), {})
            elif code == 402 and len(c["parameters"]) > 1 and isinstance(c["parameters"][1], str):
                visit(f"{base}|{i}|when", c["parameters"][1], "choice", "",
                      lambda v, cc=c: cc["parameters"].__setitem__(1, v), {})
            elif code in (320, 324) and len(c["parameters"]) > 1:
                visit(f"{base}|{i}", c["parameters"][1], "name", "",
                      lambda v, cc=c: cc["parameters"].__setitem__(1, v), {})
            elif code == 325 and len(c["parameters"]) > 1:
                visit(f"{base}|{i}", c["parameters"][1], "description", "",
                      lambda v, cc=c: cc["parameters"].__setitem__(1, v), {})
            new_list.append(c)
            i += 1
        self._finalizers.append((new_list, replace_list, changed))

    @staticmethod
    def _join(lines: list[str]) -> str:
        """대화창의 강제 줄바꿈을 한 문단으로. 빈 줄은 문단 구분으로 유지."""
        out, cur = [], []
        for l in lines:
            if l.strip():
                cur.append(l.strip())
            else:
                if cur:
                    out.append(" ".join(cur))
                cur = []
                out.append("")
        if cur:
            out.append(" ".join(cur))
        return "\n".join(out).strip("\n")

    def _rewrap(self, text: str, cat: str) -> list[str]:
        cap = self._cap.get(cat) or self._cap.get("plain") or 54
        return tu.wrap(text, cap, CODE_RE, _code_width)

    # ───────────────────────────── 공개 API ─────────────────────────────
    def _load(self, f: Path):
        return json.loads(f.read_text(encoding="utf-8-sig"))

    def _measure(self, files_data: list[tuple[str, object]]) -> None:
        """원문 대화 줄 폭 통계로 대화창 한 줄 용량 추정."""
        widths: dict[str, list[int]] = {"plain": [], "face": [], "scroll": []}

        def visit(_id, text, kind, _sp, _set, meta):
            if kind == "dialogue" and meta.get("cat"):
                widths[meta["cat"]].extend(units(l) for l in meta["lines"] if l.strip())
        for fname, data in files_data:
            self._finalizers = []
            self._walk(fname, data, visit)
        for cat, ws in widths.items():
            if len(ws) >= 5:
                ws.sort()
                p = ws[min(len(ws) - 1, int(len(ws) * 0.95))]
                self._cap[cat] = max(20, int(p * 0.97))
        if "face" not in self._cap and "plain" in self._cap:
            self._cap["face"] = int(self._cap["plain"] * 0.78)

    def extract(self) -> list[Entry]:
        entries: list[Entry] = []
        loaded = [(f.name, self._load(f)) for f in self._files()]
        self._measure(loaded)
        for fname, data in loaded:
            self._finalizers = []

            def visit(id_, text, kind, speaker, _setter, meta):
                max_u = self._cap.get("plain", 0) if kind == "choice" else 0
                if kind in ("name", "ui"):
                    max_u = max(units(text) + 6, 12)
                entries.append(Entry(id_, text, kind, speaker, max_u))
            self._walk(fname, data, visit)
        if not entries:
            raise RuntimeError("번역할 텍스트를 찾지 못했습니다. 데이터가 암호화/패킹된 게임일 수 있습니다.")
        return entries

    def auto_glossary(self, entries: list[Entry]) -> list[Entry]:
        out = []
        for e in entries:
            f = e.id.split("|", 1)[0]
            if e.kind == "name" and (f in GLOSSARY_FILES or e.id.endswith("displayName")):
                out.append(e)
            elif e.kind == "name" and f in ("Items.json", "Skills.json", "Weapons.json", "Armors.json") \
                    and len(e.text.split()) >= 2:
                out.append(e)
        return out

    def apply(self, translations: dict[str, str], font_path: Path | None) -> str:
        loaded = [(f, self._load(f)) for f in self._files()]
        self._measure([(f.name, d) for f, d in loaded])
        # \N[n] 조사 교정용 배우 이름
        actor_names: dict[str, str] = {}
        for f, d in loaded:
            if f.name == "Actors.json":
                for a in d:
                    if a:
                        actor_names[str(a["id"])] = translations.get(f"Actors.json|{a['id']}|name", a["name"])

        def resolve(code: str) -> str | None:
            m = re.match(r"\\[Nn]\[(\d+)\]", code)
            return actor_names.get(m.group(1)) if m else None

        count = 0
        for f, data in loaded:
            self._finalizers = []
            touched = {"n": 0}

            def visit(id_, _text, _kind, _sp, setter, _meta):
                ko = translations.get(id_)
                if ko:
                    ko = tu.fix_josa_after_codes(ko, r"\\[Nn]\[\d+\]", resolve)
                    setter(ko)
                    touched["n"] += 1
            self._walk(f.name, data, visit)
            for new_list, replace_list, changed in self._finalizers:
                if changed["flag"]:
                    out = []
                    for x in new_list:
                        if isinstance(x, _Block):
                            out.extend(x.orig if x.new is None else x.new)  # 번역 안 된 블록은 원문 유지
                        else:
                            out.append(x)
                    replace_list(out)
            if touched["n"]:
                count += touched["n"]
                self.backup.write_text(f, json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        if font_path:
            self._install_font(Path(font_path))
        return f"{count}개 문장 적용 완료 ({self.label})"

    # ───────────────────────────── 폰트 ─────────────────────────────
    def _install_font(self, font: Path) -> None:
        fonts_dir = self.root / "fonts"
        self.backup.copy_file(font, fonts_dir / KO_FONT_FILE)
        if self.is_mz:
            self._font_mz()
        else:
            self._font_mv(fonts_dir)

    def _font_mv(self, fonts_dir: Path) -> None:
        css = fonts_dir / "gamefont.css"
        orig = css.read_text(encoding="utf-8") if css.exists() else \
            '@font-face {\n    font-family: GameFont;\n    src: url("mplus-1m-regular.ttf");\n}\n'
        marker = "/* KoPatch */"
        if marker in orig:
            return
        add = (f'\n{marker}\n@font-face {{\n    font-family: GameFont;\n    src: url("{KO_FONT_FILE}");\n'
               f"    unicode-range: {HANGUL_RANGES_CSS};\n}}\n")
        self.backup.write_text(css, orig + add)

    def _font_mz(self) -> None:
        sysf = self.data_dir / "System.json"
        s = self._load(sysf)
        adv = s.setdefault("advanced", {})
        fb = adv.get("fallbackFonts", "Verdana, sans-serif")
        if "kopatch-ko" not in fb:
            adv["fallbackFonts"] = "kopatch-ko, " + fb
            self.backup.write_text(sysf, json.dumps(s, ensure_ascii=False, separators=(",", ":")))
        plugin = self.root / "js" / "plugins" / "KoPatchFont.js"
        self.backup.write_text(plugin, (
            "//=============================================================================\n"
            "// KoPatchFont.js - 한글 글리프만 추가 폰트로 표시 (원본 폰트 유지)\n"
            "//=============================================================================\n"
            "/*:\n * @target MZ\n * @plugindesc KoPatch Korean fallback font\n */\n"
            "(() => {\n"
            "  const _load = Scene_Boot.prototype.loadGameFonts;\n"
            "  Scene_Boot.prototype.loadGameFonts = function() {\n"
            "    _load.call(this);\n"
            f"    FontManager.load(\"kopatch-ko\", \"{KO_FONT_FILE}\");\n"
            "  };\n"
            "})();\n"))
        pjs = self.root / "js" / "plugins.js"
        text = pjs.read_text(encoding="utf-8")
        if "KoPatchFont" not in text:
            entry = '{"name":"KoPatchFont","status":true,"description":"KoPatch Korean font","parameters":{}}'
            idx = text.rfind("]")
            body = text[:idx].rstrip()
            sep = "" if body.endswith("[") else ","
            self.backup.write_text(pjs, body + sep + "\n" + entry + "\n" + text[idx:])
