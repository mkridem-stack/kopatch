"""OpenAI 호환 Chat API 를 쓰는 AI 번역.

무료로 쓸 수 있는 조합:
  - Ollama (내 PC에서 실행, 완전 무료·오프라인)  http://localhost:11434/v1
  - LM Studio (내 PC)                         http://localhost:1234/v1
  - Google Gemini API 무료 티어 (키 필요)       https://generativelanguage.googleapis.com/v1beta/openai
"""
from __future__ import annotations

import json
import logging
import re
import time

from .base import Backend, BatchContext, BatchItem, BackendError, http_request

log = logging.getLogger("kopatch")

PRESETS = {
    "gemini": {
        "label": "Google Gemini (무료 티어, 키 필요) — 추천",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "needs_key": True,
        "batch_size": 100,      # 요청 횟수를 줄여 무료 티어 분당 제한에 덜 걸리게
        "min_interval": 4.5,    # 요청 사이 최소 간격(초) — 분당 약 13회 이하
    },
    "ollama": {
        "label": "Ollama (내 PC AI, 완전 무료·오프라인, 그래픽카드 권장)",
        "base_url": "http://localhost:11434/v1",
        "model": "exaone3.5:7.8b",
        "needs_key": False,
        "batch_size": 15,
    },
    "lmstudio": {
        "label": "LM Studio (내 PC AI)",
        "base_url": "http://localhost:1234/v1",
        "model": "local-model",
        "needs_key": False,
        "batch_size": 15,
    },
    "custom": {
        "label": "기타 OpenAI 호환 API",
        "base_url": "",
        "model": "",
        "needs_key": True,
        "batch_size": 30,
    },
}

KIND_HINT = {
    "dialogue": "대사",
    "choice": "선택지 (짧게)",
    "name": "이름/명칭 (짧게, 고유명사는 음역 또는 의미에 맞는 이름)",
    "ui": "UI 문구 (짧고 간결하게, 명사형/해요체 버튼 문구)",
    "description": "아이템/스킬 설명 (간결한 설명체)",
    "system": "시스템 메시지 (게임 공식 한국어판 스타일)",
}

SYSTEM_PROMPT = """당신은 PC 게임 공식 한국어판을 만드는 전문 현지화 번역가입니다.
목표: 한국 게이머가 번역투를 느끼지 않는 자연스러운 한국어.

규칙:
1. ⟦0⟧, ⟦G1⟧ 같은 토큰은 게임 코드입니다. 절대 지우거나 바꾸거나 번역하지 말고, 문장 속 알맞은 위치에 정확히 그대로 넣으세요.
2. 직역하지 말고 의미와 감정을 살려 한국어답게 옮기세요. 영어식 대명사(그는/그녀는/당신은)는 꼭 필요할 때만 쓰세요.
3. 용어집이 주어지면 반드시 그 번역어를 쓰세요.
4. 캐릭터 말투 설정이 있으면 따르세요. 없으면 문맥으로 판단해 일관되게 쓰세요.
5. UI·선택지·이름은 짧게. max가 주어지면 그 폭(반각 1, 한글 2 단위)을 넘지 않게 줄이세요.
6. 원문에 없는 설명, 주석, 따옴표를 덧붙이지 마세요. 원문의 줄바꿈(\\n) 개수는 유지할 필요 없습니다.
7. 출력은 JSON 객체 하나만: {"번호": "번역문", ...}. 다른 글은 쓰지 마세요."""


