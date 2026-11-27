from __future__ import annotations

from pathlib import Path

from ..backup import WORKDIR, Backup
from ..translator import Entry


class EngineHandler:
    name = "base"
    label = "알 수 없음"
    mode = "offline"      # offline: 추출→번역→적용 / runtime: 게임 실행 중 번역 (Unity)
    supported = True
    patterns: list[str] = []
    note = ""

    def __init__(self, game_dir: Path):
        self.game_dir = Path(game_dir)
        self.work = self.game_dir / WORKDIR
        self.backup = Backup(self.game_dir)

    @classmethod
    def detect(cls, game_dir: Path) -> bool:
        return False

    def describe(self) -> str:
        return self.label

    def extract(self) -> list[Entry]:
        raise NotImplementedError

    def auto_glossary(self, entries: list[Entry]) -> list[Entry]:
        """먼저 번역해서 용어집에 넣을 고유명사 항목 (캐릭터명, 지명 등)."""
        return []

    def apply(self, translations: dict[str, str], font_path: Path | None) -> str:
        raise NotImplementedError

    def restore(self) -> int:
        return self.backup.restore()
