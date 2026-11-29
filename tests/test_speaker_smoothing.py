"""짧은 턴의 화자 뒤바뀜(Issue #20) — 다수결 보정.

AC-1: 같은 화자의 연속 발화가 문장마다 다른 화자로 뒤바뀌지 않는다.
AC-2: 한 문장(턴) 안에서는 화자가 하나다.
"""

from __future__ import annotations

import numpy as np
import pytest

from voicetotext.diarize import (
    MERGE_BELOW_SECONDS,
    SpeakerTurn,
    _relabel,
    _speech_ranges,
    diarize_embeddings,
    smooth_turns,
)


def turn(start: float, end: float, speaker: str) -> SpeakerTurn:
    return SpeakerTurn(start, end, speaker)


# --- 다수결 보정 -----------------------------------------------------------


def test_short_turn_between_same_speakers_is_relabelled():
    """같은 긴 턴 사이에 짧은 턴이 다른 라벨로 튀면 다수결한다(AC-1)."""
    turns = [turn(0.0, 3.0, "A"), turn(3.2, 3.6, "B"), turn(3.9, 5.5, "A")]
    assert [t.speaker for t in smooth_turns(turns)] == ["A", "A", "A"]


def test_short_turn_at_real_transition_is_untouched():
    """앞·뒤 긴 턴이 다른 화자면 짧은 턴은 진짜 전환 — 건드리지 않는다."""
    turns = [turn(0.0, 3.0, "A"), turn(3.2, 3.6, "B"), turn(3.9, 5.5, "C")]
    assert [t.speaker for t in smooth_turns(turns)] == ["A", "B", "C"]


def test_short_turn_between_two_short_and_long_anchors():
    """가장 가까운 *긴* 턴을 찾는다 — 짧은 턴은 건너뛴다."""
    turns = [
        turn(0.0, 2.0, "A"),
        turn(2.3, 2.6, "B"),   # 짧은 턴 — 건너뜀
        turn(2.9, 3.2, "C"),   # 짧은 턴
        turn(3.5, 6.0, "A"),   # 긴 턴
    ]
    out = smooth_turns(turns)
    # 2.3~2.6: 앞 긴=A, 뒤 긴=A → A
    assert out[1].speaker == "A"
    # 2.9~3.2: 앞 긴=A, 뒤 긴=A → A
    assert out[2].speaker == "A"
    # 긴 턴은 절대 안 바뀐다.
    assert out[0].speaker == "A" and out[3].speaker == "A"


def test_smoothing_never_increases_speaker_count():
    turns = [
        turn(0.0, 1.0, "A"),
        turn(1.2, 1.5, "B"),
        turn(1.8, 2.1, "C"),
        turn(2.4, 3.0, "D"),
        turn(3.2, 6.0, "A"),
    ]
    out = smooth_turns(turns)
    assert len({t.speaker for t in out}) <= len({t.speaker for t in turns})


def test_all_short_turns_are_untouched():
    """긴 턴이 하나도 없으면 다수결 기준이 없다 — 그대로 둔다."""
    turns = [turn(0.0, 0.3, "A"), turn(0.5, 0.8, "B"), turn(1.0, 1.3, "A")]
    assert [t.speaker for t in smooth_turns(turns)] == ["A", "B", "A"]


def test_short_turns_at_ends():
    """첫 턴(앞에 긴 턴 없음)·끝 턴(뒤에 긴 턴 없음)은 다수결 기준이 부족하면 안 변한다."""
    turns = [turn(0.0, 0.3, "B"), turn(0.5, 3.0, "A"), turn(3.2, 3.5, "B")]
    out = smooth_turns(turns)
    assert out[0].speaker == "B"  # 앞이 없음
    assert out[2].speaker == "B"  # 뒤가 없음
    assert out[1].speaker == "A"


def test_turn_duration_is_one_speaker_across():
    """AC-2: 한 턴은 화자 하나. 보정 전후로 같다."""
    turns = [turn(0.0, 3.0, "A"), turn(3.2, 3.6, "B")]
    for t in smooth_turns(turns):
        assert isinstance(t.speaker, str) and t.speaker


# --- 라벨 재매기 -----------------------------------------------------------


def test_relabel_orders_by_first_appearance():
    out = _relabel([turn(0, 1, "z"), turn(2, 3, "a"), turn(4, 5, "z")])
    assert [t.speaker for t in out] == ["화자1", "화자2", "화자1"]


