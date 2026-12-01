"""Issue #37 — 지어낸 수치 문장 제거·인용 번호 제거·경고 표시 검증.

AC-1: 근거에 없는 수치가 든 문장은 답에서 통째로 빠지고, 뺀 말이 화면에 표시된다.
AC-2: 근거 인용 번호([1] 등)는 답변 본문에 남지 않는다.
AC-3: 빈 답이 되면 "확인되는 내용이 없다"로 표시하고 음성을 만들지 않는다.
"""

from __future__ import annotations

from voicetotext.ask import (
    SentenceGate,
    drop_unsupported_sentences,
    evidence_block,
    strip_citations,
)

SOURCE = "회의는 몇 시에 시작하나요? 예산은 1.2억으로 정했죠?"


# --------------------------------------------------------------- AC-2
def test_strip_citations_removes_leading_numbers():
    assert strip_citations("[1] 회의는 10시에 시작합니다.") == "회의는 10시에 시작합니다."
    assert strip_citations("[12] 예산은 100만 원입니다.") == "예산은 100만 원입니다."


def test_strip_citations_keeps_plain_numbers():
    # 문장 속 수치는 인용 번호가 아니다 — 건드리지 않는다.
    assert strip_citations("예산은 100만 원입니다.") == "예산은 100만 원입니다."


def test_strip_citations_removes_time_markers():
    assert strip_citations("(00:12) 회의를 시작합니다.") == "회의를 시작합니다."


def test_strip_citations_handles_empty():
    assert strip_citations("") == ""
    assert strip_citations("   ") == ""


# --------------------------------------------------------------- AC-1
def test_drop_unsupported_sentences_keeps_supported_ones():
    answer = "예산은 1.2억입니다. 다음 분기는 5억으로 늘립니다."
    kept, dropped = drop_unsupported_sentences(answer, SOURCE)
    assert kept == "예산은 1.2억입니다."
    assert "5" in dropped


def test_drop_unsupported_sentences_all_bad_gives_empty():
    kept, dropped = drop_unsupported_sentences("회의는 14시에 시작합니다. 예산은 100만 달러입니다.", SOURCE)
    assert kept == ""
    assert dropped  # 뺀 말을 알려 준다


def test_drop_unsupported_sentences_leaves_clean_answer():
    answer = "아직 회의에서 정해지지 않았습니다."
    kept, dropped = drop_unsupported_sentences(answer, SOURCE)
    assert kept == answer
    assert dropped == []


# --------------------------------------------------------------- SentenceGate
def test_gate_streams_only_checked_sentences():
    gate = SentenceGate(SOURCE)
    out: list[str] = []
    for token in ("예산은 1.2억입니다. ", "다음 분기는 5억으로 ", "늘립니다. "):
        out.extend(gate.feed(token))
    answer, dropped, tail = gate.finish()
    assert out == ["예산은 1.2억입니다."]  # 지어낸 문장은 흘러나오지 않는다
    assert answer == "예산은 1.2억입니다."
    assert "5" in dropped
    assert tail == []


def test_gate_withholds_until_sentence_ends():
    gate = SentenceGate(SOURCE)
    assert gate.feed("예산은") == []  # 문장이 끝나기 전에는 내보내지 않는다
    assert gate.feed(" 1.2억입니다") == []  # 마침표만으로는 아직 끝으로 보지 않는다
    assert gate.feed(". ") == ["예산은 1.2억입니다."]


def test_gate_finish_flushes_last_sentence():
    gate = SentenceGate(SOURCE)
    gate.feed("예산은 1.2억입니다")  # 마침표 없이 끝남
    answer, _dropped, tail = gate.finish()
    assert answer == "예산은 1.2억입니다"
    assert tail == ["예산은 1.2억입니다"]


def test_gate_strips_citations_from_sentences():
    gate = SentenceGate(SOURCE)
    out = gate.feed("[1] 예산은 1.2억입니다. ")
    assert out == ["예산은 1.2억입니다."]


# --------------------------------------------------------------- 근거 블록
def test_evidence_block_can_omit_stamps():
    evidence = [{"start": 14.0, "text": "회의는 몇 시에 시작하나요?"}]
    with_stamp = evidence_block(evidence)
    without = evidence_block(evidence, stamps=False)
    assert "(00:14)" in with_stamp
    assert "(00:14)" not in without
    assert "[1] 회의는 몇 시에 시작하나요?" in without
