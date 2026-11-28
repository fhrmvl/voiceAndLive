"""파형 요약 — 편집 화면이 그릴 봉우리를 만든다(Issue #10).

화면에 오디오 전체를 그리려면 수만 개 샘플이 아니라 화면 폭만큼의 봉우리만 있으면
된다. 구간(bucket)마다 가장 큰 진폭 하나를 골라 0.0~1.0로 정규화한다.

16kHz 모노 PCM16 wav만 다룬다 — 전사 파이프라인이 만드는 형식이 그것뿐이다.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

# 화면 폭보다 잘게 쪼개 봐야 그릴 수 없다. 상한을 두어 큰 파일에서도 응답이 작다.
MAX_BUCKETS = 4000


class WaveformError(RuntimeError):
    """오디오를 읽을 수 없을 때."""


def peaks(path: Path, buckets: int = 800) -> list[float]:
    """구간별 최대 진폭(0.0~1.0) 목록. 길이가 0인 파일은 빈 목록."""
    buckets = max(1, min(int(buckets), MAX_BUCKETS))
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            frames = handle.getnframes()
            raw = handle.readframes(frames)
    except (wave.Error, OSError) as exc:
        raise WaveformError(f"오디오를 읽을 수 없습니다: {exc}") from exc
    if width != 2 or channels < 1 or not raw:
        raise WaveformError("16비트 PCM wav만 파형을 만들 수 있습니다.")

    samples = np.frombuffer(raw, dtype="<i2")
    if channels > 1:
        # 여러 채널이면 채널 평균을 쓴다(어느 한 채널만 조용한 경우를 피한다).
        usable = len(samples) - len(samples) % channels
        samples = samples[:usable].reshape(-1, channels).mean(axis=1)
    amplitude = np.abs(samples.astype(np.float32))
    if amplitude.size == 0:
        return []

    # np.array_split은 길이를 최대 1 차이로 나눈다 — 봉우리 개수가 정확히 맞는다.
    chunks = np.array_split(amplitude, min(buckets, amplitude.size))
    values = [float(chunk.max()) if chunk.size else 0.0 for chunk in chunks]
    top = max(values)
    if top <= 0:
        return [0.0 for _ in values]
    # 가장 큰 봉우리를 1.0으로 — 작은 소리만 있는 파일도 모양이 보인다.
    return [round(value / top, 4) for value in values]


def duration_of(path: Path) -> float:
    """wav 길이(초). 읽을 수 없으면 WaveformError."""
    try:
        with wave.open(str(path), "rb") as handle:
            rate = handle.getframerate() or 1
            return handle.getnframes() / float(rate)
    except (wave.Error, OSError) as exc:
        raise WaveformError(f"오디오를 읽을 수 없습니다: {exc}") from exc
