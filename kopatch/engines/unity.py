"""Unity — BepInEx + XUnity.AutoTranslator 자동 설치 + KoPatch 번역 서버 연동.

Unity 게임은 텍스트가 에셋 안에 흩어져 있어 파일 수정 방식이 위험하다.
대신 게임 실행 중 화면에 뜨는 텍스트를 '그 자리에서' 바꿔치기하는 검증된 방식(XUnity)을 쓴다.
  * 원래 텍스트 오브젝트를 그대로 쓰므로 위치/크기/연출이 유지됨 (오버레이 아님)
  * UGUI 텍스트: 윈도우의 한글 폰트로 자동 대체
  * TextMeshPro: 한글 '대체(Fallback)' 폰트만 추가 → 영문은 원래 폰트 유지
번역 결과는 BepInEx/Translation/ko 에 쌓이며, 이 폴더만 공유하면 다른 사람은 서버 없이 사용 가능.
"""
from __future__ import annotations

import io
import json
import re
import struct
import zipfile
from pathlib import Path

from ..backends.base import http_request
from ..translator import Entry
from .. import textutil as tu
from .base import EngineHandler

GH_API = "https://api.github.com/repos/{}/releases"
XUNITY_REPO = "bbepis/XUnity.AutoTranslator"
BEPINEX_REPO = "BepInEx/BepInEx"
DEFAULT_PORT = 18765
SYSTEM_KO_FONT = "Malgun Gothic"   # 윈도우 기본 한글 폰트 (맑은 고딕)


def _escape_xunity(s: str) -> str:
    return s.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("=", "\\=")


