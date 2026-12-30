"""게임 하나에 대한 한글패치 작업 전체 흐름."""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .backends import make_backend
from .cache import TranslationCache
from .engines import detect_engine
from .engines.base import EngineHandler
from .fonts import get_font
from .glossary import Glossary
from .translator import Translator

log = logging.getLogger("kopatch")
SETTINGS_PATH = Path.home() / ".kopatch" / "settings.json"


@dataclass
class Settings:
    backend: str = "google"
    api_key: str = ""
    model: str = ""
    base_url: str = ""
    src_lang: str = "en"
    font: str = "nanumgothic"
    port: int = 18765
    unity_tmp_mode: str = "fallback"   # Unity TextMeshPro 한글 폰트: fallback(원래 폰트 유지) / override(교체)
    live_fast: bool = True   # 게임 중 실시간 번역은 빠른 Google 로 (AI 엔진은 느리고 분당 요청 제한이 있음)
    games: list = field(default_factory=list)   # 직접 추가한 게임 폴더 (스팀 외)

    @classmethod
    def load(cls) -> "Settings":
        if SETTINGS_PATH.exists():
            try:
                data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
                return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
            except (ValueError, TypeError):
                pass
        return cls()

    def save(self) -> None:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_PATH.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8")


class Project:
    def __init__(self, game_dir: Path, settings: Settings):
        self.game_dir = Path(game_dir)
        self.settings = settings
        handler = detect_engine(self.game_dir)
        if handler is None:
            raise RuntimeError("게임 엔진을 판별하지 못했습니다. 게임 설치 폴더가 맞는지 확인하세요.")
        self.handler: EngineHandler = handler
        self.work = handler.work
        self.glossary_path = self.work / "glossary.txt"
        self.translator: Translator | None = None
        self._cache: TranslationCache | None = None
        if handler.supported:  # 지원하지 않는 엔진이면 게임 폴더에 아무것도 만들지 않음
            self.work.mkdir(parents=True, exist_ok=True)
            Glossary.ensure_template(self.glossary_path)

    @property
    def cache(self) -> TranslationCache:
        if self._cache is None:
            self.work.mkdir(parents=True, exist_ok=True)
            self._cache = TranslationCache(self.work / "cache.sqlite")
        return self._cache

    def make_translator(self, live: bool = False, upgrade: bool = False, assign: bool = True) -> Translator:
        """live=True: 게임 중 실시간 번역용 (설정에 따라 빠른 Google 사용)."""
        s = self.settings
        name = s.backend
        if live and s.live_fast and name not in ("google", "deepl"):
            name = "google"
        backend = make_backend(name, s.api_key, s.model, s.base_url)
        glossary = Glossary.load(self.glossary_path)
        fallback = None
        if backend.is_llm and name != "google":
            from .backends import GoogleBackend
            fallback = GoogleBackend()   # AI 무료 사용량이 바닥나면 나머지는 Google 로 (나중에 '다시 번역')
        tr = Translator(backend, self.cache, glossary, s.src_lang, self.handler.patterns,
                        upgrade=upgrade, fallback=fallback)
        if assign:   # 실시간 번역기는 assign=False: 진행 중인 '번역 준비'의 중지 버튼 대상이 바뀌지 않도록
            self.translator = tr
        return tr

    def translate_all(self, progress: Callable[[str, int, int], None] | None = None,
                      upgrade: bool = False) -> dict[str, str]:
        """upgrade=True: 다른 엔진으로 번역된 문장까지 지금 엔진으로 다시 번역."""
        tr = self.make_translator(upgrade=upgrade)
        entries = self.handler.extract()
        # 1단계: 고유명사 먼저 → 자동 용어집 (대사 속 이름 번역 일관성)
        names = self.handler.auto_glossary(entries)
        if names:
            res = tr.translate(names, lambda d, t: progress and progress("이름/고유명사", d, t))
            for e in names:
                ko = res.get(e.id)
                if ko and ko != e.text:
                    tr.glossary.auto_terms[e.text] = ko
        # 2단계: 전체
        return tr.translate(entries, lambda d, t: progress and progress("전체 문장", d, t))

    def apply(self, translations: dict[str, str]) -> str:
        font = get_font(self.settings.font) if self.settings.font else None
        if getattr(self.handler, "merge_cache", False):
            # 실시간 번역 서버로 번역된 문장도 사전에 포함 (사람이 고친 번역 우선)
            translations = {**self.cache.all(), **translations}
            return self.handler.apply(translations, font, port=self.settings.port)
        return self.handler.apply(translations, font)

    def restore(self) -> int:
        return self.handler.restore()
