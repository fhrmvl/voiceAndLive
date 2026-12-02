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
        self.temperatures: list[float] = []

    def generate(self, system, prompt):
        self.calls.append((system, prompt))
        return self.reply

    def stream_generate(self, system, prompt, *, temperature=0):
        self.calls.append((system, prompt))
        self.temperatures.append(temperature)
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


def test_evidence_drops_question_itself_from_evidence():
    """질문 자신을 근거로 주면 모델이 그대로 베낀다 — 근거에서 뺀다(Issue #39 실측).

    실측: 세션에 질문 한 문장만 있던 근거 모드에서 "오늘 기분이 어떠세요?"에
    "오늘 기분이 어떠세요?"라고 답했다.
    """
    segments = [
        {"start": 0, "end": 1, "text": "회의는 몇 시에 시작해요?"},
        {"start": 1, "end": 2, "text": "회의는 다음 주 월요일 오전 열 시에 시작합니다."},
    ]
    answerer = LiveAnswerer(FakeBackend())
    picked = answerer.pick_evidence("회의는 몇 시에 시작해요?", segments)
    assert [item["text"] for item in picked] == [
        "회의는 다음 주 월요일 오전 열 시에 시작합니다."
    ]


def test_evidence_falls_back_when_question_is_the_only_segment():
    """질문뿐인 세션은 근거를 비우지 않는다 — 모델을 아예 안 부르게 되기 때문."""
    segments = [{"start": 0, "end": 1, "text": "오늘 기분이 어떠세요?"}]
    picked = LiveAnswerer(FakeBackend()).pick_evidence("오늘 기분이 어떠세요?", segments)
    assert [item["text"] for item in picked] == ["오늘 기분이 어떠세요?"]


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


# ---------------------------------------------------------------- 시세·뉴스 바로 답하기

def test_chat_mode_answers_market_questions_without_the_model():
    """환율·주가·뉴스는 데이터에서 바로 답한다(Issue #44).

    실측: 7b에 맡기면 숫자를 다듬고 헤드라인을 이어 붙여 문장이 깨졌다.
    """
    backend = FakeBackend()
    answerer = LiveAnswerer(
        backend,
        web_search=True,
        web_direct=lambda q: ("지금 1달러는 1,327.18원입니다.", ["ExchangeRate-API"]),
    )
    final = _run(answerer, "달러 환율 얼마야?", mode=MODE_CHAT)
    assert final.answer == "지금 1달러는 1,327.18원입니다."
    assert final.sources == ["ExchangeRate-API"]
    assert final.model_called is False
    assert backend.calls == []  # 모델을 부르지 않았다


def test_direct_answer_is_not_used_in_evidence_mode():
    """회의 근거 모드는 시세·뉴스를 섞지 않는다 — 회의 밖 사실이 답이 되면 안 된다."""
    called: list[str] = []
    answerer = LiveAnswerer(
        FakeBackend(), web_search=True, web_direct=lambda q: called.append(q) or ("x", [])
    )
    final = _run(answerer, "달러 환율 얼마야?", [])
    assert final.status == "not_found"
    assert called == []


def test_direct_answer_failure_falls_back_to_the_model():
    """외부 값이 없으면 지어내지 않고 모델 대화로 돌아간다(실패는 답을 깨지 않는다)."""
    backend = FakeBackend(reply="지금은 시세를 확인하지 못했어요.")
    answerer = LiveAnswerer(backend, web_search=True, web_direct=lambda q: None)
    final = _run(answerer, "달러 환율 얼마야?", mode=MODE_CHAT)
    assert final.status == "answered"
    assert final.model_called is True


def test_direct_answer_is_off_when_web_search_is_off():
    """웹검색이 꺼져 있으면 시세·뉴스도 묻지 않는다(AC-1)."""
    called: list[str] = []
    answerer = LiveAnswerer(
        FakeBackend(), web_search=False, web_direct=lambda q: called.append(q) or ("x", [])
    )
    _run(answerer, "달러 환율 얼마야?", mode=MODE_CHAT)
    assert called == []


def test_chat_mode_rejects_empty_question():
    from voicetotext.live import AskRejected

    with pytest.raises(AskRejected):
        list(LiveAnswerer(FakeBackend()).answer("   ", [], mode=MODE_CHAT))


def test_chat_mode_drops_sentences_with_foreign_script():
    """자유 대화도 한자·가나 문장은 화면·음성에 남기지 않는다(Issue #39 AC-3).

    실측 회귀: 게이트 없이 토큰을 그대로 보내 `谢谢！`가 화면에 그대로 뜨고
    최종 답에는 `괜찮아요,`처럼 뚫린 문장이 남았다.
    """
    backend = FakeBackend(reply="안녕하세요. 오늘은 괜찮아요. 谢谢！내일 봐요.")
    events = list(LiveAnswerer(backend).answer("인사해 줘", [], mode=MODE_CHAT))
    shown = "".join(v for k, v in events if k == "delta")
    final = events[-1][1]
    assert "谢" not in shown and "谢" not in final.answer
    assert final.answer == "안녕하세요. 오늘은 괜찮아요. 내일 봐요."
    assert any("谢" in word for word in final.unsupported)


def test_chat_mode_rejects_answer_with_only_foreign_script():
    """외국 문자인 문장만 뱉으면 빈 답을 보여 주지 않고 다시 말해 달라고 한다."""
    from voicetotext.live import AskRejected

    with pytest.raises(AskRejected):
        list(LiveAnswerer(FakeBackend(reply="好的，没问题。")).answer("괜찮아?", [], mode=MODE_CHAT))


def test_chat_mode_still_keeps_numbers():
    """숫자 검사는 여전히 끈다 — 일상 대화의 숫자를 걸러 내면 대화가 끊긴다(#38 AC-5)."""
    final = _run(
        LiveAnswerer(FakeBackend(reply="세 시에 만나요.")), "몇 시에 만날까?", mode=MODE_CHAT
    )
    assert "세 시" in final.answer
    assert final.unsupported == []


class RetryBackend(FakeBackend):
    """첫 요청은 중국어만, 두 번째는 한국어로 답하는 백엔드(Issue #40 실측)."""

    def __init__(self, replies):
        super().__init__()
        self.replies = list(replies)

    def stream_generate(self, system, prompt, *, temperature=0):
        self.calls.append((system, prompt))
        self.temperatures.append(temperature)
        reply = self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]
        for token in reply.split(" "):
            yield token + " "


def test_chat_mode_retries_when_model_replies_in_foreign_script_only():
    """중국어만 뱉은 답은 버리고 **한 번** 다시 묻는다(Issue #40 실측 3/9)."""
    backend = RetryBackend(["好的，没问题。", "오늘은 괜찮아요."])
    final = _run(LiveAnswerer(backend), "점심 뭐 먹을까?", mode=MODE_CHAT)
    assert final.answer == "오늘은 괜찮아요."
    # 두 번째는 온도를 올려 다른 표본을 뽑는다 — 0이면 같은 실패를 반복한다.
    assert backend.temperatures == [0, 1.0]


def test_chat_mode_fails_after_two_foreign_only_replies():
    """두 번 다 실패하면 빈 답을 보여 주지 않고 실패로 알린다."""
    from voicetotext.live import AskRejected

    backend = RetryBackend(["好的。", "没问题。"])
    with pytest.raises(AskRejected):
        list(LiveAnswerer(backend).answer("점심 뭐 먹을까?", [], mode=MODE_CHAT))
    assert len(backend.calls) == 2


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
