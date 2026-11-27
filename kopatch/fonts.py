"""무료(OFL) 한글 폰트. 원본 게임 분위기에 맞는 폰트를 골라 자동으로 내려받는다."""
from __future__ import annotations

from pathlib import Path

from .backends.base import http_request

FONTS = {
    "nanumgothic": {
        "label": "나눔고딕 — 깔끔한 고딕 (일반 게임 추천)",
        "file": "NanumGothic.ttf",
        "url": "https://cdn.jsdelivr.net/npm/@expo-google-fonts/nanum-gothic@0.4.0/400Regular/NanumGothic_400Regular.ttf",
    },
    "pretendard": {
        "label": "프리텐다드 — 현대적인 UI 폰트 (SF/현대물)",
        "file": "Pretendard-Regular.ttf",
        "url": "https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/public/static/alternative/Pretendard-Regular.ttf",
    },
    "nanummyeongjo": {
        "label": "나눔명조 — 명조/세리프 (판타지, 고전풍 게임)",
        "file": "NanumMyeongjo.ttf",
        "url": "https://cdn.jsdelivr.net/npm/@expo-google-fonts/nanum-myeongjo@0.4.1/400Regular/NanumMyeongjo_400Regular.ttf",
    },
    "galmuri11": {
        "label": "갈무리11 — 도트 픽셀 폰트 (픽셀 아트 게임)",
        "file": "Galmuri11.ttf",
        "url": "https://cdn.jsdelivr.net/npm/galmuri@2.40.3/dist/Galmuri11.ttf",
    },
}

CACHE_DIR = Path.home() / ".kopatch" / "fonts"


def get_font(choice: str) -> Path:
    """choice 가 FONTS 키면 다운로드(캐시), 파일 경로면 그대로 사용."""
    p = Path(choice)
    if p.suffix.lower() in (".ttf", ".otf") and p.exists():
        return p
    info = FONTS.get(choice) or FONTS["nanumgothic"]
    dst = CACHE_DIR / info["file"]
    if not dst.exists() or dst.stat().st_size < 10_000:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        data = http_request(info["url"], timeout=120)
        if len(data) < 10_000:
            raise RuntimeError(f"폰트 다운로드 실패: {info['url']}")
        dst.write_bytes(data)
    return dst


def suggest_font(original_font_name: str) -> str:
    """원본 폰트 이름으로 어울리는 한글 폰트 추천."""
    n = original_font_name.lower()
    if any(k in n for k in ("pixel", "bit", "dot", "px", "mplus_bitmap", "8x8", "press start", "silkscreen")):
        return "galmuri11"
    if any(k in n for k in ("serif", "times", "garamond", "georgia", "mincho", "book", "baskerville", "cinzel")) \
            and "sans" not in n:
        return "nanummyeongjo"
    return "nanumgothic"
