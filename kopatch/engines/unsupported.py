"""아직 지원하지 않는 엔진: 감지만 하고 이유를 안내한다."""
from __future__ import annotations

from pathlib import Path

from .base import EngineHandler


class UnrealHandler(EngineHandler):
    name = "unreal"
    label = "Unreal Engine"
    supported = False
    note = ("Unreal 게임은 .pak 안의 .locres 파일을 수정해야 하며, 암호화(AES)된 경우가 많아 "
            "다음 버전에서 지원 예정입니다.")

    @classmethod
    def detect(cls, game_dir: Path) -> bool:
        return any(Path(game_dir).glob("*/Content/Paks/*.pak")) or any(Path(game_dir).glob("*/Content/Paks/*.utoc"))


class GodotHandler(EngineHandler):
    name = "godot"
    label = "Godot"
    supported = False
    note = "Godot 게임은 다음 버전에서 지원 예정입니다."

    @classmethod
    def detect(cls, game_dir: Path) -> bool:
        return any(Path(game_dir).glob("*.pck"))


class GameMakerHandler(EngineHandler):
    name = "gamemaker"
    label = "GameMaker"
    supported = False
    note = "GameMaker(data.win) 게임은 다음 버전에서 지원 예정입니다."

    @classmethod
    def detect(cls, game_dir: Path) -> bool:
        return (Path(game_dir) / "data.win").exists()


class RPGMakerOldHandler(EngineHandler):
    name = "rpgmaker_old"
    label = "RPG Maker XP/VX/VX Ace"
    supported = False
    note = "RGSS 기반(.rgss3a) RPG Maker 는 다음 버전에서 지원 예정입니다."

    @classmethod
    def detect(cls, game_dir: Path) -> bool:
        d = Path(game_dir)
        return any(d.glob("*.rgss*a")) or any(d.glob("*.rgssad"))
