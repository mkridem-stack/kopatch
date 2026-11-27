"""용어집/말투/게임 설명 파일 (glossary.txt).

형식 예시:
    [게임정보]
    중세 판타지 RPG. 진지하고 어두운 분위기.

    [용어]
    Ember Knight = 잿불 기사
    HP = HP

    [말투]
    Aria = 반말, 밝고 활발한 10대 소녀
    King Leon = 하오체, 위엄 있는 노왕
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

TEMPLATE = """# KoPatch 용어집 — 이 파일을 고치면 번역 품질이 크게 좋아집니다.
# '#'으로 시작하는 줄은 무시됩니다.

[게임정보]
# 게임 장르와 분위기를 한두 줄로 적어주세요. (AI 번역 엔진이 참고합니다)

[용어]
# 원문 = 번역      (고유명사, 스킬명 등을 항상 같은 말로 번역)
# Ember Knight = 잿불 기사

[말투]
# 캐릭터 이름 = 말투 설명   (AI 번역 엔진 전용)
# Aria = 반말, 밝고 활발한 10대 소녀
"""


@dataclass
class Glossary:
    terms: dict[str, str] = field(default_factory=dict)
    tones: dict[str, str] = field(default_factory=dict)
    info: str = ""
    auto_terms: dict[str, str] = field(default_factory=dict)  # DB에서 자동 수집한 이름들

    @classmethod
    def load(cls, path: Path) -> "Glossary":
        g = cls()
        if not path.exists():
            return g
        section = None
        info_lines = []
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1].strip()
                continue
            if section == "게임정보":
                info_lines.append(line)
            elif section in ("용어", "말투") and "=" in line:
                k, v = (s.strip() for s in line.split("=", 1))
                if k:
                    (g.terms if section == "용어" else g.tones)[k] = v
        g.info = " ".join(info_lines)
        return g

    @staticmethod
    def ensure_template(path: Path) -> None:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(TEMPLATE, encoding="utf-8")

    def all_terms(self) -> dict[str, str]:
        merged = dict(self.auto_terms)
        merged.update(self.terms)  # 사용자가 적은 것이 우선
        return {k: v for k, v in merged.items() if k and v and k != v}

    def relevant(self, texts: list[str]) -> dict[str, str]:
        """이 배치에 실제로 등장하는 용어만 (프롬프트 절약)."""
        blob = "\n".join(texts)
        return {k: v for k, v in self.all_terms().items() if k in blob}