class LLMBackend(Backend):
    is_llm = True

    def __init__(self, preset: str = "gemini", api_key: str = "", model: str = "", base_url: str = "",
                 temperature: float = 0.3):
        p = PRESETS.get(preset, PRESETS["custom"])
        self.name = preset
        self.label = p["label"]
        self.base_url = (base_url or p["base_url"]).rstrip("/")
        self.model = model or p["model"]
        self.key = api_key
        self.batch_size = p["batch_size"]
        self.min_interval = p.get("min_interval", 0.0)
        self._last_call = 0.0
        self.temperature = temperature
        if p["needs_key"] and not api_key and preset != "custom":
            raise BackendError(f"{p['label']} 은(는) API 키가 필요합니다.")
        if not self.base_url or not self.model:
            raise BackendError("API 주소와 모델 이름을 입력하세요.")

    def _prompt(self, items: list[BatchItem], ctx: BatchContext) -> str:
        parts = []
        if ctx.info:
            parts.append(f"[게임 정보]\n{ctx.info}")
        if ctx.glossary:
            parts.append("[용어집]\n" + "\n".join(f"{k} → {v}" for k, v in ctx.glossary.items()))
        speakers = {it.speaker for it in items if it.speaker}
        tones = {k: v for k, v in ctx.tones.items() if k in speakers}
        if tones:
            parts.append("[캐릭터 말투]\n" + "\n".join(f"{k}: {v}" for k, v in tones.items()))
        if ctx.previous:
            parts.append("[직전 대사 (참고용, 번역하지 마세요)]\n" + "\n".join(ctx.previous[-8:]))
        lines = []
        for i, it in enumerate(items, 1):
            meta = [KIND_HINT.get(it.kind, it.kind)]
            if it.speaker:
                meta.append(f"화자: {it.speaker}")
            if it.max_units:
                meta.append(f"max: {it.max_units}")
            lines.append(json.dumps({"n": str(i), "info": ", ".join(meta), "text": it.text}, ensure_ascii=False))
        parts.append(f"[번역할 문장 (원문 언어: {ctx.src_lang})]\n" + "\n".join(lines))
        return "\n\n".join(parts)

    def _pick_model(self, headers: dict) -> bool:
        """설정한 모델이 없으면(404) 사용 가능한 모델 중에서 자동 선택."""
        self._model_fixed = True
        try:
            data = json.loads(http_request(self.base_url + "/models", headers=headers, timeout=30, retries=1))
            ids = [m.get("id", "") for m in data.get("data", [])]
        except (BackendError, ValueError):
            return False
        pick = choose_model(ids)
        if pick and pick != self.model:
            log.warning("모델 '%s' 을(를) 찾을 수 없어 '%s' 을(를) 사용합니다.", self.model, pick)
            self.model = pick
            return True
        return False

    def translate_batch(self, items: list[BatchItem], ctx: BatchContext) -> list[str]:
        wait = self._last_call + self.min_interval - time.time()
        if wait > 0:
            time.sleep(wait)   # 제한에 걸린 뒤 기다리는 것보다, 미리 속도를 맞추는 편이 훨씬 빠르다
        self._last_call = time.time()
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        body = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": self._prompt(items, ctx)},
            ],
            "response_format": {"type": "json_object"},
        }
        try:
            # 무료 티어는 분당 요청 제한이 있어 재시도를 넉넉히 (최대 약 2분 대기)
            raw = http_request(self.base_url + "/chat/completions", body, headers=headers, timeout=300, retries=6)
        except BackendError as e:
            if "HTTP 404" in str(e) and not getattr(self, "_model_fixed", False) and self._pick_model(headers):
                body["model"] = self.model
                raw = http_request(self.base_url + "/chat/completions", body, headers=headers, timeout=300, retries=6)
            else:
                raise
        try:
            content = json.loads(raw)["choices"][0]["message"]["content"]
        except Exception as e:  # noqa: BLE001
            raise BackendError(f"AI 응답 해석 실패: {raw[:300]!r}") from e
        data = _parse_json_object(content)
        out = []
        for i in range(1, len(items) + 1):
            v = data.get(str(i))
            if isinstance(v, dict):
                v = v.get("text") or v.get("번역") or ""
            out.append(v if isinstance(v, str) else "")
        return out


def choose_model(ids: list[str]) -> str | None:
    """사용 가능한 모델 목록에서 번역에 알맞은 빠른 모델 선택 (예: 가장 최신 gemini-*-flash)."""
    ids = [i.split("/")[-1] for i in ids]
    bad = ("lite", "image", "tts", "audio", "live", "embedding", "vision", "thinking", "exp", "preview")
    good = [i for i in ids if "flash" in i and not any(b in i for b in bad)]
    if not good:
        good = [i for i in ids if "flash" in i]
    if not good:
        return None

    def ver(i: str) -> tuple:
        return tuple(int(x) for x in re.findall(r"\d+", i)[:3])
    return sorted(good, key=ver)[-1]


def _parse_json_object(content: str) -> dict:
    content = content.strip()
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content)
    try:
        obj = json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            raise BackendError(f"AI가 JSON을 돌려주지 않았습니다: {content[:200]}")
        obj = json.loads(m.group(0))
    if isinstance(obj, list):  # [{"n":"1","text":..}] 형태로 답한 경우
        return {str(x.get("n")): x.get("text", "") for x in obj if isinstance(x, dict)}
    return obj
