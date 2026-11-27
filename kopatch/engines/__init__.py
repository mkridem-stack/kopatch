from __future__ import annotations

from pathlib import Path

from .base import EngineHandler
from .renpy import RenPyHandler
from .rpgmaker import RPGMakerHandler
from .unity import UnityHandler
from .unsupported import GameMakerHandler, GodotHandler, RPGMakerOldHandler, UnrealHandler

# 순서 중요: 더 구체적인 것부터
HANDLERS: list[type[EngineHandler]] = [
    RPGMakerHandler, RenPyHandler, UnityHandler,
    UnrealHandler, RPGMakerOldHandler, GameMakerHandler, GodotHandler,
]


def detect_engine(game_dir: Path) -> EngineHandler | None:
    game_dir = Path(game_dir)
    for cls in HANDLERS:
        try:
            if cls.detect(game_dir):
                return cls(game_dir)
        except OSError:
            continue
    return None
