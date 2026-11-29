"""어휘 힌트 정책(Issue #8 AC-3).

힌트(``hotwords``)는 영어 단어를 원 표기로 살리지만 대가가 있다. 한국어만
이어지는 발화에 힌트를 붙이면 모델이 힌트 쪽으로 끌려 문장이 어휘 목록으로
바뀌는 일이 생긴다(실측: "다음 주에 Slack으로 공유합니다" →
"Next, Slack, GitHub, ...").

그래서 정책은 이렇게 둔다.

- ``always``: 힌트를 한 번만 쓴다.
- ``off``: 힌트를 쓰지 않는다.
- ``auto``(기본): 힌트를 쓰고, 결과가 힌트 단어 위주로 뒤덮였으면 **힌트 없이
  한 번 더** 전사해 나은 쪽을 쓴다. 힌트가 잘 맞은 경우에는 두 번 돌지 않는다.
"""

from __future__ import annotations

from .hints import strip_leaked_hint

POLICIES = ("auto", "always", "off")

# 이 비율을 넘으면 "힌트에 끌린 결과"로 본다.
DOMINATED_RATIO = 0.5
# 너무 짧은 결과는 비율이 쉽게 튀므로 판단하지 않는다.
MIN_TOKENS = 4


def normalize_policy(raw: str | None) -> str:
    value = (raw or "auto").strip().lower()
    return value if value in POLICIES else "auto"


def _tokens(text: str) -> list[str]:
    return [t.strip(",.!?;:·ㆍ\"'()[]") for t in (text or "").split()]


def hint_dominated(text: str, hints: list[str]) -> bool:
    """결과가 힌트 단어 위주로 뒤덮였는지(힌트가 해를 끼친 경우) 판단한다.

    여러 단어짜리 힌트("Microsoft Teams")는 하나의 문구로 보고, 그 문구가
    나오면 등장 단어 수만큼 히트로 센다 — 토큰 하나만 비교하면 "Microsoft"와
    "Teams"가 따로 놀아 다단어 힌트를 하나도 못 잡는다(실제 발생).
    """
    if not hints:
        return False
    tokens = [t for t in _tokens(text) if t]
    if len(tokens) < MIN_TOKENS:
        return False

    lowered = text.lower()
    # 긴 힌트부터 지워 나가며 겹쳐 세지 않게 한다("Teams" ⊂ "Microsoft Teams").
    ordered = sorted({h.lower() for h in hints}, key=len, reverse=True)
    remaining = lowered
    hit = 0
    for hint in ordered:
        count = remaining.count(hint)
        if count:
            hit += count * len(hint.split())
            remaining = remaining.replace(hint, " ")
    return hit / len(tokens) > DOMINATED_RATIO


def pick(candidates: list[tuple[str | None, str]], hints: list[str]) -> tuple[str | None, str]:
    """힌트 사용 여부가 다른 후보들 중 나은 것을 고른다.

    ``candidates``는 ``(hint, text)`` 목록이고 순서는 시도 순서다. 힌트에 끌린
    후보는 버리고, 남은 것 중 가장 긴 텍스트를 쓴다(정보가 더 많은 쪽). 다만
    **반복 혈상이 심한 후보는 길어도 버린다** — 깨진 쪽이 더 길어서 골라지면
    정리가 아무 의미가 없다(실제 발생).
    """
    from .repeats import looks_hallucinated

    usable = [
        (h, t)
        for h, t in candidates
        if t and not hint_dominated(t, hints) and not looks_hallucinated(t)
    ]
    if usable:
        return max(usable, key=lambda pair: len(pair[1]))
    # 다 못 쓰는 후보면 힌트에 끌리지 않은 것 → 반복이 적은 것 → 긴 것 순으로.
    pool = [(h, t) for h, t in candidates if t] or candidates
    return max(pool, key=lambda pair: (not hint_dominated(pair[1], hints), len(pair[1])))


def final_text(text: str, hints: list[str]) -> str:
    """힌트를 쓴 결과에서 끼어든 토큰을 걷어낸다."""
    return strip_leaked_hint(text, hints)
