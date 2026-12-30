"""번역 파이프라인: 캐시 → 제어코드/용어 보호 → 번역 엔진 → 검증 → 조사 교정 → 캐시 저장."""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable, Iterable

from . import textutil as tu
from .backends import Backend, BackendError, BatchContext, BatchItem
from .backends.base import QuotaExceeded, TransientError
from .cache import TranslationCache
from .glossary import Glossary

log = logging.getLogger("kopatch")


@dataclass
class Entry:
    """게임에서 뽑아낸 번역 단위 하나."""
    id: str
    text: str
    kind: str = "dialogue"
    speaker: str = ""
    max_units: int = 0
    priority: int = 5       # 작을수록 먼저 번역 (0: 화면에 실제로 나온 문장)


class Translator:
    def __init__(self, backend: Backend, cache: TranslationCache, glossary: Glossary,
                 src_lang: str = "en", patterns: Iterable[str] = (), upgrade: bool = False,
                 fallback: Backend | None = None):
        self.backend = backend
        # 무료 사용량이 바닥나면 나머지를 이어서 번역할 엔진 (예: Google). 나중에 '다시 번역'으로 교체 가능.
        self.fallback = fallback
        self.quota_hit = ""
        # upgrade=True: 다른 엔진으로 번역해 둔 문장을 지금 엔진으로 다시 번역 (사람이 고친 번역은 제외)
        self.upgrade = upgrade
        self.upgraded = 0
        self.cache = cache
        self.glossary = glossary
        self.src_lang = src_lang
        self.patterns = list(patterns)
        self.stop_event = threading.Event()
        self.failed: list[str] = []
        self._recent: list[str] = []

    # ── 단일 문장 (Unity 실시간 서버용) ──
    def translate_one(self, text: str, kind: str = "ui") -> str:
        res = self.translate([Entry("x", text, kind)])
        return res.get("x", text)

    def translate(self, entries: list[Entry], progress: Callable[[int, int], None] | None = None) -> dict[str, str]:
        out: dict[str, str] = {}
        todo: list[Entry] = []
        old: dict[str, str] = {}
        seen: dict[tuple[str, str], list[str]] = {}
        for e in entries:
            key = (e.text, e.kind)
            if key in seen:
                seen[key].append(e.id)
                continue
            seen[key] = [e.id]
            if not tu.has_letters(e.text) or tu.is_already_korean(e.text):
                continue
            hit = self.cache.get_entry(e.text, e.kind)
            if hit is not None and (not self.upgrade or hit[2] or hit[1] == self.backend.name):
                out[e.id] = hit[0]
            else:
                if hit is not None:
                    old[e.id] = hit[0]   # 다시 번역에 실패하면 기존 번역 유지
                todo.append(e)

        todo.sort(key=lambda e: e.priority)   # 화면에 나온 문장 → 데이터 파일 → 코드 속 문장 순
        total, done = len(todo), 0
        if progress:
            progress(0, total)
        bs = max(1, self.backend.batch_size)
        for start in range(0, total, bs):
            if self.stop_event.is_set():
                break
            chunk = todo[start:start + bs]
            try:
                results = self._translate_chunk(chunk)
            except QuotaExceeded as qe:
                self.quota_hit = str(qe)
                if self.fallback is None:
                    log.warning("%s 번역을 멈춥니다.", qe)
                    break
                log.warning("%s 나머지는 %s 로 이어서 번역합니다.", qe, self.fallback.label)
                self.backend, self.fallback = self.fallback, None
                results = self._translate_chunk(chunk)
            for e, ko in zip(chunk, results):
                if ko:
                    out[e.id] = ko
                    self.cache.put(e.text, ko, e.kind, self.backend.name)
                    if e.id in old:
                        self.upgraded += 1
                elif e.id in old:
                    out[e.id] = old[e.id]
                    self.failed.append(e.text)
                else:
                    self.failed.append(e.text)
            done += len(chunk)
            if progress:
                progress(done, total)

        # 중복 항목에 결과 복사
        for ids in seen.values():
            if ids[0] in out:
                for other in ids[1:]:
                    out[other] = out[ids[0]]
            else:
                for other in ids[1:]:
                    if other in out:
                        out[ids[0]] = out[other]
                        break
        return out

    def _ctx(self, texts: list[str]) -> BatchContext:
        return BatchContext(
            src_lang=self.src_lang,
            glossary=self.glossary.relevant(texts) if self.backend.is_llm else {},
            tones=self.glossary.tones,
            info=self.glossary.info,
            previous=list(self._recent[-8:]),
        )

    def _mask(self, text: str) -> tu.Masked:
        gl = None if self.backend.is_llm else self.glossary.all_terms()
        pats = list(self.patterns)
        if not self.backend.is_llm:
            pats.append(r"\n")  # 기계번역기는 줄바꿈을 잘 망가뜨리므로 보호
        return tu.protect(text, pats, gl)

    def _translate_chunk(self, chunk: list[Entry]) -> list[str]:
        masks = [self._mask(e.text) for e in chunk]
        items = [BatchItem(m.text, e.kind, e.speaker, e.max_units) for m, e in zip(masks, chunk)]
        try:
            raw = self.backend.translate_batch(items, self._ctx([e.text for e in chunk]))
        except QuotaExceeded:
            raise
        except TransientError as err:
            # 요청 제한/네트워크 문제: 쪼개 보내면 요청만 늘어나므로 이번 묶음은 건너뜀 (다음 실행 때 재시도)
            log.warning("번역 묶음 건너뜀 (%d문장): %s", len(chunk), err)
            return [""] * len(chunk)
        except BackendError as err:
            if len(chunk) == 1:
                log.warning("번역 실패: %s (%s)", chunk[0].text[:60], err)
                return [""]
            mid = len(chunk) // 2   # 응답 형식 문제일 수 있으니 반으로 나눠 다시
            return self._translate_chunk(chunk[:mid]) + self._translate_chunk(chunk[mid:])

        results = []
        for e, m, r in zip(chunk, masks, raw):
            results.append(self._finish(e, m, r))
        self._recent.extend(e.text for e in chunk if e.kind == "dialogue")
        self._recent = self._recent[-20:]
        return results

    def _finish(self, e: Entry, m: tu.Masked, raw: str, retried: bool = False) -> str:
        raw = _clean(raw, e.text)
        if raw:
            try:
                return tu.restore(raw, m)
            except tu.TokenMismatch:
                pass
        if retried:
            return self._split_fallback(e)
        # 한 문장만 다시 요청
        try:
            again = self.backend.translate_batch([BatchItem(m.text, e.kind, e.speaker, e.max_units)],
                                                 self._ctx([e.text]))[0]
        except BackendError:
            again = ""
        return self._finish(e, m, again, retried=True)

    def _split_fallback(self, e: Entry) -> str:
        """최후 수단: 코드 사이 조각만 따로 번역해 코드는 100% 보존."""
        combined = "|".join(f"(?:{p})" for p in self.patterns + [r"\n"])
        pieces = re.split(f"({combined})", e.text)
        out = []
        for i, piece in enumerate(pieces):
            if i % 2 == 1 or not tu.has_letters(piece):
                out.append(piece)
                continue
            m = tu.protect(piece, [], None if self.backend.is_llm else self.glossary.all_terms())
            try:
                r = self.backend.translate_batch([BatchItem(m.text, e.kind, e.speaker)], self._ctx([piece]))[0]
                out.append(tu.restore(_clean(r, piece), m, strict=False))
            except (BackendError, tu.TokenMismatch):
                return ""
        return tu.fix_josa_brackets("".join(out))


def _clean(ko: str, src: str) -> str:
    ko = (ko or "").strip()
    # AI가 덧붙인 따옴표 제거
    for q in ('"', "“", "'", "「"):
        if ko.startswith(q) and not src.strip().startswith(q) and len(ko) > 1:
            ko = ko.strip("\"“”'「」")
    return ko
