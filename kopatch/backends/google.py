"""Google 번역 (키 없이 무료). 품질은 보통이지만 설치/가입이 전혀 필요 없다."""
from __future__ import annotations

import json
import time
import urllib.parse

from .base import Backend, BatchContext, BatchItem, BackendError, http_request

URL = "https://translate.googleapis.com/translate_a/single"
SEP = "\n"
MAX_CHARS = 1500


class GoogleBackend(Backend):
    name = "google"
    label = "Google 번역 (무료, 키 불필요)"
    batch_size = 40

    def __init__(self, delay: float = 0.4):
        self.delay = delay

    def _call(self, text: str, src: str) -> str:
        q = urllib.parse.urlencode({"client": "gtx", "sl": src or "auto", "tl": "ko", "dt": "t", "q": text})
        raw = http_request(f"{URL}?{q}", timeout=30)
        time.sleep(self.delay)
        try:
            data = json.loads(raw.decode("utf-8"))
            return "".join(seg[0] for seg in data[0] if seg and seg[0])
        except Exception as e:  # noqa: BLE001
            raise BackendError(f"Google 응답 해석 실패: {raw[:200]!r}") from e

    def translate_batch(self, items: list[BatchItem], ctx: BatchContext) -> list[str]:
        results: list[str | None] = [None] * len(items)
        # 줄바꿈이 없는 짧은 문장끼리 묶어서 한 번에 요청
        group: list[int] = []
        size = 0

        def flush():
            nonlocal group, size
            if not group:
                return
            joined = SEP.join(items[i].text for i in group)
            out = self._call(joined, ctx.src_lang).split(SEP)
            if len(out) == len(group):
                for i, t in zip(group, out):
                    results[i] = t.strip()
            else:  # 줄 수가 어긋나면 하나씩
                for i in group:
                    results[i] = self._call(items[i].text, ctx.src_lang).strip()
            group, size = [], 0

        for i, it in enumerate(items):
            if "\n" in it.text or len(it.text) > MAX_CHARS // 2:
                results[i] = self._call(it.text, ctx.src_lang)
                continue
            if size + len(it.text) > MAX_CHARS:
                flush()
            group.append(i)
            size += len(it.text) + 1
        flush()
        return [r or "" for r in results]
