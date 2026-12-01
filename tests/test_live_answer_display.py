"""Issue #37 — 지어낸 수치 문장 제거·인용 번호 제거·경고 표시 검증.

AC-1: 근거에 없는 수치가 든 문장은 답에서 통째로 빠지고, 뺀 말이 화면에 표시된다.
AC-2: 근거 인용 번호([1] 등)는 답변 본문에 남지 않는다.
AC-3: 빈 답이 되면 "확인되는 내용이 없다"로 표시하고 음성을 만들지 않는다.
"""

from __future__ import annotations

from voicetotext.ask import (
    SentenceGate,
    clean_korean,
    drop_unsupported_sentences,
    evidence_block,
    has_foreign_script,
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


# --------------------------------------------------------------- AC (Issue #39) 중국어 혼입 정제
def test_has_foreign_script_detects_chinese():
    assert has_foreign_script("다음 주 월요일에 召开합니다.")
    assert not has_foreign_script("다음 주 월요일에 합니다.")
    assert not has_foreign_script("회의를 합니다")


def test_clean_korean_removes_mixed_in():
    # 걷어 낸 자리도 자연스러운 한국어로 남는다.
    assert clean_korean("다음 주 월요일에 召开합니다.") == "다음 주 월요일에 합니다."
    # 한국어·라틴·숫자는 그대로.
    assert clean_korean("예산은 1.2억입니다") == "예산은 1.2억입니다"


def test_drop_sentence_with_foreign_script_is_removed():
    # 섞인 문장은 정제해도 뚫린다 — 문장째 빼고, 섞인 글자를 알려 준다(AC-1·AC-2).
    answer = "회의는 다음 주에 열립니다. 회의는 召开합니다."
    kept, dropped = drop_unsupported_sentences(answer, "회의 다음 주")
    assert "召开" not in kept
    assert "회의는 다음 주에 열립니다." in kept
    assert any("开" in d for d in dropped)


def test_gate_drops_foreign_sentence_whole():
    # 스트림에서도 중국어가 섞인 문장은 뚫리지 않고 통째로 빠진다(AC-2).
    gate = SentenceGate("회의는 다음 주에 있습니다")
    out = []
    for token in ("회의는 다음 주에 있습니다. ", "회의는 召开합니다. "):
        out.extend(gate.feed(token))
    answer, dropped, _tail = gate.finish()
    assert out == ["회의는 다음 주에 있습니다."]
    assert answer == "회의는 다음 주에 있습니다."
    assert "召开" not in answer
    assert any("召开" in d for d in dropped)


# --------------------------------------------------------------- 근거 블록
def test_evidence_block_can_omit_stamps():
    evidence = [{"start": 14.0, "text": "회의는 몇 시에 시작하나요?"}]
    with_stamp = evidence_block(evidence)
    without = evidence_block(evidence, stamps=False)
    assert "(00:14)" in with_stamp
    assert "(00:14)" not in without
    assert "[1] 회의는 몇 시에 시작하나요?" in without
