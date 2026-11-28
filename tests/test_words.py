"""단어 타임스탬프(Issue #7) — 자료 구조·검사·경계 보정.

AC-1(키 세 개), AC-2(시간순·비중복), AC-3(발화 경계 보정), AC-4(무료·로컬)을
가짜 오디오로 회귀 검사한다. 실제 엔진 정확도는 /tmp/ac3.py 실측으로 확인한다.
"""

from __future__ import annotations

import math
import struct
import subprocess
from pathlib import Path

import pytest

from voicetotext.alignment import snap_words, speech_intervals
from voicetotext.words import (
    Word,
    WordTimelineError,
    as_dicts,
    clamp_words,
    from_dicts,
    shift,
    shift_words,
    to_text,
    validate_words,
    violations,
)


def test_word_as_dict_has_three_required_keys():
    """AC-1: word·start·end가 모두 있고 초 단위 소수로 나온다."""
    data = Word("안녕", 0.1254, 0.6231).as_dict()
    assert set(data) == {"word", "start", "end"}
    assert data == {"word": "안녕", "start": 0.125, "end": 0.623}


def test_confidence_is_optional():
    assert "confidence" not in Word("a", 0.0, 0.1).as_dict()
    assert Word("a", 0.0, 0.1, 0.87).as_dict()["confidence"] == 0.87


def test_validate_accepts_in_order_words():
    words = [Word("a", 0.0, 0.2), Word("b", 0.2, 0.5)]
    assert validate_words(words) == words


@pytest.mark.parametrize(
    "second",
    [
        Word("b", 0.1, 0.4),  # 앞 단어와 겹친다
        Word("b", 0.3, 0.2),  # 끝이 시작보다 이르다
        Word("b", -0.1, 0.2),  # 음수
        Word("   ", 0.3, 0.4),  # 빈 단어
    ],
)
def test_validate_rejects_bad_timeline(second):
    with pytest.raises(WordTimelineError):
        validate_words([Word("a", 0.0, 0.2), second])


def test_violations_counts_and_accepts_dicts():
    """AC-2: 위반 건수 세기 — Word와 dict 모두 받는다."""
    words = [
        {"word": "a", "start": 0.0, "end": 0.5},
        {"word": "b", "start": 0.4, "end": 0.8},  # 겹침
        {"word": " ", "start": 0.9, "end": 0.9},  # 빈 단어
    ]
    assert violations(words) == {"words": 3, "out_of_order": 1, "missing": 1}
    assert violations([Word("a", 0.0, 0.2)]) == {"words": 1, "out_of_order": 0, "missing": 0}


def test_shift_moves_timeline_by_chunk_offset():
    """AC-2: 구간으로 잘라 전사한 결과를 파일 전체 시간축으로 옮긴다."""
    words = shift([Word("a", 0.0, 0.3)], 120.0)
    assert (words[0].start, words[0].end) == (120.0, 120.3)
    assert shift_words([{"word": "a", "start": 0.0, "end": 0.3}], 60.0) == [
        {"word": "a", "start": 60.0, "end": 60.3}
    ]


def test_clamp_cuts_beyond_file_and_fixes_overlap():
    words = [
        {"word": "a", "start": 0.0, "end": 0.7},
        {"word": "b", "start": 0.5, "end": 9.0},  # 겹침 + 파일 길이 초과
    ]
    out = clamp_words(words, duration=1.0)
    assert [w["start"] for w in out] == [0.0, 0.7]
    assert out[-1]["end"] == 1.0
    assert violations(out)["out_of_order"] == 0


def test_clamp_drops_empty_words():
    assert clamp_words([{"word": "  ", "start": 0.0, "end": 0.1}], 1.0) == []


def test_dict_roundtrip_and_text():
    words = [Word("가", 0.0, 0.2), Word("나", 0.2, 0.4)]
    assert from_dicts(as_dicts(words)) == words
    assert to_text(words) == "가 나"


