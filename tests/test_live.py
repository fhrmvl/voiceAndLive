"""회의 중 실시간 질문(Issue #23) 검증.

AC-1: 질문 → 첫 토큰이 바로, 토큰이 여러 번에 나눠 도착(글자 단위 스트리밍).
AC-2: 답에 근거 세그먼트(시각·문장)가 함께 온다.
AC-3: 답을 만드는 동안에도 오디오를 받아 부분 전사가 갱신된다.
AC-4: 근거 없는 질문에는 모델을 부르지 않고 not_found.
AC-5: 모델 주소가 로컬이 아니면 요청 전에 거절된다.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext.live import LiveAnswerer

from test_stream import FakeEngine, silence_pcm, tone_pcm


class FakeAsker:
    """토큰을 나눠 뱉는 가짜 답변 모델 — 지연이 없는 것을 포함해 스트리밍 자체를 모사한다.

    기본 답은 **근거 문장**(``회의를 시작합니다``)에 있는 말만 쓴다. Issue #37부터
    근거에 없는 수치가 든 문장은 답에서 빠지므로, 근거 밖 숫자를 쓰면 답이 비어
    테스트가 흔들린다.
    """

    name = "fake"
    model = "fake-model"
    calls = 0

    def __init__(self, tokens=("회의를", " 시작합니다.")):
        self.tokens = list(tokens)

    def stream_generate(self, system, prompt):
        self.calls += 1
        for token in self.tokens:
            yield token

    def generate(self, system, prompt):  # 스트리밍 없는 백엔드 경로 검사용
        self.calls += 1
        return "".join(self.tokens)


def live_client(asker=None, settings=None):
    return TestClient(
        create_app(
            settings=settings
            or Settings(work_dir="/tmp/voicetotext-test", vad="energy", summarizer="none"),
            engine=FakeEngine("회의를 시작합니다"),
            live_asker=asker,
        )
    )


def _say_something(ws):
    """세션에 확정 세그먼트 하나를 만든다(근거가 생기기 위한 전제)."""
    ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
    message = ws.receive_json()
    assert message["type"] == "final"
    return message


def _drain_until(ws, types, timeout=5.0):
    """목표 타입의 메시지를 받아 온다(다른 프레임은 지나간다)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        message = ws.receive_json()
        if message["type"] in types:
            return message
    raise AssertionError(f"{types} 프레임이 오지 않았다")


# ----------------------------------------------------------------- AC-1


def test_live_answer_streams_sentence_by_sentence():
    """문장이 끝날 때마다 delta가 나간다(Issue #37 이후 단위는 토큰이 아니라 문장).

    지어낸 수치가 든 문장을 걸러 내려면 문장이 완성될 때까지 모아야 한다. 대신
    문장 단위로 바로 내보내므로 답이 전부 끝나기 전에 화면에 뜨기 시작한다.
    """

    class TwoSentences:
        name = "fake"
        model = "fake-model"
        calls = 0

        def stream_generate(self, system, prompt):
            type(self).calls += 1
            for token in ("회의를 ", "시작합니다. ", "다음 주에 ", "확정합니다."):
                yield token

    asker = TwoSentences()
    client = live_client(asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        assert ws.receive_json()["type"] == "ready"
        _say_something(ws)

        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        first = _drain_until(ws, {"answer_evidence", "answer_delta", "answer_done"})
        assert first["type"] in {"answer_evidence", "answer_delta"}
        text = ""
        deltas = 0
        if first["type"] == "answer_delta":
            deltas = 1
            text = first["text"]
        while True:
            message = ws.receive_json()
            if message["type"] == "answer_delta":
                deltas += 1
                text += message["text"]
            elif message["type"] == "answer_done":
                assert message["status"] == "answered"
                assert message["answer"] == text.strip()
                break
        assert deltas == 2  # 문장 둘이 두 프레임에 나뉘어 도착
    assert asker.calls == 1


def test_live_answer_drops_sentences_with_invented_numbers():
    """근거에 없는 수치가 든 문장은 화면·음성 어디에도 나가지 않는다(Issue #37)."""

    class Invents:
        name = "fake"
        model = "fake-model"

        def stream_generate(self, system, prompt):
            # "1.2억"은 근거에 있지만 "3억"은 지어낸 값이다.
            for token in ("예산은 1.2억입니다. ", "다음 분기는 5억으로 늘립니다. "):
                yield token

    client = live_client(Invents())
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        assert ws.receive_json()["type"] == "ready"
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        first = _drain_until(ws, {"answer_evidence", "answer_delta"})
        streamed = first["text"] if first["type"] == "answer_delta" else ""
        while True:
            message = ws.receive_json()
            if message["type"] == "answer_delta":
                streamed += message["text"]
            elif message["type"] == "answer_done":
                assert "5억" not in message["answer"]
                assert "5억" not in streamed
                assert message["unsupported"], "뺀 말을 알려 주지 않았다"
                break


def test_live_answer_without_streaming_backend_falls_back():
    """스트리밍 메서드가 없는 백엔드도 한 번의 delta로 답한다."""

    class OneShot:
        name = "oneshot"
        model = "m"

        def generate(self, system, prompt):
            return "하나의 답"

    client = live_client(OneShot())
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        _drain_until(ws, {"answer_evidence", "answer_delta"})
        while True:
            message = ws.receive_json()
            if message["type"] == "answer_done":
                assert message["answer"] == "하나의 답"
                break


# ----------------------------------------------------------------- AC-2


def test_live_answer_sends_evidence_segments():
    asker = FakeAsker()
    client = live_client(asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        final = _say_something(ws)  # "회의를 시작합니다"

        ws.send_json({"type": "ask", "question": "회의를 어떻게 시작했지?"})
        evidence = _drain_until(ws, {"answer_evidence"})
        assert evidence["type"] == "answer_evidence"
        items = evidence["evidence"]
        assert items, "근거 세그먼트가 비어 있다"
        # 근거가 세션의 확정 세그먼트(시각·문장)를 가리킨다(AC-2)
        hit = items[0]
        assert hit["text"] == final["segment"]["text"]
        assert hit["start"] >= 0
        assert hit["end"] > hit["start"]
        while ws.receive_json()["type"] != "answer_done":
            pass


# ----------------------------------------------------------------- AC-3


def test_live_answer_does_not_block_audio():
    """답을 만드는 동안에도 오디오를 받아 부분 전사가 갱신된다(AC-3)."""

    class SlowAsker(FakeAsker):
        def stream_generate(self, system, prompt):
            yield "느린 답입니다. "  # 문장 하나가 끝나 delta로 먼저 나간다
            time.sleep(0.8)  # 모델이 시간을 쓴다 — 그 사이 오디오가 들어온다
            yield "두 번째입니다. "

    client = live_client(SlowAsker())
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})

        # 모델이 생각하는 동안 말하기 계속
        ws.send_bytes(tone_pcm(0.6, amp=20_000))
        saw_interim = saw_delta = False
        for _ in range(30):
            message = ws.receive_json()
            if message["type"] == "interim":
                saw_interim = True
            elif message["type"] == "answer_delta":
                saw_delta = True
            elif message["type"] == "answer_done":
                assert saw_interim, "답변 중임에도 부분 전사가 갱신되지 않았다"
                assert saw_delta
                break
        assert saw_delta


