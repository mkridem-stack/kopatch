"""DeepL API Free (월 50만 자 무료, 가입 후 키 필요)."""
from __future__ import annotations

import json
import re

from .base import Backend, BatchContext, BatchItem, BackendError, http_request

TOKEN = re.compile(r"⟦(G?\d+)⟧")


class DeepLBackend(Backend):
    name = "deepl"
    label = "DeepL API Free (무료 키 필요, 월 50만 자)"
    batch_size = 40
    needs_key = True

    def __init__(self, api_key: str):
        if not api_key:
            raise BackendError("DeepL API 키가 필요합니다. https://www.deepl.com/pro-api 에서 무료로 발급")
        self.key = api_key
        self.url = ("https://api-free.deepl.com/v2/translate" if api_key.endswith(":fx")
                    else "https://api.deepl.com/v2/translate")

    def translate_batch(self, items: list[BatchItem], ctx: BatchContext) -> list[str]:
        # 토큰을 XML 태그로 감싸 DeepL이 건드리지 않게 한다
        texts = [TOKEN.sub(lambda m: f"<x>{m.group(1)}</x>", it.text) for it in items]
        payload = {
            "text": texts, "target_lang": "KO", "tag_handling": "xml", "ignore_tags": ["x"],
            "preserve_formatting": True,
        }
        if ctx.src_lang and ctx.src_lang != "auto":
            payload["source_lang"] = ctx.src_lang.upper()[:2]
        if ctx.info:
            payload["context"] = ctx.info
        raw = http_request(self.url, payload, headers={"Authorization": f"DeepL-Auth-Key {self.key}"})
        data = json.loads(raw)
        outs = [t["text"] for t in data.get("translations", [])]
        if len(outs) != len(items):
            raise BackendError("DeepL 응답 개수 불일치")
        return [re.sub(r"<x>\s*(G?\d+)\s*</x>", r"⟦\1⟧", o) for o in outs]
