"""단어 경계 보정 — VAD 발화 구간에 단어 시각을 맞춘다.

Whisper의 단어 시각은 단어 *사이의 침묵을 다음 단어 쪽에 붙인다*. 그래서 단어
start가 실제 발화보다 수백 밀리초 이르다(AC-3 실측: 360~720ms). 여기서는
오디오에서 발화 구간(VAD)을 먼저 찾고, 단어 경계를 가까운 발화 시작·끝으로
옮겨 그 오차를 없앤다. 쓰는 모델은 Silero VAD(무료·MIT) 또는 에너지 VAD뿐이라
외부 호출이 없다(AC-4).
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

SAMPLE_RATE = 16_000
BYTES_PER_SAMPLE = 2
DEFAULT_SNAP = 0.75  # 이보다 멀면 옮기지 않는다(잘못 붙이지 않기 위해)


def _read_pcm(wav_path: Path) -> bytes:
    """16비트 모노 RIFF wav에서 샘플만 뽑는다(표준 라이브러리만 사용)."""
    data = Path(wav_path).read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return b""
    offset = 12
    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        size = struct.unpack("<I", data[offset + 4 : offset + 8])[0]
        body = data[offset + 8 : offset + 8 + size]
        if chunk_id == b"data":
            return body[: len(body) - (len(body) % BYTES_PER_SAMPLE)]
        offset += 8 + size + (size % 2)
    return b""


def _rms(pcm: bytes) -> float:
    count = len(pcm) // BYTES_PER_SAMPLE
    if count == 0:
        return 0.0
    total = sum(float(value) ** 2 for (value,) in struct.iter_unpack("<h", pcm))
    return math.sqrt(total / count) / 32768.0


def _energy_intervals(pcm: bytes, sample_rate: int, threshold: float, silence_ms: int) -> list[tuple[float, float]]:
    """의존성 없는 대체 경로: 창 RMS가 임계값을 넘는 구간을 발화로 본다."""
    window = 512
    step = window * BYTES_PER_SAMPLE
    silence_windows = max(1, int(silence_ms / (window / sample_rate * 1000)))
    intervals: list[tuple[float, float]] = []
    start_index: int | None = None
    quiet = 0
    for index, offset in enumerate(range(0, len(pcm) - step + 1, step)):
        loud = _rms(pcm[offset : offset + step]) >= threshold
        if loud:
            if start_index is None:
                start_index = index
            quiet = 0
        elif start_index is not None:
            quiet += 1
            if quiet >= silence_windows:
                start = start_index * window / sample_rate
                end = (index - quiet + 1) * window / sample_rate
                intervals.append((start, end))
                start_index, quiet = None, 0
    if start_index is not None:
        intervals.append((start_index * window / sample_rate, len(pcm) / BYTES_PER_SAMPLE / sample_rate))
    return intervals


def _silero_intervals(pcm: bytes, sample_rate: int, silence_ms: int, threshold: float) -> list[tuple[float, float]]:
    from .vad import SileroVad

    vad = SileroVad(silence_ms=silence_ms, threshold=threshold)
    intervals: list[tuple[float, float]] = []
    for utterance in vad.feed(pcm):
        intervals.append((utterance.start, utterance.end))
    tail = vad.flush()
    if tail is not None:
        intervals.append((tail.start, tail.end))
    return intervals


def speech_intervals(
    wav_path: Path,
    *,
    sample_rate: int = SAMPLE_RATE,
    prefer: str = "silero",
    silence_ms: int = 200,
    threshold: float = 0.5,
) -> list[tuple[float, float]]:
    """발화 구간 목록(초). Silero가 없으면 에너지 VAD로 대신한다."""
    pcm = _read_pcm(Path(wav_path))
    if not pcm:
        return []
    if prefer != "energy":
        try:
            return _silero_intervals(pcm, sample_rate, silence_ms, threshold)
        except Exception:  # silero/torch 없음 → 에너지 경로
            pass
    intervals = _energy_intervals(pcm, sample_rate, threshold=0.01, silence_ms=silence_ms)
    return [item for item in intervals if item[1] > item[0]]


def snap_words(
    words: list[dict],
    intervals: list[tuple[float, float]],
    *,
    limit: float = DEFAULT_SNAP,
) -> list[dict]:
    """단어 시각을 발화 구간 경계로 옮긴다.

    단어와 구간을 **시간순으로만** 짝짓는다(앞 단어가 쓴 구간은 다시 쓰지 않음).
    그래야 앞 단어의 발화 시작에 뒤 단어를 붙이는 일이 없다.
    단어 시작은 그 구간의 시작으로 미루고(앞 침묵 제거), 끝은 구간 끝으로
    당긴다(뒤 침묵 제거). ``limit``(초) 밖의 경계는 그대로 둔다.
    """
    if not intervals or not words:
        return [dict(w) for w in words]

    out: list[dict] = []
    previous_end = 0.0
    pointer = 0
    for item in words:
        start = float(item["start"])
        end = float(item["end"])

        best_index, best_gap = -1, limit
        for index in range(pointer, len(intervals)):
            onset, offset = intervals[index]
            if onset > end + limit:  # 이 뒤 구간은 더 멀다
                break
            gap = abs(onset - start)
            if gap <= best_gap:
                best_index, best_gap = index, gap
        if best_index >= 0:
            onset, offset = intervals[best_index]
            if onset > start:
                start = onset
            if offset < end:
                end = max(offset, start)
            pointer = best_index + 1

        start = max(start, previous_end)
        end = max(end, start)
        previous_end = end
        out.append({**item, "start": round(start, 3), "end": round(end, 3)})
    return out


def refine_words(wav_path: Path, words: list[dict], *, sample_rate: int = SAMPLE_RATE, prefer: str = "silero") -> list[dict]:
    """구간 파일 하나의 단어 시각을 VAD 경계에 맞춘다(구간 로컬 시간축)."""
    if not words:
        return []
    intervals = speech_intervals(wav_path, sample_rate=sample_rate, prefer=prefer)
    return snap_words(words, intervals)
