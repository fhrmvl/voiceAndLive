"""VAD·스트리밍 검증 — 발화 분할(AC-2), 재연결 보존(AC-3), 무료 로컬(AC-4)."""

from __future__ import annotations

import struct
import time

import pytest
from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext.vad import EnergyVad, SileroVad, build_vad


def tone_pcm(seconds: float, freq: int = 300, amp: int = 12_000, rate: int = 16_000) -> bytes:
    import math

    frames = int(seconds * rate)
    return b"".join(
        struct.pack("<h", int(amp * math.sin(2 * math.pi * freq * i / rate))) for i in range(frames)
    )


def silence_pcm(seconds: float, rate: int = 16_000) -> bytes:
    return b"\x00\x00" * int(seconds * rate)


class FakeEngine:
    name = "fake"

    def __init__(self, text: str = "안녕하세요"):
        self.text = text
        self.calls = 0

    def available(self) -> bool:
        return True

    def transcribe(self, wav_path):
        self.calls += 1
        with open(wav_path, "rb") as handle:
            assert handle.read(4) == b"RIFF"
        return self.text


# ---------------------------------------------------------------- VAD (AC-2)


def test_energy_vad_splits_on_one_second_silence():
    vad = EnergyVad(threshold=0.01, silence_ms=1000)
    audio = tone_pcm(0.6) + silence_pcm(1.2) + tone_pcm(0.6)
    utterances = vad.feed(audio)
    assert len(utterances) == 1  # 마지막 발화는 flush에서 나온다
    tail = vad.flush()
    assert tail is not None
    assert len(utterances) + 1 == 2  # AC-2: 두 단위로 나뉜다


def test_energy_vad_keeps_short_noise_out():
    vad = EnergyVad(threshold=0.01, silence_ms=1000, min_speech_ms=200)
    assert vad.feed(tone_pcm(0.05) + silence_pcm(1.5)) == []
    assert vad.flush() is None


def test_silero_vad_splits_utterances(monkeypatch):
    """Silero 확률 판정만 고정해 분할 로직을 결정적으로 검사한다(모델 로딩 없이)."""
    from voicetotext.vad import SAMPLE_RATE, SILERO_WINDOW

    vad = object.__new__(SileroVad)
    vad._threshold = 0.5
    vad.silence_windows = max(1, int(1000 / (SILERO_WINDOW / SAMPLE_RATE * 1000)))
    vad._carry = b""
    vad._speaking = False
    vad._buffer = bytearray()
    vad._silence = 0
    vad._windows = 0
    vad._window_index = 0
    vad._start_index = 0
    vad.interim_hint = ""

    window = b"\x00\x00" * SILERO_WINDOW
    flags = [True] * 30 + [False] * 40 + [True] * 30  # 말 1초 · 침묵 1.3초 · 말 1초
    found = []
    for speech in flags:
        vad._push(window, speech, found)
    assert len(found) == 1
    tail = vad.flush()
    assert tail is not None
    assert len(found) + 1 == 2  # AC-2


def test_silero_loads_when_available():
    pytest.importorskip("silero_vad")
    vad = build_vad(prefer="silero")
    assert isinstance(vad, SileroVad)
    assert vad.feed(silence_pcm(0.5)) == []


def test_build_vad_falls_back_without_silero():
    vad = build_vad(prefer="nope")
    assert isinstance(vad, EnergyVad)


# ------------------------------------------------------- WebSocket 스트리밍


def make_client(engine=None):
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    return TestClient(create_app(settings=settings, engine=engine or FakeEngine()))


def test_stream_returns_final_segments_and_text():
    engine = FakeEngine("회의를 시작합니다")
    client = make_client(engine)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        session_id = ready["session_id"]
        ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
        first = ws.receive_json()
        assert first["type"] == "final"
        assert first["segment"]["end"] > first["segment"]["start"]
        ws.send_bytes(tone_pcm(0.6))
        ws.send_text("stop")
        while True:
            message = ws.receive_json()
            if message["type"] == "closed":
                assert "회의를 시작합니다" in message["text"]
                break
        assert engine.calls >= 2
    data = client.get(f"/sessions/{session_id}/transcript").json()
    assert data["session_id"] == session_id
    assert data["text"]


def test_reconnect_keeps_confirmed_text():
    engine = FakeEngine("첫 발화")
    client = make_client(engine)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        session_id = ws.receive_json()["session_id"]
        ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
        assert ws.receive_json()["type"] == "final"

    # 연결을 끊고 같은 session_id로 다시 붙는다(AC-3)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": session_id})
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        assert ready["session_id"] == session_id
        assert "첫 발화" in ready["text"]
        assert len(ready["segments"]) == 1


def test_stream_runs_local_engine_only():
    """AC-4: 엔진은 로컬 객체 하나뿐이고 외부 키·네트워크 호출이 없다."""
    import voicetotext.stream as stream_module

    source = open(stream_module.__file__, encoding="utf-8").read().lower()
    for forbidden in ("api_key", "openai", "deepgram", "soniox", "requests.get"):
        assert forbidden not in source


def test_stream_sends_interim_while_speaking():
    """AC-1: 확정 전에도 부분 전사문이 나간다."""
    engine = FakeEngine("부분 결과")
    client = make_client(engine)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        # 침묵 없이 계속 말하는 중 → 확정은 아직 없고 interim만 나간다
        ws.send_bytes(tone_pcm(0.6, amp=20_000))
        message = ws.receive_json()
        assert message["type"] == "interim"
        assert message["text"] == "부분 결과"


def test_interim_rate_limited(monkeypatch):
    from voicetotext.stream import StreamSession, StreamTranscriber

    engine = FakeEngine("x")
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    session = StreamSession(session_id="s1")
    transcriber = StreamTranscriber(session, engine, settings)
    transcriber.feed(tone_pcm(1.0, amp=20_000))
    assert transcriber.interim() == "x"
    calls = engine.calls
    assert transcriber.interim() is None  # 간격 제한
    assert engine.calls == calls