# ----------------------------------------------------------------- AC-4


def test_live_answer_not_found_without_model_call():
    asker = FakeAsker()
    client = live_client(asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)

        ws.send_json({"type": "ask", "question": "로봇의 꿈에 대해?"})
        message = _drain_until(ws, {"answer_done"})
        assert message["status"] == "not_found"
        assert message["model_called"] is False
    assert asker.calls == 0  # 모델을 한 번도 부르지 않았다(AC-4)


# ----------------------------------------------------------------- AC-5


def test_live_answer_rejects_non_local_url():
    """외부 주소는 요청을 보내기 **전에** 거절한다(AC-5)."""
    # 거절은 백엔드 생성 시점에 일어난다 — 실제 HTTP 요청은 안 된다.
    settings = Settings(
        work_dir="/tmp/voicetotext-test",
        vad="energy",
        summarizer="ollama",
        summarize_url="http://203.0.113.7:11434",  # TEST-NET, 실제로 안 나간다
    )
    client = live_client(settings=settings)  # live_asker=None → 생성 시 검사
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        message = _drain_until(ws, {"answer_error"})
        assert message["type"] == "answer_error"
        assert "이 컴퓨터 주소" in message["detail"]


def test_live_ask_with_empty_question_errors():
    client = live_client(FakeAsker())
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        ws.send_json({"type": "ask", "question": ""})
        message = _drain_until(ws, {"error"})
        assert message["type"] == "error"


def test_live_backend_rejects_external_address():
    """LiveAnswerer 생성 전에 주소 검사가 거절한다 — 요청 0건(AC-5)."""
    from voicetotext.live import AskRejected, build_live_backend

    settings = Settings(
        work_dir="/tmp/voicetotext-test",
        summarizer="ollama",
        summarize_url="http://198.51.100.1:11434",
    )
    try:
        build_live_backend(settings)
    except AskRejected as exc:
        assert "이 컴퓨터 주소" in str(exc)
    else:
        raise AssertionError("외부 주소가 거절되지 않았다")


def test_live_answerer_evidence_limit():
    """근거 상한을 넘으면 상위 것만 골라 준다(#17 규칙)."""
    asker = FakeAsker()
    answerer = LiveAnswerer(asker, evidence_limit=2)
    segments = [
        {"start": float(i), "end": float(i) + 1, "text": f"예산은 숫자{i}로 정했다"}
        for i in range(6)
    ]
    events = list(answerer.answer("예산은 얼마로 정했지?", segments))
    evidence = next(value for kind, value in events if kind == "evidence")
    assert len(evidence) == 2


def test_ollama_stream_generate_parses_ndjson():
    """실제 OllamaSummarizer가 NDJSON 스트리밍을 토큰으로 파싱한다.

    Ollama와 같은 줄 형식을 가진 **로컬** 가짜 서버로 확인한다 — 네트워크는
    127.0.0.1 안에서만 열린다.
    """
    from voicetotext.summarize import OllamaSummarizer

    chunks = [
        {"model": "m", "message": {"role": "assistant", "content": "예산은 "}, "done": False},
        {"model": "m", "message": {"role": "assistant", "content": "1.2억"}, "done": False},
        {"model": "m", "message": {"role": "assistant", "content": "입니다"}, "done": True},
    ]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("content-length", 0))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            assert body["stream"] is True
            payload = b"".join(json.dumps(c, ensure_ascii=False).encode("utf-8") + b"\n" for c in chunks)
            self.send_response(200)
            self.send_header("content-type", "application/x-ndjson")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):  # noqa: A003
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        asker = OllamaSummarizer("m", url=f"http://127.0.0.1:{port}", timeout=5.0)
        tokens = list(asker.stream_generate("system", "질문"))
        assert tokens == ["예산은 ", "1.2억", "입니다"]
        assert "".join(tokens) == "예산은 1.2억입니다"
    finally:
        server.shutdown()
