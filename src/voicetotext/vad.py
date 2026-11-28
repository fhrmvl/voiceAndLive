"""발화 구간 검출(VAD).

기본은 Silero VAD(무료·MIT)이고, 설치가 안 된 환경에서는 에너지 기반 VAD로 내려간다.
어느 쪽이든 같은 인터페이스: ``feed(pcm16 bytes) -> list[Utterance]``.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Protocol

SAMPLE_RATE = 16_000
BYTES_PER_SAMPLE = 2
# Silero v5는 16kHz에서 512 샘플(32ms) 창을 쓴다.
SILERO_WINDOW = 512
ENERGY_WINDOW = 512


@dataclass
class Utterance:
    """발화 한 덩어리. start/end는 세션 시작 기준 초."""

    start: float
    end: float
    pcm: bytes

    @property
    def duration(self) -> float:
        return self.end - self.start


class Vad(Protocol):
    interim_hint: str

    def feed(self, pcm: bytes) -> list[Utterance]: ...

    def flush(self) -> Utterance | None: ...

    def pending(self) -> bytes:
        """지금 말하는 중인 구간의 오디오(부분 전사용). 말 중이 아니면 b""."""
        ...


def _current_buffer(vad) -> bytes:
    return bytes(vad._buffer) if getattr(vad, "_speaking", False) else b""


def _rms(pcm: bytes) -> float:
    count = len(pcm) // BYTES_PER_SAMPLE
    if count == 0:
        return 0.0
    total = 0.0
    for (value,) in struct.iter_unpack("<h", pcm[: count * BYTES_PER_SAMPLE]):
        total += float(value) * float(value)
    return math.sqrt(total / count) / 32768.0


class EnergyVad:
    """에너지 임계값 기반 VAD — 의존성 없이 항상 쓸 수 있는 대체 경로."""

    def __init__(
        self,
        threshold: float = 0.01,
        silence_ms: int = 1000,
        min_speech_ms: int = 200,
        sample_rate: int = SAMPLE_RATE,
    ) -> None:
        self.threshold = threshold
        self.silence_windows = max(1, int(silence_ms / (ENERGY_WINDOW / sample_rate * 1000)))
        self.min_speech_windows = max(1, int(min_speech_ms / (ENERGY_WINDOW / sample_rate * 1000)))
        self.sample_rate = sample_rate
        self._carry = b""
        self._speaking = False
        self._buffer = bytearray()
        self._silence = 0
        self._windows = 0
        self._speech_windows = 0
        self._window_index = 0
        self._start_index = 0
        self.interim_hint = ""

    def feed(self, pcm: bytes) -> list[Utterance]:
        data = self._carry + pcm
        window_bytes = ENERGY_WINDOW * BYTES_PER_SAMPLE
        usable = len(data) - (len(data) % window_bytes)
        self._carry = data[usable:]
        out: list[Utterance] = []
        for offset in range(0, usable, window_bytes):
            window = data[offset : offset + window_bytes]
            self._push(window, out)
        return out

    def _push(self, window: bytes, out: list[Utterance]) -> None:
        loud = _rms(window) >= self.threshold
        if not self._speaking:
            if loud:
                self._speaking = True
                self._buffer = bytearray(window)
                self._silence = 0
                self._windows = 1
                self._speech_windows = 1
                self._start_index = self._window_index
            self._window_index += 1
            return

        self._buffer.extend(window)
        self._windows += 1
        if loud:
            self._silence = 0
            self._speech_windows += 1
        else:
            self._silence += 1
            if self._silence >= self.silence_windows:
                self._finish(out)
        self._window_index += 1

    def _finish(self, out: list[Utterance]) -> None:
        if self._speech_windows >= self.min_speech_windows:
            start = self._start_index * ENERGY_WINDOW / self.sample_rate
            end = start + len(self._buffer) / BYTES_PER_SAMPLE / self.sample_rate
            out.append(Utterance(start=start, end=end, pcm=bytes(self._buffer)))
        self._speaking = False
        self._buffer = bytearray()
        self._silence = 0
        self._windows = 0
        self._speech_windows = 0
        self.interim_hint = ""

    def flush(self) -> Utterance | None:
        if not self._speaking:
            return None
        collected: list[Utterance] = []
        self._finish(collected)
        return collected[0] if collected else None

    def pending(self) -> bytes:
        return _current_buffer(self)


class SileroVad:
    """Silero VAD v5 — 발화 확률로 구간을 나눈다. 침묵이 silence_ms 넘으면 확정."""

    def __init__(self, silence_ms: int = 1000, threshold: float = 0.5) -> None:
        from silero_vad import load_silero_vad

        self._model = load_silero_vad()
        self._threshold = threshold
        self.silence_windows = max(1, int(silence_ms / (SILERO_WINDOW / SAMPLE_RATE * 1000)))
        self._carry = b""
        self._speaking = False
        self._buffer = bytearray()
        self._silence = 0
        self._windows = 0
        self._window_index = 0
        self._start_index = 0
        self.interim_hint = ""

    def feed(self, pcm: bytes) -> list[Utterance]:
        import numpy as np
        import torch

        data = self._carry + pcm
        step = SILERO_WINDOW * BYTES_PER_SAMPLE
        usable = len(data) - (len(data) % step)
        self._carry = data[usable:]
        out: list[Utterance] = []
        for offset in range(0, usable, step):
            raw = data[offset : offset + step]
            samples = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
            prob = float(
                self._model(torch.from_numpy(samples), SAMPLE_RATE).item()
            )
            self._push(raw, prob >= self._threshold, out)
        return out

    def _push(self, raw: bytes, speech: bool, out: list[Utterance]) -> None:
        if not self._speaking:
            if speech:
                self._speaking = True
                self._buffer = bytearray(raw)
                self._silence = 0
                self._windows = 1
                self._start_index = self._window_index
            self._window_index += 1
            return

        self._buffer.extend(raw)
        self._windows += 1
        if speech:
            self._silence = 0
        else:
            self._silence += 1
            if self._silence >= self.silence_windows:
                self._finish(out)
        self._window_index += 1

    def _finish(self, out: list[Utterance]) -> None:
        start = self._start_index * SILERO_WINDOW / SAMPLE_RATE
        end = start + len(self._buffer) / BYTES_PER_SAMPLE / SAMPLE_RATE
        out.append(Utterance(start=start, end=end, pcm=bytes(self._buffer)))
        self._speaking = False
        self._buffer = bytearray()
        self._silence = 0
        self._windows = 0
        self.interim_hint = ""

    def flush(self) -> Utterance | None:
        if not self._speaking:
            return None
        collected: list[Utterance] = []
        self._finish(collected)
        return collected[0] if collected else None

    def pending(self) -> bytes:
        return _current_buffer(self)


def build_vad(prefer: str = "silero") -> Vad:
    """가능하면 Silero, 아니면 에너지 VAD로 만든다(둘 다 무료)."""
    if prefer == "energy":
        return EnergyVad()
    if prefer == "silero":
        try:
            return SileroVad()
        except Exception:  # 모델·torch가 없으면 대체 경로
            pass
    return EnergyVad()
