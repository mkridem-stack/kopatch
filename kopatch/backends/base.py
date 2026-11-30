from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) KoPatch/0.1"


@dataclass
class BatchItem:
    text: str                 # 토큰으로 보호된 원문
    kind: str = "dialogue"    # dialogue | choice | name | ui | description | system
    speaker: str = ""
    max_units: int = 0        # 0 = 제한 없음 (반각 1, 한글 2 단위)


@dataclass
class BatchContext:
    src_lang: str = "en"
    glossary: dict[str, str] = field(default_factory=dict)
    tones: dict[str, str] = field(default_factory=dict)
    info: str = ""
    previous: list[str] = field(default_factory=list)   # 직전 대사(원문) — 문맥용


class BackendError(RuntimeError):
    pass


class Backend:
    name = "base"
    label = "기본"
    is_llm = False          # True면 용어집을 프롬프트로 전달, False면 토큰 치환으로 강제
    batch_size = 20
    needs_key = False

    def translate_batch(self, items: list[BatchItem], ctx: BatchContext) -> list[str]:
        raise NotImplementedError


def http_request(url: str, data: dict | bytes | None = None, headers: dict | None = None,
                 method: str | None = None, timeout: float = 120, retries: int = 4,
                 form: bool = False) -> bytes:
    """재시도/백오프가 있는 단순 HTTP 클라이언트 (표준 라이브러리만 사용)."""
    hdrs = {"User-Agent": USER_AGENT}
    hdrs.update(headers or {})
    body = None
    if isinstance(data, dict):
        if form:
            body = urllib.parse.urlencode(data, doseq=True).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            body = json.dumps(data).encode()
            hdrs.setdefault("Content-Type", "application/json")
    elif isinstance(data, bytes):
        body = data
    delay = 2.0
    last: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            for v in hdrs.values():
                v.encode("latin-1")
        except UnicodeEncodeError as e:
            raise BackendError("API 키(또는 설정값)에 한글 등 사용할 수 없는 글자가 섞여 있습니다. "
                               "한/영 키를 영문으로 바꾸고 키를 다시 붙여넣어 주세요.") from e
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last = e
            detail = e.read()[:500].decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                retry_after = e.headers.get("Retry-After")
                time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else delay)
                delay *= 2
                continue
            if e.code in (401, 403):
                raise BackendError(f"인증 실패 (HTTP {e.code}). API 키를 확인하세요. {detail}") from e
            raise BackendError(f"HTTP {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
            if attempt < retries:
                time.sleep(delay)
                delay *= 2
                continue
    raise BackendError(f"네트워크 오류: {last}")
