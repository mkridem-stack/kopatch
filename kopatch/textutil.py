"""텍스트 처리 유틸리티: 제어코드 보호, 한글 조사 교정, 화면 폭에 맞춘 줄바꿈."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Iterable

TOKEN_FMT = "⟦{}⟧"
TOKEN_RE = re.compile(r"[⟦\[]{1,2}\s*(G?\d+)\s*[⟧\]]{1,2}")

# 엔진별 '번역하면 안 되는' 코드 패턴
PATTERNS_RPGMAKER = [
    r"\\[A-Za-z]+\[[^\]]*\]",        # \C[1] \N[1] \V[3] \I[64]
    r"\\[A-Za-z]+<[^>]*>",           # \n<이름> (플러그인)
    r"\\[{}\\$.|!><^G]",             # \{ \} \\ \$ \. \| \! \> \< \^ \G(화폐 단위)
    r"%\d+",                         # %1 (시스템 메시지)
]
PATTERNS_RENPY = [
    r"\{\{",                         # 이스케이프된 {
    r"\{[^{}]*\}",                   # {b} {/b} {w} {color=#f00}
    r"\[\[",
    r"\[[^\[\]]*\]",                 # [player_name]
    r"%\([a-zA-Z_]+\)[sd]",
]
PATTERNS_UNITY = [
    r"</?[a-zA-Z][^<>]*>",           # <color=#fff> <b> <size=20>
    r"\{\d+(?::[^{}]*)?\}",          # {0} {1:N0}
    r"%[0-9.]*[sdif]",
    r"\\n",                          # 리터럴 \n
]


@dataclass
class Masked:
    text: str
    tokens: dict[str, str] = field(default_factory=dict)   # 토큰ID -> 원문 코드/용어
    glossary_ids: set[str] = field(default_factory=set)    # 용어집 토큰 (복원 시 한글 용어로)
    lead: str = ""
    trail: str = ""


class TokenMismatch(ValueError):
    pass


def protect(text: str, patterns: Iterable[str], glossary: dict[str, str] | None = None) -> Masked:
    """제어코드/용어를 ⟦n⟧ 토큰으로 치환한다. 번역기가 건드리지 못하게 하기 위함."""
    stripped = text.strip()
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()):]
    m = Masked(text="", lead=lead, trail=trail)
    counter = 0

    combined = "|".join(f"(?:{p})" for p in patterns) if patterns else None

    def code_sub(mt: re.Match) -> str:
        nonlocal counter
        tid = str(counter)
        counter += 1
        m.tokens[tid] = mt.group(0)
        return TOKEN_FMT.format(tid)

    out = re.sub(combined, code_sub, stripped) if combined else stripped

    if glossary:
        g = 0
        # 긴 용어부터 치환 (부분 일치 방지)
        for src in sorted(glossary, key=len, reverse=True):
            if not src or src not in out:
                continue
            pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(src) + r"(?![A-Za-z0-9])")

            def gsub(_mt: re.Match, src=src) -> str:
                nonlocal g
                tid = f"G{g}"
                g += 1
                m.tokens[tid] = glossary[src]
                m.glossary_ids.add(tid)
                return TOKEN_FMT.format(tid)

            out = pat.sub(gsub, out)
    m.text = out
    return m


def restore(translated: str, masked: Masked, strict: bool = True) -> str:
    """토큰을 원래 코드/한글 용어로 되돌린다. 토큰이 사라졌거나 중복되면 TokenMismatch."""
    seen: list[str] = []
    parts: list[str] = []
    pos = 0
    for mt in TOKEN_RE.finditer(translated):
        tid = mt.group(1)
        if tid not in masked.tokens:
            continue
        parts.append(translated[pos:mt.start()])
        parts.append("\x00" + tid + "\x00")
        seen.append(tid)
        pos = mt.end()
    parts.append(translated[pos:])
    if strict and sorted(seen) != sorted(masked.tokens):
        raise TokenMismatch(f"토큰 불일치: 기대 {sorted(masked.tokens)} / 결과 {sorted(seen)}")

    text = "".join(parts)

    def put(mt: re.Match) -> str:
        return masked.tokens[mt.group(1)]

    # 용어집 토큰 뒤의 조사를 한글 용어의 받침에 맞게 교정
    def fix_after_glossary(mt: re.Match) -> str:
        tid = mt.group(1)
        word = masked.tokens[tid]
        rest = mt.group(2) or ""
        return word + (fix_josa_for(word, rest) if rest else "")

    if masked.glossary_ids:
        text = re.sub(r"\x00(G\d+)\x00" + JOSA_FOLLOW, fix_after_glossary, text)
    text = re.sub(r"\x00(G?\d+)\x00", put, text)
    text = fix_josa_brackets(text)
    return masked.lead + text.strip() + masked.trail


# ──────────────────────────── 한글 조사 ────────────────────────────
_JOSA_PAIRS = [  # (받침 있을 때, 받침 없을 때)
    ("이라고", "라고"), ("이라는", "라는"), ("이에요", "예요"), ("이었다", "였다"),
    ("이랑", "랑"), ("이나", "나"), ("이며", "며"), ("이여", "여"), ("이야", "야"),
    ("으로", "로"), ("은", "는"), ("이", "가"), ("을", "를"), ("과", "와"), ("아", "야"),
]
_ALL_JOSA = sorted({j for p in _JOSA_PAIRS for j in p}, key=len, reverse=True)
JOSA_FOLLOW = "(" + "|".join(_ALL_JOSA) + r")?(?=$|[\s.,!?…~\"'」』)\]\x00])"


def _jong(ch: str) -> int | None:
    """한글 음절의 종성 인덱스 (0 = 받침 없음). 한글이 아니면 None."""
    code = ord(ch) - 0xAC00
    if 0 <= code < 11172:
        return code % 28
    return None


def _has_batchim(word: str) -> tuple[bool, bool] | None:
    """(받침 있음, ㄹ 받침) 반환. 판단 불가하면 None."""
    for ch in reversed(word.strip()):
        j = _jong(ch)
        if j is not None:
            return j != 0, j == 8
        if ch.isdigit():  # 숫자 읽기: 0영 1일 2이 3삼 4사 5오 6육 7칠 8팔 9구
            return ch in "013678", ch in "178"
        if ch.isalpha():
            # 영문은 마지막 글자 발음으로 대략 판단
            return ch.lower() in "lmnr", ch.lower() in "lr"
        if ch in ")]}>\"'":
            continue
        return None
    return None


def fix_josa_for(word: str, josa: str) -> str:
    info = _has_batchim(word)
    if info is None:
        return josa
    batchim, rieul = info
    for with_b, without_b in _JOSA_PAIRS:
        if josa in (with_b, without_b):
            if with_b == "으로":
                return "로" if (not batchim or rieul) else "으로"
            return with_b if batchim else without_b
    return josa


_BRACKET_JOSA = re.compile(r"([가-힣])(은\(는\)|는\(은\)|이\(가\)|가\(이\)|을\(를\)|를\(을\)|과\(와\)|와\(과\)|\(으\)로|\(이\)라고)")


def fix_josa_brackets(text: str) -> str:
    """'기사은(는)' 처럼 한글 뒤에 붙은 병기형 조사를 올바른 하나로 바꾼다."""
    def sub(mt: re.Match) -> str:
        word, form = mt.group(1), mt.group(2)
        base = form.replace("(", "").replace(")", "")
        key = {"은는": "은", "는은": "은", "이가": "이", "가이": "이", "을를": "을", "를을": "을",
               "과와": "과", "와과": "과", "으로": "으로", "이라고": "이라고"}[base]
        return word + fix_josa_for(word, key)
    return _BRACKET_JOSA.sub(sub, text)


def fix_josa_after_codes(text: str, code_re: str, resolve: Callable[[str], str | None]) -> str:
    """\\N[1] 같은 이름 코드 뒤 조사를 실제 이름(resolve 결과)에 맞게 교정."""
    brackets = r"은\(는\)|는\(은\)|이\(가\)|가\(이\)|을\(를\)|를\(을\)|과\(와\)|와\(과\)|\(으\)로"
    pat = re.compile("(" + code_re + ")(" + brackets + "|" + "|".join(_ALL_JOSA) + r")(?=$|[\s.,!?…~\"'」』)\]\\])")
    norm = {"은는": "은", "는은": "은", "이가": "이", "가이": "이", "을를": "을", "를을": "을",
            "과와": "과", "와과": "과"}

    def sub(mt: re.Match) -> str:
        code, josa = mt.group(1), mt.group(2)
        name = resolve(code)
        if not name:
            return mt.group(0)
        base = josa.replace("(", "").replace(")", "")
        return code + fix_josa_for(name, norm.get(base, base))
    return pat.sub(sub, text)


# ──────────────────────────── 폭/줄바꿈 ────────────────────────────
def char_units(ch: str) -> int:
    """반각=1, 전각(한글/한자)=2 단위."""
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def display_units(text: str, code_re: re.Pattern | None = None,
                  code_width: Callable[[str], int] | None = None) -> int:
    if code_re is None:
        return sum(char_units(c) for c in text)
    total, pos = 0, 0
    for mt in code_re.finditer(text):
        total += sum(char_units(c) for c in text[pos:mt.start()])
        total += code_width(mt.group(0)) if code_width else 0
        pos = mt.end()
    return total + sum(char_units(c) for c in text[pos:])


def wrap(text: str, max_units: int, code_re: re.Pattern | None = None,
         code_width: Callable[[str], int] | None = None) -> list[str]:
    """어절(공백) 단위 줄바꿈. 한 어절이 너무 길면 글자 단위로 자른다. 코드는 쪼개지 않음."""
    lines: list[str] = []
    for para in text.split("\n"):
        words = para.split(" ")
        cur = ""
        for w in words:
            cand = w if not cur else cur + " " + w
            if display_units(cand, code_re, code_width) <= max_units or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = w
            # 어절 하나가 한 줄보다 긴 경우 강제 분할
            while display_units(cur, code_re, code_width) > max_units and len(cur) > 1:
                cut = _hard_cut(cur, max_units, code_re, code_width)
                lines.append(cur[:cut])
                cur = cur[cut:]
        lines.append(cur)
    return lines


def _hard_cut(s: str, max_units: int, code_re, code_width) -> int:
    spans = [(m.start(), m.end()) for m in code_re.finditer(s)] if code_re else []
    best = 1
    for i in range(1, len(s)):
        if any(a < i < b for a, b in spans):
            continue
        if display_units(s[:i], code_re, code_width) > max_units:
            break
        best = i
    return best


def has_letters(text: str) -> bool:
    """번역할 가치가 있는 문자(알파벳/가나/한자)가 있는지."""
    return any(ch.isalpha() and not ("가" <= ch <= "힣") for ch in text)


def is_already_korean(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    ko = sum(1 for c in letters if "가" <= c <= "힣")
    return ko / len(letters) > 0.5
