"""질문 게이트(Issue #47) — 자유대화에서 질문 형식인지 구분하는 규칙.

모델이 아니라 **규칙**이 판별한다. 옆 사람이 "아 맞다"라고 말하면 그 발화가
자동 질문 문장이 되어서는 안 되고, "경제 뉴스 알려줘"처럼 말은 해야 한다.

게이트는 **거르는 방향**이 아니라 **통과하는 방향**의 증거를 본다.
- 물음 말(~해?, ~어?, ~인가요, ~누구, ~어디, ~왜, ~어떻게, ~몇…)
- 요청 말(~해줘, ~알려줘, ~봐, ~어때, ~얼마…)
- 데이터 질문(시세·날씨·뉴스·환율: websearch·market·news의 질문 판별이 통하는 말)

그 외에는 자동 질문이 되지 않는다(거부 기본).
"""

from __future__ import annotations

import pytest

from voicetotext.ask_gate import is_likely_question


# ---------------------------------------------------------------- 통과(AC-2, AC-3)


@pytest.mark.parametrize(
    "text",
    [
        "오늘 날씨 어때?",
        "나스닥 어때",
        "삼성전자 주가",
        "달러 환율 얼마야",
        "경제 뉴스 알려줘",
        "미국 뉴스 알려줘",
        "오늘 뭐 먹을까?",
        "회의 언제 시작해?",
        "이거 몇 시까지야",
        "내일 비 와?",
        "왜 이렇게 오래 걸려",
        "어디서 사?",
        "누가 담당이야",
        "어떻게 하는 거야",
    ],
)
def test_question_forms_pass(text: str):
    assert is_likely_question(text)


def test_plain_requests_pass():
    """말끝이 물음 마디가 아니라도 요청이면 통과한다.

    "환율 알려줘"처럼 ~아/어? 없이도 사람이 말한 것은 질문이다.
    """
    assert is_likely_question("환율 알려줘")
    assert is_likely_question("뉴스 좀 봐")
    assert is_likely_question("삼성전자 주가 알려줘")


# ----------------------------------------------------------------- 거부가 기본(AC-1)


@pytest.mark.parametrize(
    "text",
    [
        "아 맞다",
        "회의를 시작합니다",
        "네",
        "그건 나중에",
        "알겠어",
        "내일 다시 보자",
    ],
)
def test_non_questions_dont_pass(text: str):
    assert not is_likely_question(text)


def test_interjection_plus_sentence_is_blocked():
    """'아 맞다'처럼 감탄사+문장이어도 어미 통로가 막는다.

    어미 목록에 "아"를 넣으면 "…아"로 끝나는 이 말들이 질문으로 걸린다.
    이것이 이번 수정의 핵심: 옆 사람이 한 "아 맞다"가 질문 문장이 되지 않는다.
    """
    assert not is_likely_question("아 맞다")
    # "아니"도 "아"로 끝나지만(어미 목록에 "아" 없음) 질문이 아니다.
    assert not is_likely_question("아니")


def test_empty_and_whitespace_dont_pass():
    assert not is_likely_question("")
    assert not is_likely_question("   ")


def test_short_non_question_does_not_pass():
    """한두 글자만 있는 발화(옆 사람 말)는 통과하지 않는다."""
    assert not is_likely_question("응")
    assert not is_likely_question("나")