def test_relabel_single_speaker():
    out = _relabel([turn(0, 1, "x"), turn(2, 3, "x")])
    assert [t.speaker for t in out] == ["화자1", "화자1"]


# --- 전체 경로(가짜 임베더) -------------------------------------------------


def test_diarize_embeddings_smooths_short_turns(tmp_path):
    """짧은 턴이 흔들려도 보정 후 긴 턴과 같은 화자를 쓴다.

    가짜 임베더: 긴 턴(0~5, 6~9)은 화자 A, 짧은 턴(5~5.3)은 흔들림.
    보정 없으면 짧은 턴이 화자2로, 있으면 같은 화자로 붙는다.
    """
    import voicetotext.diarize as d

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"RIFF")

    # _speech_ranges을 monkeypatch: 3턴을 준다.
    ranges = [(0.0, 5.0), (5.2, 5.5), (5.8, 9.0)]

    def fake_ranges(samples, min_silence=0.35):
        return ranges

    # 임베더: A는 [1,0,0], B는 [0,1,0]
    v_a = np.array([1.0, 0.0, 0.0])
    v_b = np.array([0.0, 1.0, 0.0])
    embed_calls = []

    class Fake:
        def embed(self, samples):
            # samples 길이로 턴 구분: 0~5초=80000샘플, 5.2~5.5=4800, 5.8~9=51200
            n = len(samples)
            if n > 40000:  # 긴 턴
                embed_calls.append("long")
                return v_a / np.linalg.norm(v_a)
            else:  # 짧은 턴 — 흔들림
                embed_calls.append("short")
                return v_b / np.linalg.norm(v_b)

    monkey = pytest.MonkeyPatch()
    monkey.setattr(d, "read_pcm", lambda path: np.zeros(160000, dtype=np.float32))
    monkey.setattr(d, "_speech_ranges", fake_ranges)
    monkey.setattr(d, "estimate_speakers", lambda distance, **kw: 2)
    result = d.diarize_embeddings(audio, embedder=Fake())
    monkey.undo()

    speakers = [t.speaker for t in result.turns]
    # 보정 없이: A(0~5), B(5.2~5.5), A(5.8~9) → 화자1, 화자2, 화자1
    # 보정 후: A, A, A → 화자1, 화자1, 화자1
    assert speakers == ["화자1", "화자1", "화자1"], speakers
    assert result.speakers == 1


def test_diarize_embeddings_keeps_real_transitions(tmp_path):
    """긴 턴 A, 짧은 턴 B, 긴 턴 C: B는 진짜 전환 → 보정되지 않는다."""
    import voicetotext.diarize as d

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"RIFF")
    ranges = [(0.0, 5.0), (5.2, 5.5), (5.8, 9.0)]

    v_a = np.array([1.0, 0.0, 0.0])
    v_b = np.array([0.0, 1.0, 0.0])
    v_c = np.array([0.0, 0.0, 1.0])

    class Fake:
        def embed(self, samples):
            n = len(samples)
            if n > 40000:  # 긴 턴 — A(0~5) 또는 C(5.8~9)
                # 시작 위치로 구분: samples가 0~5 or 5.8~9
                # read_pcm이 9초를 주므로 시작을 알 수 없다. 대신 호출 순서로.
                self.calls = getattr(self, "calls", 0) + 1
                return (v_a if self.calls == 1 else v_c) / 1.0
            else:
                return v_b / 1.0

    monkey = pytest.MonkeyPatch()
    monkey.setattr(d, "read_pcm", lambda path: np.zeros(144000, dtype=np.float32))
    monkey.setattr(d, "_speech_ranges", lambda s, min_silence=0.35: ranges)
    monkey.setattr(d, "estimate_speakers", lambda distance, **kw: 3)
    result = d.diarize_embeddings(audio, embedder=Fake())
    monkey.undo()

    speakers = [t.speaker for t in result.turns]
    # A, B, C → 화자1, 화자2, 화자3 (보정 안 됨)
    assert speakers == ["화자1", "화자2", "화자3"], speakers
    assert result.speakers == 3


# --- 임계값 -----------------------------------------------------------


def test_merge_threshold_is_1s():
    assert MERGE_BELOW_SECONDS == 1.0
