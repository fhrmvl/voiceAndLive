"""어휘 힌트 — 코드 스위칭 표기를 유지하기 위한 무료 로컬 기법(Issue #8 AC-3).

Whisper는 한국어 문장 속 영어 단어를 한글 음차로 바꾸는 일이 잦다
("zoom" → "중"/"수음", "slack" → "슬래그"). faster-whisper의 ``hotwords``(또는
``initial_prompt``)에 영어 제품 이름·용어를 넣으면 원 표기 그대로 전사된다.

대가가 둘 있다.
1) 힌트 문장 자체가 전사문에 섞여 나올 수 있다.
2) 힌트가 매 구간에 붙으면 전사가 느려지고 결과가 힌트로 끌린다.
그래서 (a) 단어 목록만 짧게 넣고, (b) 힌트에서 온 것으로 보이는 토큰을 걷어낸다.
"""

from __future__ import annotations

import re

# 기본 어휘: 협업 도구 이름 위주. 사용자가 VT_LANGUAGE_HINTS로 덮거나 더할 수 있다.
DEFAULT_HINTS: tuple[str, ...] = (
    "Zoom", "Slack", "GitHub", "GitLab", "Notion", "Jira", "Confluence",
    "Figma", "Trello", "Asana", "Google Meet", "Microsoft Teams", "Docker",
    "Kubernetes", "Python", "JavaScript", "API", "URL", "PDF", "CSV",
)


_SEPARATOR_CHARS = ",.;·ㆍ"


def parse_hints(raw: str | None) -> list[str]:
    """설정 문자열(``"Zoom,Slack"``)을 목록으로 바꾼다. 빈 값이면 기본 목록."""
    if raw is None or not raw.strip():
        return list(DEFAULT_HINTS)
    if raw.strip() in {"-", "none", "off", "0"}:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def build_hint(hints: list[str]) -> str | None:
    """hotwords로 쓸 문자열. 너무 길면 모델이 힌트에 끌리므로 상한을 둔다."""
    if not hints:
        return None
    text = ", ".join(hints)
    return text[:400]


def strip_leaked_hint(text: str, hints: list[str]) -> str:
    """힌트 때문에 끼어든 토큰을 걷어낸다.

    두 가지를 지운다. (1) 힌트 단어 뒤에 문장부호가 붙어 문장 흐름을 끊은 경우
    (``"회의는 Zoom.으로"`` → ``"회의는 Zoom으로"``), (2) 발화에 없던 힌트 단어가
    문장 끝에 홀로 붙은 경우(``"... 공유합니다. Google Meet."``).
    """
    if not text or not hints:
        return text
    cleaned = text
    for hint in hints:
        # "Zoom.으로" 처럼 힌트 뒤 문장부호가 문장을 끊은 경우 부호만 지운다.
        cleaned = re.sub(
            rf"({re.escape(hint)})\s*([,.;·])\s*(?=[가-힣])",
            r"\1",
            cleaned,
            flags=re.IGNORECASE,
        )
    # 문장 끝에 홀로 남은 힌트(발화에 없던 것)를 지운다.
    for hint in sorted(hints, key=len, reverse=True):
        cleaned = re.sub(
            rf"(?<=[.!?])\s*{re.escape(hint)}\s*(?=[,.]|\s*$)",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    cleaned = re.sub(r"\s+([,.!?])", r"\1", cleaned)
    # 힌트를 지운 자리에 원래 부호가 남아 마침표가 겹칠 수 있다 — 하나로 줄인다.
    cleaned = re.sub(r"([.!?])\1+", r"\1", cleaned)
    return cleaned


def latin_words(text: str) -> list[str]:
    """전사문에 남은 라틴 표기 단어(코드 스위칭 확인용)."""
    return [
        w.strip(_SEPARATOR_CHARS)
        for w in text.split()
        if w.strip(_SEPARATOR_CHARS).isascii() and any(c.isalpha() for c in w)
    ]
