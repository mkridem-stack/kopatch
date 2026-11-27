"""Ren'Py (비주얼 노벨).

스팀판은 대부분 .rpa/.rpyc 로 묶여 있어 직접 읽기 어렵다. 그래서
  1) 훅 스크립트를 넣고 게임을 한 번 실행 → 엔진이 대사/선택지를 extracted.json 으로 뽑아줌
  2) 번역 → translations.json
  3) 훅이 실행 중에 문장을 바꿔치기 (say_menu_text_filter / replace_text)
폰트는 FontGroup 으로 '한글 글자만' 한글 폰트를 쓰고 나머지는 원래 폰트 유지.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from .. import textutil as tu
from ..translator import Entry
from .base import EngineHandler

HOOK_SRC = Path(__file__).with_name("renpy_hook.rpy")
HOOK_NAME = "zz_kopatch.rpy"


class NeedsGameRun(RuntimeError):
    pass


class RenPyHandler(EngineHandler):
    name = "renpy"
    label = "Ren'Py"
    patterns = tu.PATTERNS_RENPY

    def __init__(self, game_dir: Path):
        super().__init__(game_dir)
        self.gamedir = self.game_dir / "game"
        self.kp = self.gamedir / "kopatch"

    @classmethod
    def detect(cls, game_dir: Path) -> bool:
        d = Path(game_dir)
        return (d / "game").is_dir() and ((d / "renpy").is_dir() or any((d / "game").glob("*.rpa"))
                                         or any((d / "game").glob("*.rpyc")))

    def install_hook(self) -> None:
        self.backup.write_text(self.gamedir / HOOK_NAME, HOOK_SRC.read_text(encoding="utf-8"))
        self.backup.before_write(self.gamedir / (HOOK_NAME + "c"))  # 엔진이 만드는 컴파일 파일도 복구 시 삭제
        self.backup.add_dir(self.kp)
        self.kp.mkdir(parents=True, exist_ok=True)

    def find_exe(self) -> Path | None:
        if sys.platform == "win32":
            exes = [p for p in self.game_dir.glob("*.exe") if "32" not in p.stem and "UnityCrash" not in p.name]
            return exes[0] if exes else None
        sh = list(self.game_dir.glob("*.sh"))
        return sh[0] if sh else None

    def run_extraction(self, timeout: float = 180) -> None:
        """게임을 실행해 대사를 추출한다 (자동으로 꺼짐)."""
        self.install_hook()
        (self.kp / "extract.flag").write_text("1", encoding="utf-8")
        out = self.kp / "extracted.json"
        if out.exists():
            out.unlink()
        exe = self.find_exe()
        if not exe:
            raise NeedsGameRun("실행 파일을 못 찾았습니다. 게임을 직접 한 번 실행했다가 꺼주세요.")
        proc = subprocess.Popen([str(exe)], cwd=str(self.game_dir))
        t0 = time.time()
        while time.time() - t0 < timeout:
            if out.exists() and proc.poll() is not None:
                return
            if proc.poll() is not None and not out.exists():
                break
            time.sleep(1)
        if proc.poll() is None:
            proc.terminate()
        if not out.exists():
            raise NeedsGameRun("대사 추출에 실패했습니다. 게임을 직접 한 번 실행해 보세요.")

    def extract(self) -> list[Entry]:
        out = self.kp / "extracted.json"
        if not out.exists():
            raise NeedsGameRun("먼저 '대사 추출'(게임 1회 자동 실행)이 필요합니다.")
        data = json.loads(out.read_text(encoding="utf-8"))
        entries: list[Entry] = []
        for it in data.get("items", []):
            entries.append(Entry(it["t"], it["t"], it.get("k", "dialogue"), it.get("s", "")))
        pend = self.kp / "pending.json"
        if pend.exists():  # 플레이 중 발견된 UI/동적 문장
            for s in json.loads(pend.read_text(encoding="utf-8")):
                entries.append(Entry(s, s, "ui"))
        self.speakers = data.get("speakers", [])
        return entries

    def auto_glossary(self, entries: list[Entry]) -> list[Entry]:
        return [Entry(s, s, "name") for s in getattr(self, "speakers", []) if tu.has_letters(s)]

    def apply(self, translations: dict[str, str], font_path: Path | None) -> str:
        self.install_hook()
        old = {}
        tf = self.kp / "translations.json"
        if tf.exists():
            old = json.loads(tf.read_text(encoding="utf-8"))
        old.update({k: v for k, v in translations.items() if v and k != v})
        tf.write_text(json.dumps(old, ensure_ascii=False, indent=0), encoding="utf-8")
        if font_path:
            (self.kp / "ko.ttf").write_bytes(Path(font_path).read_bytes())
        return f"{len(old)}개 문장 적용 완료 (Ren'Py, 게임을 다시 실행하세요)"
