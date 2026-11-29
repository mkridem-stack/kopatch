from __future__ import annotations

import os
from pathlib import Path

from .base import EngineHandler
from .renpy import RenPyHandler
from .rpgmaker import RPGMakerHandler
from .electron import ElectronHandler
from .unity import UnityHandler
from .unsupported import (GameMakerHandler, GodotHandler, KirikiriHandler, NWJSHandler,
                          RPGMakerOldHandler, UnrealHandler, WolfRPGHandler)

# 순서 중요: 더 구체적인 것부터
HANDLERS: list[type[EngineHandler]] = [
    RPGMakerHandler, RenPyHandler, UnityHandler, ElectronHandler,
    UnrealHandler, RPGMakerOldHandler, WolfRPGHandler, KirikiriHandler,
    GameMakerHandler, GodotHandler, NWJSHandler,
]

# 하위 폴더 탐색 시 들어가지 않을 폴더 (게임 내부 데이터 폴더라 시간만 오래 걸림)
_SKIP_DIRS = {"_kopatch", "bepinex", "mono", "monobleedingedge", "managed", "plugins", "streamingassets",
              "resources", "data", "www", "img", "audio", "movies", "fonts", "js", "locales", "swiftshader",
              "__pycache__", ".git", "redist", "_commonredist", "directx", "vcredist"}


def _detect_here(game_dir: Path) -> EngineHandler | None:
    for cls in HANDLERS:
        try:
            if cls.detect(game_dir):
                return cls(game_dir)
        except OSError:
            continue
    return None


def detect_engine(game_dir: Path, max_depth: int = 3) -> EngineHandler | None:
    """폴더와 그 하위 폴더(압축을 풀면 한 단계 더 들어가 있는 경우가 많음)에서 게임 엔진을 찾는다."""
    game_dir = Path(game_dir)
    level = [game_dir]
    for depth in range(max_depth + 1):
        found: list[EngineHandler] = []
        for d in level:
            h = _detect_here(d)
            if h:
                found.append(h)
        supported = [h for h in found if h.supported]
        if supported or found:
            return (supported or found)[0]
        if depth == max_depth:
            break
        nxt = []
        for d in level:
            try:
                subs = sorted(p for p in d.iterdir() if p.is_dir() and p.name.lower() not in _SKIP_DIRS
                              and not p.name.endswith("_Data"))
            except OSError:
                continue
            nxt.extend(subs[:50])
        level = nxt[:300]
        if not level:
            break
    return None


def find_games(root: Path, max_depth: int = 2) -> list[EngineHandler]:
    """게임 모음 폴더(예: D:\\Games) 안의 게임들을 모두 찾는다."""
    root = Path(root)
    found: list[EngineHandler] = []
    seen: set[Path] = set()
    try:
        children = sorted(p for p in root.iterdir() if p.is_dir() and p.name.lower() not in _SKIP_DIRS)
    except OSError:
        return []
    for child in children[:500]:
        h = detect_engine(child, max_depth=max_depth)
        if h and h.game_dir not in seen:
            seen.add(h.game_dir)
            found.append(h)
    return found


def diagnose(game_dir: Path, limit: int = 40) -> str:
    """엔진을 못 찾았을 때 폴더 구성을 보여주는 진단 정보 (사용자가 개발자에게 전달용)."""
    game_dir = Path(game_dir)
    lines = [f"폴더: {game_dir}"]

    def listing(d: Path, indent: str):
        try:
            items = sorted(d.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError as e:
            lines.append(f"{indent}(읽기 실패: {e})")
            return []
        dirs = []
        for p in items[:limit]:
            if p.is_dir():
                lines.append(f"{indent}[{p.name}]")
                dirs.append(p)
            else:
                try:
                    size = p.stat().st_size
                except OSError:
                    size = 0
                lines.append(f"{indent}{p.name}  ({size // 1024:,} KB)")
        if len(items) > limit:
            lines.append(f"{indent}... 외 {len(items) - limit}개")
        return dirs

    for sub in listing(game_dir, "  ")[:8]:
        listing(sub, "      ")
    lines.append(f"OS: {os.name}")
    return "\n".join(lines)
