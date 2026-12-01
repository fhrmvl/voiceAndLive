"""문장 단위 TTS와 재생 중단(Issue #32) 검증.

AC-1: 2개 이상 문장 답변 → answer_sentence가 문장 순서로 오고 각 WAV는 200.
AC-2: 첫 문장 합성(전송)이 전체 합성(answer_audio)보다 먼저 도착.
AC-3: 합성·재생 중 음성(오디오) 프레임 수신 → answer_interrupted + 남은 합성 취소,
      텍스트 답변(answer_done)은 유지.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext import tts

from test_live import FakeAsker
from test_stream import FakeEngine, tone_pcm

# 1초짜리 16kHz 모노 WAV(진폭 0 — 재생 가능 형식만 확인).
_WAV = (
    b"RIFF" + (44 + 320).to_bytes(4, "little") + b"WAVEfmt "
    + (16).to_bytes(4, "little") + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
    + (16000).to_bytes(4, "little") + (32000).to_bytes(4, "little") + (2).to_bytes(2, "little")
    + (16).to_bytes(2, "little") + b"data" + (320).to_bytes(4, "little") + b"\x00" * 320
)

_ANSWER = "예산은 1.2억으로 정했습니다. 다음 주에 발표합니다."


def _say_something(ws) -> None:
    """세션에 확정 세그먼트 하나를 만든다(근거가 생기기 위한 전제)."""
    from test_stream import silence_pcm

    ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
    message = ws.receive_json()
    assert message["type"] == "final"
    return message


def _multi_sentence_asker():
    class MultiAsker(FakeAsker):
        def stream_generate(self, system, prompt):
            self.calls += 1
            for token in _ANSWER:
                yield token

    return MultiAsker()


class _FakeTTSHandler(BaseHTTPRequestHandler):
    got: list[str] = []
    delay = 0.0

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        text = body.get("text", "")
        type(self).got.append(text)
        if type(self).delay:
            # 실제 say와 같게 **길이에 비례**한 지연 — 전체 합성(긴 텍스트)은
            # 문장 합성(짧은)보다 분명히 더 느리다. 그래서 "첫 문장이 먼저"
            # 특성이 스케줄링 경합 없이 실제로 드러난다.
            # 정수 나눗셈(//)을 쓰면 짧은 텍스트에서 0초가 돼 CI처럼 빠른
            # 환경에서 두 프레임이 같은 시각에 와 순서가 뒤집힌다(2026-12-01
            # pipeline #898 실패) — 실수 연산으로 최소 지연을 보장한다.
            time.sleep(max(0.05, type(self).delay * max(1, len(text)) / 16.0))
        self.send_response(200)
        self.send_header("content-type", "audio/wav")
        self.send_header("content-length", str(len(_WAV)))
        self.end_headers()
        self.wfile.write(_WAV)

    def log_message(self, *args):  # noqa: A003
        pass


def _client(settings, asker=None):
    return TestClient(
        create_app(
            settings=settings,
            engine=FakeEngine("회의를 시작합니다"),
            live_asker=asker if asker is not None else FakeAsker(),
        )
    )


# --------------------------------------------------------------- 분할 단위


def test_split_sentences_periods():
    assert tts.split_sentences("하나. 둘. 셋.") == ["하나.", "둘.", "셋."]


def test_split_sentences_comma_fallback():
    assert tts.split_sentences("첫 번째, 두 번째, 세 번째") == ["첫 번째,", "두 번째,", "세 번째"]


def test_split_sentences_single():
    assert tts.split_sentences("단일 문장") == ["단일 문장"]
    assert tts.split_sentences("  ") == []


def test_split_sentences_newline():
    assert tts.split_sentences("첫 줄\n두 줄") == ["첫 줄", "두 줄"]


# --------------------------------------------------------------- AC-1


def test_sentence_frames_ordered_and_wav_200():
    """2개 이상 문장 → answer_sentence가 문장 순서로 오고 각 URL은 WAV 200."""
    _FakeTTSHandler.got = []
    _FakeTTSHandler.delay = 0.0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeTTSHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        settings = Settings(work_dir="/tmp/voicetotext-t32", vad="energy",
                            tts_url=f"http://127.0.0.1:{server.server_address[1]}/tts")
        client = _client(settings, _multi_sentence_asker())
        with client.websocket_connect("/stream") as ws:
            ws.send_json({"session_id": None})
            ws.receive_json()
            _say_something(ws)
            ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
            sentences = []
            saw_done = saw_audio = False
            # 두 문장과 전체 합성이 **모두** 오는 것을 확인한다 — 전체 합성
            # answer_audio가 두 번째 문장보다 먼저 와도 멈추지 않는다.
            while not (len(sentences) == 2 and saw_audio):
                message = ws.receive_json()
                if message["type"] == "answer_done":
                    saw_done = True
                elif message["type"] == "answer_sentence":
                    sentences.append(message)
                elif message["type"] == "answer_audio":
                    saw_audio = True  # 전체 합성 완료
        assert saw_done
        texts = [s["text"] for s in sentences]
        assert texts == ["예산은 1.2억으로 정했습니다.", "다음 주에 발표합니다."]
        assert [s["seq"] for s in sentences] == [0, 1]
        # 각 WAV가 200으로 온다
        for s in sentences:
            response = client.get(s["url"])
            assert response.status_code == 200
            assert response.content.startswith(b"RIFF")
        # TTS는 문장 2개 + 전체 1개 = 3번(전체 합성은 병렬이라 도착 순서 변동 가능).
        expected = ["예산은 1.2억으로 정했습니다.", "다음 주에 발표합니다.", _ANSWER]
        assert sorted(_FakeTTSHandler.got[-3:]) == sorted(expected)
        # 문장 두 개는 순서대로 — 앞 문장이 항상 먼저.
        sentence_texts = [t for t in _FakeTTSHandler.got if t in expected[:2]]
        assert sentence_texts == ["예산은 1.2억으로 정했습니다.", "다음 주에 발표합니다."]
    finally:
        server.shutdown()


# --------------------------------------------------------------- AC-2


def test_first_sentence_before_full_synthesis():
    """첫 answer_sentence가 answer_audio(전체 합성)보다 먼저 도착한다."""
    _FakeTTSHandler.got = []
    _FakeTTSHandler.delay = 0.5  # 합성이 느리다 — 순서가 실제로 드러난다
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeTTSHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        settings = Settings(work_dir="/tmp/voicetotext-t32", vad="energy",
                            tts_url=f"http://127.0.0.1:{server.server_address[1]}/tts")
        client = _client(settings, _multi_sentence_asker())
        with client.websocket_connect("/stream") as ws:
            ws.send_json({"session_id": None})
            ws.receive_json()
            _say_something(ws)
            ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
            first_sentence_at = None
            second_sentence_at = None
            audio_at = None
            start = time.monotonic()
            # 모든 프레임(문장 2 + 전체 1)을 받은 뒤 비교한다 — 프레임끼리
            # 도착 순서가 바뀌어도(전체 합성이 두 번째 문장보다 먼저 와도)
            # "첫 문장이 전체 합성보다 먼저"만 확인한다.
            while not (second_sentence_at is not None and audio_at is not None):
                message = ws.receive_json()
                if message["type"] == "answer_sentence" and first_sentence_at is None:
                    first_sentence_at = time.monotonic() - start
                elif message["type"] == "answer_sentence":
                    second_sentence_at = time.monotonic() - start
                elif message["type"] == "answer_audio":
                    audio_at = time.monotonic() - start
        assert first_sentence_at is not None and audio_at is not None
        # 첫 문장이 전체 합성보다 먼저 — 첫 소리를 앞당긴다
        assert first_sentence_at < audio_at, (
            f"첫 문장({first_sentence_at:.2f}s)이 전체 합성({audio_at:.2f}s)보다 늦었다"
        )
    finally:
        server.shutdown()


# --------------------------------------------------------------- AC-3


def test_speech_during_synthesis_interrupts():
    """합성·재생 중 음성 프레임이 오면 answer_interrupted, 남은 합성 취소.

    answer_done은 이미 왔으므로 텍스트 답변은 유지된다.
    """
    _FakeTTSHandler.got = []
    _FakeTTSHandler.delay = 1.0  # 합성이 느려서 중단이 실제로 남는다
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeTTSHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        settings = Settings(work_dir="/tmp/voicetotext-t32", vad="energy",
                            tts_url=f"http://127.0.0.1:{server.server_address[1]}/tts")
        client = _client(settings, _multi_sentence_asker())
        with client.websocket_connect("/stream") as ws:
            ws.send_json({"session_id": None})
            ws.receive_json()
            _say_something(ws)
            ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
            # answer_done을 받을 때까지(텍스트 답변 완료)
            saw_done = False
            while not saw_done:
                message = ws.receive_json()
                if message["type"] == "answer_done":
                    saw_done = True
                    task_id = message["id"]
            # 합성이 진행 중일 때(첫 문장 합성 대기 중) 말을 한다
            time.sleep(0.15)
            sent_before = len(_FakeTTSHandler.got)
            ws.send_bytes(tone_pcm(0.3))
            # answer_interrupted가 온다(같은 id)
            interrupted = None
            deadline = time.time() + 5
            while time.time() < deadline:
                try:
                    message = ws.receive_json()
                except Exception:
                    break
                if message["type"] == "answer_interrupted":
                    interrupted = message
                    break
            assert interrupted is not None, "answer_interrupted가 오지 않았다"
            assert interrupted["id"] == task_id
            # 남은 합성이 취소됐다 — 중단 시점 이후 합성 요청은 거의 없거나 없다.
            # (이미 진행 중이던 1건은 취소 전까지 완료될 수 있다.)
            time.sleep(1.2)
            assert len(_FakeTTSHandler.got) - sent_before <= 1, (
                f"중단 후에도 합성이 계속 됐다: {_FakeTTSHandler.got[sent_before:]}"
            )
    finally:
        server.shutdown()


def test_no_interrupt_without_speech():
    """말이 없으면 중단이 없다 — 문장 TTS·전체 합성이 모두 온다."""
    _FakeTTSHandler.got = []
    _FakeTTSHandler.delay = 0.0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeTTSHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        settings = Settings(work_dir="/tmp/voicetotext-t32", vad="energy",
                            tts_url=f"http://127.0.0.1:{server.server_address[1]}/tts")
        client = _client(settings, _multi_sentence_asker())
        with client.websocket_connect("/stream") as ws:
            ws.send_json({"session_id": None})
            ws.receive_json()
            _say_something(ws)
            ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
            saw_interrupt = False
            saw_audio = False
            while not saw_audio:
                message = ws.receive_json()
                if message["type"] == "answer_interrupted":
                    saw_interrupt = True
                elif message["type"] == "answer_audio":
                    saw_audio = True
        assert not saw_interrupt
        assert saw_audio
    finally:
        server.shutdown()