def _write_speech_silence_speech(path: Path) -> Path:
    """0.5초 발화 + 1초 무음 + 0.5초 발화 wav(16k 모노)를 만든다."""
    rate = 16_000
    loud = b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * 220 * i / rate))) for i in range(rate // 2))
    quiet = b"\x00\x00" * rate
    payload = loud + quiet + loud
    header = b"RIFF" + struct.pack("<I", 36 + len(payload)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    header += b"data" + struct.pack("<I", len(payload))
    path.write_bytes(header + payload)
    return path


def test_speech_intervals_split_on_silence(tmp_path):
    """AC-4: 무료 VAD(Silero, 없으면 에너지)만으로 발화 구간을 찾는다."""
    wav = _write_speech_silence_speech(tmp_path / "two.wav")
    intervals = speech_intervals(wav, prefer="energy", silence_ms=200, threshold=0.01)
    assert len(intervals) == 2, intervals
    first, second = intervals
    assert first[1] <= 0.6 and second[0] >= 1.3


def test_snap_words_moves_onset_to_speech_start():
    """AC-3: Whisper가 앞 침묵을 단어에 붙인 경우 실제 발화 시작으로 민다."""
    words = [{"word": "quick", "start": 0.60, "end": 1.05}, {"word": "brown", "start": 1.05, "end": 1.5}]
    intervals = [(0.78, 1.17), (1.57, 2.03)]
    out = snap_words(words, intervals, limit=0.75)
    assert out[0]["start"] == 0.78
    assert out[1]["start"] == 1.57


def test_snap_words_uses_each_interval_once():
    """앞 단어의 구간을 뒤 단어가 다시 쓰지 않는다(순서 보존 짝짓기)."""
    words = [
        {"word": "a", "start": 0.00, "end": 0.40},
        {"word": "b", "start": 0.40, "end": 0.78},  # 실제로는 두번째 발화
    ]
    intervals = [(0.0, 0.38), (0.78, 1.20)]
    out = snap_words(words, intervals, limit=0.75)
    assert out[1]["start"] == 0.78


def test_snap_words_leaves_far_boundaries_alone():
    words = [{"word": "a", "start": 0.0, "end": 3.0}]
    assert snap_words(words, [(5.0, 6.0)], limit=0.75) == [{"word": "a", "start": 0.0, "end": 3.0}]


def test_snap_words_keeps_order_and_no_overlap():
    words = [
        {"word": "a", "start": 0.2, "end": 1.0},
        {"word": "b", "start": 0.9, "end": 1.2},
    ]
    out = snap_words(words, [(0.0, 0.5), (1.1, 1.4)], limit=0.75)
    assert violations(out)["out_of_order"] == 0


@pytest.mark.skipif(
    __import__("shutil").which("ffmpeg") is None,
    reason="ffmpeg 없음",
)
def test_aligned_word_positions_match_known_gaps(tmp_path):
    """실제 오디오: 단어 사이 0.6초 무음을 넣고 시작 시각이 무음 뒤로 밀렸는지 본다.

    합성한 파일에서 발화 시작 지점은 정확히 알고 있으므로, 보정 결과가 그 지점
    근처(±300ms)에 있는지 확인한다(AC-3).
    """
    from voicetotext.alignment import refine_words

    rate = 16_000
    tone = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=300:duration=0.4",
         "-ar", str(rate), "-ac", "1", "-f", "s16le", "-"],
        capture_output=True, check=True,
    ).stdout
    gap = b"\x00\x00" * int(rate * 0.6)
    payload = tone + gap + tone
    path = tmp_path / "two.wav"
    header = b"RIFF" + struct.pack("<I", 36 + len(payload)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    header += b"data" + struct.pack("<I", len(payload))
    path.write_bytes(header + payload)

    # Whisper처럼 앞 침묵을 단어에 붙인 시각을 흉내 낸다.
    words = [
        {"word": "one", "start": 0.0, "end": 0.6},
        {"word": "two", "start": 0.6, "end": 1.1},
    ]
    out = refine_words(path, words, prefer="energy")
    assert abs(out[1]["start"] - 1.0) <= 0.3, out
    assert violations(out)["out_of_order"] == 0
