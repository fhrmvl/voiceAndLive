"""화자 구분(Issue #6) — 세그먼트 묶기, 화자 배정, 라벨 이름 변경.

AC-1(두 화자 분리), AC-2(화자 수 지정), AC-3(라벨 이름 변경·유지),
AC-4(무료·로컬 기본 경로)를 회귀 검사한다. 실제 정확도는 docs/verification-issue-6.md.
"""

from __future__ import annotations

import numpy as np
import pytest

from voicetotext.diarize import (
    DiarizationUnavailable,
    DiarizationResult,
    SpeakerTurn,
    agglomerative,
    assign_speakers,
    diarize,
    estimate_speakers,
    label_names,
)
from voicetotext.segments import build_segments, segments_as_text


def words(*items):
    """(시작, 끝, 단어) 목록을 단어 dict로."""
    return [{"word": w, "start": s, "end": e} for s, e, w in items]


# --- 세그먼트 묶기 ---------------------------------------------------------


def test_segments_split_on_long_pause():
    """0.6초 넘는 침묵은 발화 경계다 — 화자 라벨은 문장 단위로 붙는다."""
    data = words(
        (0.0, 0.4, "안녕하세요"),
        (0.4, 0.9, "반갑습니다"),
        (2.0, 2.4, "두번째"),      # 1.1초 침묵
        (2.4, 2.8, "발화입니다"),
    )
    segments = build_segments(data)
    assert len(segments) == 2
    assert segments[0]["text"] == "안녕하세요 반갑습니다"
    assert segments[0]["start"] == 0.0 and segments[0]["end"] == 0.9
    assert segments[1]["text"] == "두번째 발화입니다"


def test_segments_capped_by_max_length():
    """쉬지 않고 이어지는 발화는 최대 길이에서 끊는다."""
    data = words(*[(i * 3.0, i * 3.0 + 2.9, f"w{i}") for i in range(20)])
    segments = build_segments(data)
    assert len(segments) > 1
    for segment in segments:
        assert segment["end"] - segment["start"] <= 30.5


def test_segments_keep_word_ids_for_pause_split():
    """단어 id는 원래 목록의 위치를 가리킨다(나중에 라벨을 옮길 때 쓴다)."""
    data = words((0.0, 0.4, "a"), (2.0, 2.4, "b"))
    segments = build_segments(data)
    assert [s["word_ids"] for s in segments] == [[0], [1]]


def test_empty_words_make_no_segments():
    assert build_segments([]) == []


# --- 화자 배정 -------------------------------------------------------------


def test_assign_speakers_uses_overlap_not_center():
    """겹치는 시간이 가장 긴 화자를 고른다(중심점만 보면 틀리는 경우)."""
    segments = [{"start": 0.0, "end": 4.0, "text": "긴 발화", "word_ids": [0, 1]}]
    turns = [SpeakerTurn(0.0, 1.0, "화자1"), SpeakerTurn(1.0, 3.95, "화자2")]
    assign_speakers(segments, turns)
    assert segments[0]["speaker"] == "화자2"


def test_assign_speakers_leaves_unmatched_empty():
    """겹치는 구간이 전혀 없으면 화자를 비워 둔다(추측해서 붙이지 않는다)."""
    segments = [{"start": 10.0, "end": 12.0, "text": "나중", "word_ids": []}]
    assign_speakers(segments, [SpeakerTurn(0.0, 1.0, "화자1")])
    # 너무 멀면 화자를 붙이지 않는다(빈 값 = 미배정).
    assert not segments[0].get("speaker")


def test_labels_are_ordered_and_stable():
    assert label_names(3) == ["화자1", "화자2", "화자3"]
    assert label_names(0) == []


# --- 읽기용 텍스트 ---------------------------------------------------------


def test_readable_text_uses_labels():
    segments = [
        {"speaker": "화자1", "text": "안녕하세요", "start": 0.0, "end": 1.0},
        {"speaker": "화자2", "text": "네", "start": 1.0, "end": 2.0},
        {"speaker": None, "text": "음", "start": 2.0, "end": 2.5},
    ]
    text = segments_as_text(segments, {"화자1": "김민수"})
    assert text == "김민수: 안녕하세요\n화자2: 네\n음"


# --- 군집·화자 수 ----------------------------------------------------------


def test_agglomerative_separates_two_clusters():
    """가까운 둘, 먼 둘 — 2로 묶으면 정확히 갈린다."""
    distance = np.array(
        [
            [0.0, 0.1, 0.9, 0.9],
            [0.1, 0.0, 0.9, 0.9],
            [0.9, 0.9, 0.0, 0.1],
            [0.9, 0.9, 0.1, 0.0],
        ]
    )
    labels = agglomerative(distance, 2)
    assert labels[0] == labels[1]
    assert labels[2] == labels[3]
    assert labels[0] != labels[2]


def test_estimate_speakers_finds_two_for_two_clusters():
    distance = np.array(
        [
            [0.0, 0.1, 0.9, 0.9],
            [0.1, 0.0, 0.9, 0.9],
            [0.9, 0.9, 0.0, 0.1],
            [0.9, 0.9, 0.1, 0.0],
        ]
    )
    assert estimate_speakers(distance, max_speakers=4) == 2


def test_estimate_speakers_keeps_one_for_uniform_audio():
    """한 화자뿐인 오디오를 억지로 나누지 않는다."""
    distance = np.full((3, 3), 0.5)
    np.fill_diagonal(distance, 0.0)
    assert estimate_speakers(distance, max_speakers=4) == 1


# --- 경로 선택 -------------------------------------------------------------


def test_unknown_method_is_rejected(tmp_path):
    with pytest.raises(DiarizationUnavailable):
        diarize(tmp_path / "a.wav", method="magic")


def test_pyannote_without_token_falls_back_to_free_path(monkeypatch, tmp_path):
    """토큰이 없으면 실패로 끝내지 않고 무료 경로로 내려가며 사유를 남긴다."""
    import voicetotext.diarize as module

    monkeypatch.setattr(
        module,
        "diarize_embeddings",
        lambda path, count=None: DiarizationResult(
            [SpeakerTurn(0.0, 1.0, "화자1")], "embedding", 1
        ),
    )
    result = diarize(tmp_path / "a.wav", method="pyannote", token=None)
    assert result.method == "embedding"
    assert "토큰" in result.note


def test_default_method_needs_no_token(monkeypatch, tmp_path):
    """기본 경로는 토큰 없이 돈다(AC-4) — 임베딩 계산만 대체한다."""
    import voicetotext.diarize as module

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"RIFF")

    called = {}

    def fake_embeddings(path, num_speakers=None):
        called["token"] = None
        return DiarizationResult(
            turns=[SpeakerTurn(0.0, 1.0, "화자1")], speakers=1, method="embedding"
        )

    monkeypatch.setattr(module, "diarize_embeddings", fake_embeddings)
    result = diarize(audio, method="embedding", token=None)
    assert result.method == "embedding"
    assert called["token"] is None
