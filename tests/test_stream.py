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


# ------------------------------------------- 스트리밍 지연·이벤트 루프 (Issue #22)


def test_interim_cost_does_not_grow_with_utterance():
    """AC-3: 발화가 길어져도 한 번의 부분 전사 호출 수가 늘지 않는다.

    비용은 "전사 호출 횟수 × 창 길이"다. 발화 길이가 세 배가 되어도 한 번의
    호출에서 전사하는 횟수가 같으면 비용도 같다(실측으로는 창 길이에 머문다).
    """
    from voicetotext.stream import StreamSession, StreamTranscriber

    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")

    def calls_for(seconds: float) -> tuple[int, int]:
        engine = FakeEngine("가")
        transcriber = StreamTranscriber(StreamSession(session_id="s"), engine, settings)
        transcriber.feed(tone_pcm(seconds, amp=20_000))
        before = engine.calls
        transcriber._last_interim_at = 0.0
        transcriber.interim(min_seconds=0.0, interval=0.0, window_seconds=2.0)
        return engine.calls - before, len(transcriber.vad.pending())

    short_calls, _ = calls_for(3.0)
    long_calls, pcm_len = calls_for(18.0)
    assert pcm_len > 15 * 16000 * 2  # 정말 긴 발화인지 확인
    assert long_calls <= short_calls + 1  # 발화 길이에 비례해 늘지 않는다


def test_interim_head_cache_resets_after_utterance():
    """발화가 확정되면 다음 발화의 부분 전사는 처음부터 다시 센다."""
    from voicetotext.stream import StreamSession, StreamTranscriber

    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    transcriber = StreamTranscriber(StreamSession(session_id="s"), FakeEngine("가"), settings)
    transcriber.feed(tone_pcm(6.0, amp=20_000))
    transcriber.interim(min_seconds=0.0, interval=0.0, window_seconds=2.0)
    assert transcriber._head_pieces
    transcriber.feed(silence_pcm(1.5))  # 침묵 1초 초과 → 발화 확정
    assert transcriber._head_pieces == []
    assert transcriber._head_len == 0


def test_stream_answers_health_while_transcribing():
    """AC-1: 전사 중에도 다른 요청이 막히지 않는다(이벤트 루프 비차단)."""
    import threading

    state = {"inside": threading.Event(), "release": threading.Event()}

    class BlockingEngine(FakeEngine):
        def transcribe(self, wav_path):
            state["inside"].set()
            state["release"].wait(10)
            return super().transcribe(wav_path)

    client = make_client(BlockingEngine("느린 결과"))
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        ws.send_bytes(tone_pcm(0.6, amp=20_000))
        assert state["inside"].wait(5)  # 전사가 시작됐다
        # 전사가 끝나지 않은 상태에서 health를 부른다 — 막히면 여기서 멈춘다.
        started = time.perf_counter()
        assert client.get("/health").status_code == 200
        assert time.perf_counter() - started < 2.0
        state["release"].set()
        assert ws.receive_json()["type"] in {"interim", "final"}


def test_stream_queue_drops_old_audio_when_consumer_lags():
    """AC-4: 소비가 밀리면 오래된 오디오를 버리고 dropped 프레임으로 알린다."""
    import threading

    state = {"inside": threading.Event(), "release": threading.Event()}

    class BlockingEngine(FakeEngine):
        def transcribe(self, wav_path):
            state["inside"].set()
            state["release"].wait(10)
            return super().transcribe(wav_path)

    client = make_client(BlockingEngine("결과"))
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        ws.send_bytes(tone_pcm(0.6, amp=20_000))
        assert state["inside"].wait(5)
        # 큐 상한(100)을 훌쩍 넘겨 보낸다 → 오래된 청크가 버려지고 dropped가 온다.
        for _ in range(150):
            ws.send_bytes(tone_pcm(0.1, amp=20_000))
        state["release"].set()
        dropped = False
        for _ in range(20):
            message = ws.receive_json()
            if message["type"] == "dropped":
                assert message["chunks"] > 0
                dropped = True
                break
        assert dropped
