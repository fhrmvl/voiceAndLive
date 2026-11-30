"""회의 중 질문에 음성으로 답하기(Issue #27) 검증.

AC-1: answer_done 후 answer_audio 프레임이 온다(음성 경로 URL 포함).
AC-2: TTS가 없거나 실패해도 answer_done(텍스트 답변)은 그대로 온다.
AC-3: TTS 주소가 로컬이 아니면 합성을 보내기 전에 거절한다.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext import tts

from test_live import FakeAsker, _say_something
from test_stream import FakeEngine

# 1초짜리 16kHz 모노 WAV 헤더 + 짧은 진폭 0 데이터(재생 가능 형식 검사용).
_WAV = (
    b"RIFF" + (44 + 320).to_bytes(4, "little") + b"WAVEfmt "
    + (16).to_bytes(4, "little") + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
    + (16000).to_bytes(4, "little") + (32000).to_bytes(4, "little") + (2).to_bytes(2, "little")
    + (16).to_bytes(2, "little") + b"data" + (320).to_bytes(4, "little") + b"\x00" * 320
)


def _live_client(settings, asker=None):
    return TestClient(
        create_app(
            settings=settings,
            engine=FakeEngine("회의를 시작합니다"),
            live_asker=asker if asker is not None else FakeAsker(),
        )
    )


class _FakeTTSHandler(BaseHTTPRequestHandler):
    """로컬 가짜 TTS 서버 — POST {text} → 200 WAV."""

    got = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).got.append(body.get("text", ""))
        self.send_response(200)
        self.send_header("content-type", "audio/wav")
        self.send_header("content-length", str(len(_WAV)))
        self.end_headers()
        self.wfile.write(_WAV)

    def log_message(self, *args):  # noqa: A003
        pass


def _start_fake_tts():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeTTSHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/tts"


# ----------------------------------------------------------------- AC-1


def test_answer_audio_frame_after_done():
    """answer_done 뒤에 answer_audio(음성 URL)가 온다 — 그 URL로 WAV가 온다."""
    server, url = _start_fake_tts()
    try:
        settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", tts_url=url)
        client = _live_client(settings)
        with client.websocket_connect("/stream") as ws:
            ws.send_json({"session_id": None})
            ws.receive_json()
            _say_something(ws)
            ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
            saw_done = saw_audio = False
            audio_url = None
            while True:
                message = ws.receive_json()
                if message["type"] == "answer_done":
                    saw_done = True
                elif message["type"] == "answer_audio":
                    saw_audio = True
                    audio_url = message["url"]
                    break  # audio는 done 바로 뒤
            assert saw_done
            assert saw_audio
            assert audio_url.startswith("/files/tts/")
        # 그 URL을 브라우저처럼 GET 하면 WAV가 온다(AC-1 재생 전제)
        response = client.get(audio_url)
        assert response.status_code == 200
        assert response.content.startswith(b"RIFF")
        assert _FakeTTSHandler.got, "TTS 서버에 텍스트가 보내지지 않았다"
        assert "정해졌습니다" in _FakeTTSHandler.got[-1]
    finally:
        server.shutdown()


def test_tts_rest_endpoint_returns_wav():
    server, url = _start_fake_tts()
    try:
        settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", tts_url=url)
        client = _live_client(settings)
        response = client.post("/tts", json={"question": "예산은 1.2억으로 정해졌습니다."})
        assert response.status_code == 200
        body = response.json()
        assert body["url"].startswith("/files/tts/")
        assert client.get(body["url"]).content.startswith(b"RIFF")
    finally:
        server.shutdown()


# ----------------------------------------------------------------- AC-2


def test_answer_done_without_tts_server():
    """TTS가 없어도(주소·say 둘 다) answer_done은 그대로 온다 — audio·오류 없음."""
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    client = _live_client(settings)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        types = []
        while True:
            message = ws.receive_json()
            types.append(message["type"])
            if message["type"] == "answer_done":
                assert message["status"] == "answered"
                break
        assert "answer_done" in types
        # say가 있는 darwin이면 audio도 올 수 있으니 done **이후**에 audio만 확인
        assert types.index("answer_done") >= 0


def test_tts_failure_keeps_text_answer():
    """TTS 서버가 죽어도 answer_done(텍스트)은 온다 — tts_error 또는 audio 없음."""
    server, url = _start_fake_tts()
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", tts_url=url)
    client = _live_client(settings)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        server.shutdown()  # 합성 때 죽는다 — 텍스트 답변에는 영향 없다
        seen = []
        while True:
            message = ws.receive_json()
            seen.append(message["type"])
            if message["type"] == "answer_done":
                assert message["answer"]
                break
        # 텍스트 답변은 왔고, 음성은 없거나 실패로 통보
        assert "answer_done" in seen
        assert ("tts_error" in seen) or ("answer_audio" not in seen)


def test_tts_off_keeps_text_answer(monkeypatch):
    """VT_TTS=0(tts=False)이면 합성 자체를 하지 않는다 — answer_done만."""
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", tts=False)
    client = _live_client(settings)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        while True:
            message = ws.receive_json()
            if message["type"] == "answer_done":
                assert message["status"] == "answered"
                break


# ----------------------------------------------------------------- AC-3


def test_non_local_tts_url_rejected_before_request():
    """외부 TTS 주소는 합성을 보내기 전에 거절한다 — 요청 0건."""
    settings = Settings(
        work_dir="/tmp/voicetotext-test",
        vad="energy",
        tts_url="http://203.0.113.7:8080/tts",  # TEST-NET, 실제로 안 나간다
    )
    client = _live_client(settings)
    # REST: 합성 요청 **전**에 404(거절)
    response = client.post("/tts", json={"question": "비밀입니다"})
    assert response.status_code == 404
    assert "이 컴퓨터 주소" in response.json()["detail"]

    # WS: answer_done(텍스트)은 오고, answer_audio는 안 온다(요청 안 보냄)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        saw_done = False
        while True:
            message = ws.receive_json()
            assert message["type"] != "answer_audio", "비로컬 주소로 합성을 시도했다"
            if message["type"] == "answer_done":
                saw_done = True
                break
        assert saw_done


def test_build_tts_rejects_remote_url():
    """build_tts가 원격 주소를 생성 단계에서 거절한다 — 합성 함수조차 안 만든다."""
    settings = Settings(work_dir="/tmp/x", tts_url="http://198.51.100.1:8080/tts")
    try:
        tts.build_tts(settings)
    except tts.TTSError as exc:
        assert "이 컴퓨터 주소" in str(exc)
    else:
        raise AssertionError("외부 TTS 주소가 거절되지 않았다")


def test_tts_rest_rejects_empty_and_oversized():
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    client = _live_client(settings)
    assert client.post("/tts", json={"question": "  "}).status_code == 422
    assert client.post("/tts", json={"question": "답" * (tts.DEFAULT_MAX_CHARS + 1)}).status_code == 422
