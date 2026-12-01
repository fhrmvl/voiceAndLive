"""Issue #38 — 회의 근거 모드와 자유 대화 모드 분리 검증.

AC-1: 회의 근거 모드(기본)는 지금처럼 전사에서만 답한다.
AC-2: 자유 대화 모드는 전사와 상관없이 대화로 답한다(근거 없음).
AC-3: 모드를 안 보내는 예전 클라이언트는 회의 근거 모드로 동작한다.
AC-4: 자유 대화 모드에서는 지어낸 수치 검사를 하지 않는다(대화의 숫자를 막지 않는다).
AC-5: 자유 대화는 앞뒤 말을 기억한다.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext.live import MODE_CHAT, MODE_EVIDENCE, LiveAnswerer, normalize_mode


class FakeBackend:
    name = "fake"
    model = "fake-model"

    def __init__(self, reply="안녕하세요. 오늘 날씨는 맑습니다.", stream=True):
        self.reply = reply
        self.stream = stream
        self.calls: list[tuple[str, str]] = []

    def generate(self, system, prompt):
        self.calls.append((system, prompt))
        return self.reply

    def stream_generate(self, system, prompt):
        self.calls.append((system, prompt))
        for token in self.reply.split(" "):
            yield token + " "


def _run(answerer, question, segments=(), **kwargs):
    events = list(answerer.answer(question, list(segments), **kwargs))
    kinds = [k for k, _ in events]
    assert kinds[0] == "evidence"
    assert kinds[-1] == "done"
    return events[-1][1]


def test_normalize_mode_defaults_to_evidence():
    """모르는 값·빈 값은 회의 근거 모드다 — 예전 클라이언트가 그대로 동작한다(AC-3)."""
    assert normalize_mode(None) == MODE_EVIDENCE
    assert normalize_mode("") == MODE_EVIDENCE
    assert normalize_mode("meeting") == MODE_EVIDENCE
    assert normalize_mode("CHAT") == MODE_CHAT
    assert normalize_mode(" chat ") == MODE_CHAT


def test_evidence_mode_keeps_refusing_without_evidence():
    """회의 근거 모드는 근거가 없으면 모델을 부르지 않고 답하지 않는다(AC-1)."""
    backend = FakeBackend()
    final = _run(LiveAnswerer(backend), "회의는 몇 시에 시작하나요?", [])
    assert final.status == "not_found"
    assert final.model_called is False
    assert backend.calls == []  # 모델을 부르지 않았다


def test_chat_mode_answers_without_evidence():
    """자유 대화 모드는 전사가 비어 있어도 대화로 답한다(AC-2)."""
    backend = FakeBackend()
    final = _run(LiveAnswerer(backend), "오늘 기분 어때?", [], mode=MODE_CHAT)
    assert final.status == "answered"
    assert final.model_called is True
    assert "날씨" in final.answer
    assert final.evidence == []
    assert len(backend.calls) == 1


def test_chat_mode_does_not_drop_numbers():
    """자유 대화는 지어낸 수치 검사를 하지 않는다 — 대화의 숫자를 막지 않는다(AC-4).

    ``evidence`` 모드는 근거에 없는 ``5시``를 걸러 문장을 지우지만, ``chat``
    모드는 근거가 없으므로 그런 검사를 하지 않는다.
    """
    backend = FakeBackend(reply="내일 5시에 만나요.")
    final = _run(LiveAnswerer(backend), "몇 시에 만날까?", [], mode=MODE_CHAT)
    assert final.status == "answered"
    assert "5시" in final.answer
    assert final.unsupported == []


def test_chat_mode_remembers_turns():
    """자유 대화는 앞뒤 말을 프롬프트에 넣는다(AC-5)."""
    backend = FakeBackend()
    answerer = LiveAnswerer(backend)
    history = [
        {"role": "user", "text": "내 이름은 지민이야."},
        {"role": "assistant", "text": "반가워요, 지민님."},
    ]
    _run(answerer, "내 이름이 뭐라고 했지?", [], mode=MODE_CHAT, history=history)
    system, prompt = backend.calls[0]
    assert "지민" in prompt
    assert "반가워요" in prompt


def test_chat_mode_streams_tokens():
    """대화 모드도 토큰을 흘려 보낸다 — 답이 끝나기 전에 화면에 뜬다."""
    backend = FakeBackend(reply="첫 문장입니다. 둘째 문장입니다.")
    events = list(LiveAnswerer(backend).answer("이야기해 줘", [], mode=MODE_CHAT))
    deltas = [v for k, v in events if k == "delta"]
    assert len(deltas) > 1
    assert "첫" in "".join(deltas)


def test_chat_mode_rejects_empty_question():
    from voicetotext.live import AskRejected

    with pytest.raises(AskRejected):
        list(LiveAnswerer(FakeBackend()).answer("   ", [], mode=MODE_CHAT))


# ---------------------------------------------------------------- 서버 연결
def _client():
    from test_live import FakeEngine

    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", summarizer="none")
    return TestClient(create_app(settings=settings, engine=FakeEngine("회의를 시작합니다")))


def test_hello_mode_is_echoed_in_ready():
    """hello의 mode가 ready로 돌아온다 — 화면이 서버 모드를 확인한다(AC-3)."""
    with _client().websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None, "mode": "chat"})
        ready = ws.receive_json()
        while ready["type"] != "ready":
            ready = ws.receive_json()
        assert ready["mode"] == MODE_CHAT


def test_ask_without_mode_stays_evidence():
    """mode를 안 보내면 ready가 회의 근거 모드다(AC-3)."""
    with _client().websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ready = ws.receive_json()
        while ready["type"] != "ready":
            ready = ws.receive_json()
        assert ready["mode"] == MODE_EVIDENCE


def test_mode_frame_switches_without_asking():
    """모드만 바꾸는 프레임으로 도중에 바뀐다 — hello는 연결 때 한 번뿐이다(Issue #38)."""
    with _client().websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        while ws.receive_json()["type"] != "ready":
            pass
        ws.send_json({"type": "mode", "mode": "chat"})
        frame = ws.receive_json()
        while frame["type"] != "mode":
            frame = ws.receive_json()
        assert frame["mode"] == MODE_CHAT


def test_ask_can_switch_mode():
    """ask 메시지의 mode로 도중에 바뀌고, 바뀐 모드가 프레임으로 돌아온다."""
    with _client().websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        while ws.receive_json()["type"] != "ready":
            pass
        ws.send_json({"type": "ask", "question": "안녕", "mode": "chat"})
        seen = None
        for _ in range(40):
            frame = ws.receive_json()
            if frame["type"] == "mode":
                seen = frame["mode"]
                break
            if frame["type"] in {"answer_error", "error"} and seen is None:
                continue
        assert seen == MODE_CHAT
