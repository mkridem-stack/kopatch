from __future__ import annotations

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


def make_backend(name: str, api_key: str = "", model: str = "", base_url: str = "") -> Backend:
    if name == "google":
        return GoogleBackend()
    if name == "deepl":
        return DeepLBackend(api_key)
    if name in PRESETS:
        return LLMBackend(name, api_key=api_key, model=model, base_url=base_url)
    raise BackendError(f"알 수 없는 번역 엔진: {name}")


__all__ = ["Backend", "BackendError", "BatchContext", "BatchItem", "make_backend", "BACKEND_CHOICES"]
