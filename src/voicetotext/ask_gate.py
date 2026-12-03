"""질문 게이트(Issue #47) — 자유대화에서 질문 형식의 발화만 질문으로 만든다.

라이브 경로에는 화자 분리가 없다. VAD는 "소리가 났는가"만 보므로 옆 사람이
"아 맞다"라고 말해도 발화가 되어 지금까지는 그 전사가 곧 질문이었다. 그 발화가
자동 질문이 되기 전에 **규칙으로** "질문 형식이 있는가"를 본다.

모델로 판별하지 않는다. 7b에게 맡기면 잡음 문장 앞에서 흔들려서(오늘 중국어로
답했던 그 7b) 게이트 자체가 답보에 걸린다.

형식이 없어도 #44의 직접 답(시세·뉴스·날씨)이 갈 수 있는 발화 — "삼성전자
주가", "달러 환율" — 는 질문으로 여긴다.
"""

from __future__ import annotations

import re

from .market import is_fx_question, is_stock_question
from .news import is_news_question
from .websearch import is_weather_question

# 의문어 — 하나가라도 있으면 질문이다.
_QUESTION_WORDS = (
    "뭐",
    "뭔",
    "무엇",
    "누구",
    "언제",
    "왜",
    "어느",
    "어디",
    "어떻게",
    "얼마",
    "얼마나",
    "몇 시",
)

# 요청 형식 — "알려줘·해줘"는 비록 "~해?"가 아니어도 어시스턴트에게 하는 말이다.
_REQUEST_WORDS = (
    "알려",
    "해줘",
    "틀어",
    "보여",
    "켜줘",
    "꺼줘",
    "불러",
    "재생",
    "확인해",
)

# 의문 어미 — "시작해", "맞아?", "어때". 발화 **끝**만 본다.
# "아"·"어"는 쓰지 않는다 — "아 맞다"가 끝에 걸려 옆 사람 말이 질문이 된다.
# (물음 마디(뭐·누구…)와 요청(알려줘)은 별개의 통로가 있다.)
_ENDINGS = re.compile(r"[가-힣](요|죠|냐|야)$")

# 어미(요·죠·냐·야)에 안 걸리는 두 글자 물음은 **전체**로 본다.
# 어미 목록에 "어"를 넣으면 "아 맞다"가 끝에 걸리기 때문이다.
_QUESTION_PHRASES = ("어때",)


def is_likely_question(text: str) -> bool:
    """질문인가(규칙 기반, 모델을 쓰지 않는다).

    형식이 없어도 시세·뉴스·날씨처럼 직접 답이 갈 수 있으면 질문이다.
    """
    text = (text or "").strip()
    if not text:
        return False
    if any(
        predicate(text)
        for predicate in (
            is_weather_question,
            is_fx_question,
            is_stock_question,
            is_news_question,
        )
    ):
        return True
    if any(word in text for word in _QUESTION_WORDS):
        return True
    if any(word in text for word in _REQUEST_WORDS):
        return True
    if text in _QUESTION_PHRASES:
        return True
    # 어미로는 **한 글자** 발화가 안 통한다 — "나"가 어미 앞에 걸리는 모양이
    # 되어도 안 되기 때문이다.
    return len(text) >= 2 and bool(_ENDINGS.search(text))


__all__ = ["is_likely_question"]
