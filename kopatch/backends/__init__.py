from __future__ import annotations

import re

from .base import Backend, BackendError, BatchContext, BatchItem
from .deepl import DeepLBackend
from .google import GoogleBackend
from .llm import PRESETS, LLMBackend

BACKEND_CHOICES = {
    "google": GoogleBackend.label,
    "gemini": PRESETS["gemini"]["label"],
    "ollama": PRESETS["ollama"]["label"],
    "lmstudio": PRESETS["lmstudio"]["label"],
    "deepl": DeepLBackend.label,
    "custom": PRESETS["custom"]["label"],
}


def clean_api_key(key: str) -> str:
    """붙여넣을 때 딸려 온 공백/보이지 않는 문자는 지우고, 한글 등 잘못된 글자가 있으면 알려준다."""
    key = re.sub(r"[\s\u200b-\u200f\u2028-\u202f\u2060\ufeff]", "", key or "")
    key = key.strip("\"'“”‘’")
    bad = [(i, ch) for i, ch in enumerate(key) if not (32 < ord(ch) < 127)]
    if bad:
        i, ch = bad[0]
        raise BackendError(
            f"API 키에 영문/숫자가 아닌 글자('{ch}', {i + 1}번째 글자)가 섞여 있습니다.\n"
            "한/영 키를 영문으로 바꾸고, 발급 페이지에서 키를 다시 복사해 붙여넣어 주세요.\n"
            "(Gemini 키는 보통 'AIza' 로 시작하는 39자입니다)")
    return key


def make_backend(name: str, api_key: str = "", model: str = "", base_url: str = "") -> Backend:
    api_key = clean_api_key(api_key) if api_key else ""
    if name == "gemini" and api_key and not api_key.startswith("AIza"):
        import logging
        logging.getLogger("kopatch").warning("Gemini 키가 보통의 형식('AIza…')과 다릅니다. 인증 오류가 나면 키를 확인하세요.")
    if name == "google":
        return GoogleBackend()
    if name == "deepl":
        return DeepLBackend(api_key)
    if name in PRESETS:
        return LLMBackend(name, api_key=api_key, model=model, base_url=base_url)
    raise BackendError(f"알 수 없는 번역 엔진: {name}")


__all__ = ["Backend", "BackendError", "BatchContext", "BatchItem", "make_backend", "BACKEND_CHOICES"]
