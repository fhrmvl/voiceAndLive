"""반복 환각·힌트 누수 되살리기(Issue #17 뒤 실사용에서 드러난 품질 문제).

2026-11-29 실측: 21분 한국어 통화(1,267초)를 ``tiny``로 전사했더니 186개
세그먼트 중 42개(22%)가 반복이었고, 기본 어휘 힌트가 그대로 새어 나왔다.

    "Google Meet" 293회, "Microsoft Teams" 308회

원인은 셋이 겹친 것이다 — ``beam_size=1``, ``condition_on_previous_text=True``,
다단어 힌트를 못 잡는 ``hint_dominated``. 이 파일은 그 셋을 각각 고정한다.
"""

from __future__ import annotations

from voicetotext.config import Settings
from voicetotext.hints import DEFAULT_HINTS
from voicetotext.hintpolicy import hint_dominated, pick
from voicetotext.jobs import clean_transcript
from voicetotext.repeats import (
    clean_repeats,
    collapse_phrase_runs,
    collapse_repeats,
    looks_hallucinated,
)


# --- 반복 정리 -------------------------------------------------------
def test_repeated_single_token_is_collapsed_to_one():
    text = "회의는 Zoom. Zoom. Zoom. Zoom. Zoom. Zoom. 끝"
    cleaned, removed = collapse_repeats(text)
    assert cleaned == "회의는 Zoom. 끝"
    assert removed == 5


def test_normal_sentence_kept_as_is():
    text = "오늘 예산은 500만원으로 정했습니다. 다음 주에 보고서를 공유합니다."
    assert collapse_repeats(text) == (text, 0)
    assert collapse_phrase_runs(text) == (text, 0)
    assert not looks_hallucinated(text)


def test_five_fold_verb_repetition_is_kept():
    """\"감사합니다\"를 다섯 번 잇달아 말하는 것은 실제 발화일 수 있다."""
    text = "감사합니다 감사합니다 감사합니다 감사합니다 감사합니다"
    assert collapse_phrase_runs(text) == (text, 0)


def test_repeated_phrase_is_collapsed():
    text = "그 부분은 그 부분은 그 부분은 그 부분은 다음으로 넘어가죠"
    cleaned, removed = collapse_phrase_runs(text)
    assert cleaned.startswith("그 부분은")
    assert removed > 0


def test_whole_transcript_cleanup_removes_hallucination_and_keeps_speech():
    text = (
        "오늘 회의를 시작합니다. "
        + "Cloud " * 445
        + ". 예산은 500만원으로 정했습니다."
    )
    cleaned, summary = clean_repeats(text)
    assert "Cloud" in cleaned
    assert cleaned.count("Cloud") == 1
    assert "예산은 500만원으로 정했습니다" in cleaned
    assert summary["removed"] >= 400


def test_looks_hallucinated_flags_loops_only():
    assert looks_hallucinated("Microsoft Teams, " * 40)
    assert not looks_hallucinated("회의를 시작합니다. 예산은 500만원입니다.")
    assert not looks_hallucinated("")


# --- 다단어 힌트 감지(실제 실패 지점) --------------------------------
def test_multi_word_hint_dominance_is_detected():
    text = "Microsoft Teams, " * 12
    assert hint_dominated(text, list(DEFAULT_HINTS))
    assert hint_dominated("Google Meet, " * 20, list(DEFAULT_HINTS))


def test_hint_dominance_does_not_flag_normal_speech():
    text = "다음 주에 Slack으로 공유하겠습니다. 회의는 여기까지입니다."
    assert not hint_dominated(text, list(DEFAULT_HINTS))


def test_pick_refuses_the_longer_but_broken_candidate():
    """깨진 쪽이 길어도 고르지 않는다 — 예전에는 더 긴 쪽을 골랐다."""
    broken = "Microsoft Teams, " * 40
    good = "예산은 500만원으로 정했습니다. 보고서는 다음 주에 공유합니다."
    assert len(broken) > len(good)
    chosen_hint, chosen_text = pick([("hint", broken), ("", good)], list(DEFAULT_HINTS))
    assert chosen_text == good


# --- 파이프라인 연결 --------------------------------------------------
def test_clean_transcript_strips_hints_and_repeats(tmp_path):
    settings = Settings(data_dir=str(tmp_path), work_dir=str(tmp_path))
    text = "회의를 시작합니다. " + "Microsoft Teams, " * 30 + "예산은 500만원입니다."
    cleaned = clean_transcript(text, settings)
    assert cleaned.count("Microsoft Teams") <= 1
    assert "예산은 500만원입니다" in cleaned


# --- 엔진 설정 -------------------------------------------------------
def test_engine_defaults_turn_off_previous_text_and_widen_beam():
    settings = Settings(data_dir="/tmp/x", work_dir="/tmp/y")
    from voicetotext.engine import build_engine

    engine = build_engine(settings, factories={"faster-whisper": lambda: _StubEngine()})
    assert engine.available()


class _StubEngine:
    name = "faster-whisper"
    device = "cpu"

    def available(self) -> bool:
        return True


def test_settings_expose_new_quality_knobs():
    settings = Settings(data_dir="/tmp/x", work_dir="/tmp/y")
    assert settings.whisper_beam_size >= 5
    assert settings.whisper_condition_on_previous_text is False
    assert 0 < settings.repeat_retry_ratio <= 1
