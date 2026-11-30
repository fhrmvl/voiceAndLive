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


def hint_echo(text: str, hints: list[str]) -> bool:
    """텍스트 *끝*에서 힌트 낱말 2개 이상이 붙어 나온 경우(모델 에코).

    모델이 어휘 목록 자체를 전사문 끝에 뱉는 일이 있다(실측:
    ``"…하거든 김경민, 김수윤, 김수윤, 김희윤"``, Issue #21). 발화에 없던
    이름이 전사문에 끼어드는 경우(AC-2)이고, 힌트 없이 다시 전사한다.
    힌트가 하나만 남아 있으면 실제 발화였을 수도 있어서 건드리지 않는다 —
    힌트 하나가 문장 끝에 붙은 것은 ``strip_leaked_hint``가 따로 다룬다.
    """
    if not hints:
        return False
    tokens = [t for t in _tokens(text) if t]
    if len(tokens) < 2:
        return False
    hint_set = {h.lower() for h in hints}
    run = 0
    for token in reversed(tokens):
        if token.lower() in hint_set:
            run += 1
        else:
            break
    return run >= 2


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
        if t and not hint_dominated(t, hints) and not hint_echo(t, hints)
        and not looks_hallucinated(t)
    ]
    if usable:
        return max(usable, key=lambda pair: len(pair[1]))
    # 다 못 쓰는 후보면 힌트에 끌리지 않은 것 → 반복이 적은 것 → 긴 것 순으로.
    pool = [(h, t) for h, t in candidates if t] or candidates
    return max(pool, key=lambda pair: (not hint_dominated(pair[1], hints), not hint_echo(pair[1], hints), len(pair[1])))


def strip_hint_echo(text: str, hints: list[str]) -> str:
    """문장 끝에 붙은 힌트 2개 이상의 연속(에코)을 걷어낸다.

    재전사가 못 막고 남은 에코("…하거든 김경민, 김수윤, 김희윤")를 걷는
    두 번째 방어다(Issue #21 AC-2). 끝에 붙은 *연속*만 지운다 — 문장 중간의
    이름은 실제 발화일 수 있어서 건드리지 않는다. 반복 정리(``clean_repeats``)
    가 쉼표까지 빼고 이름을 이어붙일 수 있으니("김경민김수윤김희윤"),
    공백·문장부호를 허용한 힌트 *문구*로 끝을 소비하는 방식이다.
    """
    import re

    if not text or not hints:
        return text
    ordered = sorted((re.escape(h) for h in hints), key=len, reverse=True)
    sep = r"[\s,.!?;:·ㆍ]*"
    pattern = re.compile("(" + sep + "(" + "|".join(ordered) + ")" + ")+$"
)
    match = pattern.search(text)
    if not match:
        return text
    consumed = 0
    for m in re.finditer("(" + "|".join(ordered) + ")", match.group(0)):
        consumed += 1
    if consumed < 2:
        return text
    kept = text[: match.start()].rstrip(" ,.!?;:·ㆍ")
    return kept if kept else text


def final_text(text: str, hints: list[str]) -> str:
    """힌트를 쓴 결과에서 끼어든 토큰을 걷어낸다."""
    return strip_leaked_hint(text, hints)
