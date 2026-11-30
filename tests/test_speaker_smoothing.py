"""짧은 턴의 화자 뒤바뀜(Issue #20) — 다수결 보정.

AC-1: 같은 화자의 연속 발화가 문장마다 다른 화자로 뒤바뀌지 않는다.
AC-2: 한 문장(턴) 안에서는 화자가 하나다.
"""

from __future__ import annotations

import numpy as np
import pytest

import voicetotext.diarize as diarize
from voicetotext.diarize import (
    MERGE_BELOW_SECONDS,
    SpeakerTurn,
    _relabel,
    _speech_ranges,
    diarize_embeddings,
    fix_flip_flops,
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


# --- Issue #25: 인접 긴 턴이 없는 flip-flop --------------------------


def test_flip_flop_fixed_when_embedding_disagrees():
    """라벨 우연 — x의 라벨이 되돌아오지만 임베딩이 멀면 고친다(실측 케이스).

    통화 도입부 실측: B "네, 여보세요." / A "네," / B "네, 네." / B "점심 먹었냐?"
    — B의 후반 턴이 A 블립과 같은 라벨("2")로 군집됐지만(라벨 우연), 임베딩은
    다르다. 임베딩이 멀면 블립이 실제로는 돌아오지 않은 것이므로 이웃(B)으로.
    """
    turns = [
        SpeakerTurn(0.62, 1.18, "1"),   # A "여보세요."
        SpeakerTurn(3.84, 4.22, "2"),   # B "네, 여보세요."
        SpeakerTurn(6.16, 6.42, "1"),   # A "네,"  <- 블립
        SpeakerTurn(6.86, 7.26, "2"),   # B "네, 네."  (라벨은 같은 "2")
        SpeakerTurn(8.58, 9.16, "2"),   # B "점심 먹었냐?"
    ]
    dist = np.full((5, 5), 0.6)
    np.fill_diagonal(dist, 0.0)
    fixed = fix_flip_flops(turns, dist)
    assert [t.speaker for t in fixed] == ["1", "2", "2", "2", "2"]


def test_flip_flop_conservative_without_embedding():
    """임베딩 없으면(단위 테스트) 라벨이 되돌아오는 x는 보수적으로 유지한다."""
    turns = [
        SpeakerTurn(0.62, 1.18, "1"),
        SpeakerTurn(3.84, 4.22, "2"),
        SpeakerTurn(6.16, 6.42, "1"),
        SpeakerTurn(6.86, 7.26, "2"),
        SpeakerTurn(8.58, 9.16, "2"),
    ]
    assert [t.speaker for t in fix_flip_flops(turns)] == ["1", "2", "1", "2", "2"]


def test_flip_flop_isolated_fixed_structurally():
    """x가 돌아오지 않고 이웃이 이어지면 임베딩 없이도 고친다(B-B-A-B-B)."""
    turns = [
        SpeakerTurn(0.0, 0.4, "1"),
        SpeakerTurn(0.6, 0.9, "1"),
        SpeakerTurn(1.1, 1.4, "2"),    # <- 고립 블립
        SpeakerTurn(1.6, 2.0, "1"),
        SpeakerTurn(2.2, 2.6, "1"),
    ]
    assert [t.speaker for t in fix_flip_flops(turns)] == ["1", "1", "1", "1", "1"]


def test_flip_flop_keeps_genuine_alternation():
    """임베딩이 가까우면 A-B-A-B 교대 유지(진짜 발화)."""
    turns = [
        SpeakerTurn(0.0, 0.4, "1"),
        SpeakerTurn(0.6, 0.9, "2"),
        SpeakerTurn(1.1, 1.5, "1"),
        SpeakerTurn(1.7, 2.1, "2"),
    ]
    dist = np.full((4, 4), 0.6)
    np.fill_diagonal(dist, 0.0)
    dist[1, 3] = dist[3, 1] = 0.2  # B는 B와 가까움
    dist[2, 0] = dist[0, 2] = 0.2  # A는 A와 가까움
    assert [t.speaker for t in fix_flip_flops(turns, dist)] == ["1", "2", "1", "2"]


def test_flip_flop_window_rejects_far_anchors():
    """같은 화자가 2초 밖이면 이웃이 아니다 — 고치지 않는다."""
    turns = [
        SpeakerTurn(0.0, 0.5, "1"),
        SpeakerTurn(2.5, 3.0, "2"),     # gap 2.5초 → 2초 창을 넘어
        SpeakerTurn(5.0, 5.5, "1"),
    ]
    fixed = fix_flip_flops(turns)
    assert [t.speaker for t in fixed] == ["1", "2", "1"]


def test_fix_flip_flops_keeps_real_transitions():
    """진짜 전환(…A x B…)은 건드리지 않는다."""
    turns = [
        SpeakerTurn(0.0, 1.0, "1"),
        SpeakerTurn(1.2, 1.5, "2"),
        SpeakerTurn(1.7, 2.7, "2"),
        SpeakerTurn(2.9, 3.9, "3"),
    ]
    fixed = fix_flip_flops(turns)
    assert [t.speaker for t in fixed] == ["1", "2", "2", "3"]



def test_diarize_pipeline_wires_fix_flip_flops(monkeypatch):
    """diarize_embeddings가 fix_flip_flops를 실제로 거치는지(배선 회귀)."""
    import voicetotext.diarize as d

    seen = []
    real = d.fix_flip_flops

    def spy(turns, distance=None):
        seen.append(list(turns))
        return real(turns, distance)

    monkeypatch.setattr(d, "fix_flip_flops", spy)
    turns = [
        SpeakerTurn(0.0, 0.5, "1"),
        SpeakerTurn(0.7, 0.9, "2"),
        SpeakerTurn(1.1, 1.4, "0"),
        SpeakerTurn(1.6, 1.8, "2"),
        SpeakerTurn(2.0, 2.2, "2"),
    ]
    ranges = [(t.start, t.end) for t in turns]
    import numpy as np

    vecs = np.eye(5)  # 서로 다른 임베딩 → 거리는 0~2, 군집 수 5
    monkeypatch.setattr(d, "read_pcm", lambda wav: np.zeros(5 * 16000, dtype=np.float32))
    monkeypatch.setattr(d, "_speech_ranges", lambda s: ranges)
    monkeypatch.setattr(d.EcapaEmbedder, "embed", lambda self, x: vecs[0])
    # 임베딩이 동일하면 estimate_speakers=1이라 flip-flop이 사라질 수 있으니
    # num_speakers=2로 강제.
    from pathlib import Path

    result = d.diarize_embeddings(Path("unused.wav"), num_speakers=2)
    assert seen, "fix_flip_flops가 파이프라인에서 호출되지 않았다"
    # 동일한 5개 턴에 num_speakers=2면 군집 2개 — 라벨이 섞일 수 있으니
    # 결과 구조만 확인(2개 이하 화자, 턴 수 유지).
    assert len(result.turns) == len(ranges)
    assert result.speakers <= 2