def _unescape_xunity(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            n = s[i + 1]
            out.append({"n": "\n", "r": "\r", "t": "\t"}.get(n, n))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def parse_xunity_file(text: str) -> dict[str, str]:
    res = {}
    for line in text.splitlines():
        if not line or line.startswith("//"):
            continue
        m = re.match(r"((?:[^=\\]|\\.)*)=(.*)$", line)
        if m:
            res[_unescape_xunity(m.group(1))] = _unescape_xunity(m.group(2))
    return res


def update_ini(text: str, values: dict[str, dict[str, str]]) -> str:
    """주석/순서를 보존하며 INI 값 갱신."""
    lines = text.splitlines()
    section = None
    seen: set[tuple[str, str]] = set()
    out: list[str] = []

    def flush_missing(sec):
        for k, v in values.get(sec, {}).items():
            if (sec, k) not in seen:
                out.append(f"{k}={v}")
                seen.add((sec, k))

    for line in lines:
        m = re.match(r"\s*\[(.+?)\]\s*$", line)
        if m:
            if section is not None:
                flush_missing(section)
            section = m.group(1)
            out.append(line)
            continue
        kv = re.match(r"\s*([^=;#]+?)\s*=", line)
        if section and kv and kv.group(1) in values.get(section, {}):
            k = kv.group(1)
            out.append(f"{k}={values[section][k]}")
            seen.add((section, k))
            continue
        out.append(line)
    if section is not None:
        flush_missing(section)
    for sec, kvs in values.items():
        if any((sec, k) not in seen for k in kvs):
            out.append(f"\n[{sec}]")
            flush_missing(sec)
    return "\n".join(out) + "\n"


class UnityHandler(EngineHandler):
    name = "unity"
    label = "Unity"
    mode = "runtime"
    patterns = tu.PATTERNS_UNITY

    def __init__(self, game_dir: Path):
        super().__init__(game_dir)
        self.data_dir = next((p for p in self.game_dir.glob("*_Data") if p.is_dir()), None)
        self.il2cpp = (self.game_dir / "GameAssembly.dll").exists()
        self.exe = self._find_exe()
        self.x64 = self._is_x64(self.exe) if self.exe else True
        self.unity_version = self._unity_version()
        self.label = f"Unity {self.unity_version or ''} ({'IL2CPP' if self.il2cpp else 'Mono'}, " \
                     f"{'64' if self.x64 else '32'}bit)".replace("  ", " ")
        self.bep = self.game_dir / "BepInEx"
        self.tr_dir = self.bep / "Translation" / "ko" / "Text"

    @classmethod
    def detect(cls, game_dir: Path) -> bool:
        d = Path(game_dir)
        for data in d.glob("*_Data"):
            if (data / "globalgamemanagers").exists() or (data / "data.unity3d").exists() \
                    or (data / "Managed").is_dir() or (data / "il2cpp_data").is_dir():
                return True
        return (d / "UnityPlayer.dll").exists()

    def _find_exe(self) -> Path | None:
        if self.data_dir:
            exe = self.game_dir / (self.data_dir.name[:-5] + ".exe")
            if exe.exists():
                return exe
        exes = [p for p in self.game_dir.glob("*.exe") if "UnityCrashHandler" not in p.name]
        return exes[0] if exes else None

    @staticmethod
    def _is_x64(exe: Path) -> bool:
        try:
            with exe.open("rb") as f:
                f.seek(0x3C)
                off = struct.unpack("<I", f.read(4))[0]
                f.seek(off + 4)
                return struct.unpack("<H", f.read(2))[0] == 0x8664
        except (OSError, struct.error):
            return True

    def _unity_version(self) -> str:
        if not self.data_dir:
            return ""
        pat = re.compile(rb"(?<![\d.])(?:20\d\d|6000|[45])\.\d+\.\d+[abfp]\d+")
        for name in ("globalgamemanagers", "data.unity3d", "mainData", "level0"):
            p = self.data_dir / name
            if p.exists():
                with p.open("rb") as f:
                    m = pat.search(f.read(65536))
                if m:
                    return m.group(0).decode()
        player = self.game_dir / "UnityPlayer.dll"
        if player.exists():
            try:
                with player.open("rb") as f:
                    while True:
                        chunk = f.read(8 * 1024 * 1024)
                        if not chunk:
                            break
                        m = pat.search(chunk)
                        if m:
                            return m.group(0).decode()
            except OSError:
                pass
        return ""

    @property
    def installed(self) -> bool:
        return (self.bep / "plugins" / "XUnity.AutoTranslator").is_dir() or \
            any(self.bep.glob("plugins/XUnity*")) if self.bep.exists() else False

    def describe(self) -> str:
        s = self.label
        if self.il2cpp:
            s += " — IL2CPP는 첫 실행 시 준비에 몇 분 걸릴 수 있습니다"
        return s

    # ───────────────────────────── 설치 ─────────────────────────────
    def _release_asset(self, repo: str, pattern: str, prerelease: bool = False) -> tuple[str, str]:
        releases = json.loads(http_request(GH_API.format(repo) + "?per_page=30",
                                           headers={"Accept": "application/vnd.github+json"}))
        for rel in releases:
            if rel.get("draft") or (rel.get("prerelease") and not prerelease):
                continue
            for a in rel.get("assets", []):
                if re.search(pattern, a["name"], re.I):
                    return a["name"], a["browser_download_url"]
        raise RuntimeError(f"{repo} 에서 '{pattern}' 파일을 찾지 못했습니다. 수동 설치가 필요합니다.")

    def _extract_zip(self, data: bytes) -> None:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                name = info.filename.replace("\\", "/")
                if ".." in name.split("/"):
                    continue
                dest = self.game_dir / name
                top = name.split("/")[0]
                if "/" in name and top == "BepInEx":
                    if not (self.game_dir / "BepInEx").exists():
                        self.backup.add_dir(self.game_dir / "BepInEx")
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                if not name.startswith("BepInEx/"):
                    self.backup.before_write(dest)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read(info))

    def install(self, log=print) -> None:
        arch = "x64" if self.x64 else "x86"
        if not (self.bep / "core").exists():
            if self.il2cpp:
                name, url = self._release_asset(BEPINEX_REPO, rf"BepInEx-Unity\.IL2CPP-win-{arch}-.*\.zip$",
                                                prerelease=True)
            else:
                name, url = self._release_asset(BEPINEX_REPO, rf"^BepInEx_(win_)?{arch}_5\.[\d.]+\.zip$")
            log(f"BepInEx 다운로드: {name}")
            self._extract_zip(http_request(url, timeout=300))
        # XUnity 는 매번 최신 버전으로 덮어씀 (설정/번역 파일은 유지됨).
        # TextMeshPro 한글 폰트(윈도우 폰트 이름 사용)는 5.6.2+, 오래된 TMP 는 5.6.4+ 에서 지원.
        pat = r"^XUnity\.AutoTranslator-BepInEx-IL2CPP-[\d.]+\.zip$" if self.il2cpp \
            else r"^XUnity\.AutoTranslator-BepInEx-[\d.]+\.zip$"
        name, url = self._release_asset(XUNITY_REPO, pat)
        log(f"XUnity.AutoTranslator {'업데이트' if self.installed else '다운로드'}: {name}")
        self._extract_zip(http_request(url, timeout=300))

    def configure(self, port: int = DEFAULT_PORT, src_lang: str = "en", tmp_font_bundle: Path | None = None,
                  use_server: bool = True, tmp_mode: str = "fallback", system_font: str = SYSTEM_KO_FONT) -> Path:
        """tmp_mode: TextMeshPro 글자에 한글 폰트를 넣는 방식
             fallback — 원래 폰트는 그대로, 없는 글자(한글)만 윈도우 한글 폰트로  (화면 보존, 기본)
             override — TextMeshPro 글자 폰트를 윈도우 한글 폰트로 교체          (네모(□)가 남을 때)
        """
        cfg_dir = self.bep / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg = cfg_dir / "AutoTranslatorConfig.ini"
        old = cfg.read_text(encoding="utf-8-sig") if cfg.exists() else ""
        behaviour = {
            "MaxCharactersPerTranslation": "1000",
            "EnableUIResizing": "True",          # 한글이 길어지면 글자 크기 자동 조정
            "IgnoreWhitespaceInDialogue": "False",
        }
        font_value = system_font
        if tmp_font_bundle:
            dst = self.game_dir / "BepInEx" / "kopatch_fonts" / Path(tmp_font_bundle).name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(Path(tmp_font_bundle).read_bytes())
            font_value = dst.relative_to(self.game_dir).as_posix()
        if tmp_mode == "override":
            behaviour["OverrideFontTextMeshPro"] = font_value
            behaviour["FallbackFontTextMeshPro"] = ""
        else:
            behaviour["FallbackFontTextMeshPro"] = font_value
            behaviour["OverrideFontTextMeshPro"] = ""
        values = {
            "Service": {"Endpoint": "CustomTranslate" if use_server else "", "FallbackEndpoint": ""},
            "General": {"Language": "ko", "FromLanguage": src_lang},
            "Custom": {"Url": f"http://127.0.0.1:{port}/translate"},
            "Behaviour": behaviour,
        }
        cfg.write_text(update_ini(old, values), encoding="utf-8")
        return cfg

    def font_log(self, limit: int = 40) -> str:
        """BepInEx 로그에서 폰트 관련 기록만 (게임을 한 번 실행한 뒤)."""
        logf = self.bep / "LogOutput.log"
        if not logf.exists():
            return "BepInEx 로그가 없습니다. 게임을 한 번 실행했다가 끈 뒤 다시 확인하세요."
        lines = logf.read_text(encoding="utf-8", errors="replace").splitlines()
        keys = ("font", "textmesh", "tmp_", "autotranslator] loaded", "xunity")
        hits = [l for l in lines if any(k in l.lower() for k in keys)]
        version = next((l for l in lines if "XUnity.AutoTranslator" in l and "Loading" in l), "")
        out = hits[-limit:]
        if version and version not in out:
            out.insert(0, version)
        return "\n".join(out) if out else "로그에 폰트 관련 기록이 없습니다."

    # ───────────────────────── 번역 파일 연동 ─────────────────────────
    def collected(self) -> dict[str, str]:
        """XUnity 가 저장한 번역 (게임을 플레이하며 쌓인 것)."""
        res: dict[str, str] = {}
        if self.tr_dir.exists():
            for f in sorted(self.tr_dir.glob("*.txt")):
                res.update(parse_xunity_file(f.read_text(encoding="utf-8-sig", errors="replace")))
        return res

    def extract(self) -> list[Entry]:
        """이미 수집된 원문 목록 (재번역/검수용)."""
        return [Entry(k, k, "ui" if len(k) < 40 else "dialogue") for k in self.collected()]

    def apply(self, translations: dict[str, str], font_path: Path | None = None) -> str:
        """검수/재번역한 결과를 XUnity 번역 파일로 기록 (게임 재시작 시 반영)."""
        self.tr_dir.mkdir(parents=True, exist_ok=True)
        lines = ["// KoPatch 검수 번역 (이 파일이 _AutoGeneratedTranslations.txt 보다 우선)"]
        for src, dst in sorted(translations.items()):
            if src and dst and src != dst:
                lines.append(f"{_escape_xunity(src)}={_escape_xunity(dst)}")
        (self.tr_dir / "KoPatch.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return f"{len(lines) - 1}개 문장 기록 완료 (Unity)"

    def export_patch(self, out_zip: Path) -> Path:
        """배포용 패치 zip: 번역 텍스트 + 설정만 (게임 원본 파일 없음)."""
        with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as z:
            for f in (self.bep / "Translation").rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(self.game_dir).as_posix())
            cfg = self.bep / "config" / "AutoTranslatorConfig.ini"
            if cfg.exists():
                text = update_ini(cfg.read_text(encoding="utf-8-sig"), {"Service": {"Endpoint": ""}})
                z.writestr("BepInEx/config/AutoTranslatorConfig.ini", text)
            z.writestr("한글패치_설치방법.txt",
                       "1. BepInEx 와 XUnity.AutoTranslator 를 설치합니다. (또는 KoPatch 로 자동 설치)\n"
                       "2. 이 압축 파일 내용을 게임 폴더에 덮어씁니다.\n"
                       "3. 게임을 실행합니다.\n")
        return out_zip
