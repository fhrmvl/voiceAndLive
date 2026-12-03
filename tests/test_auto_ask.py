"""침묵 감지 자동 질문(Issue #31) 검증.

AC-1: 말하고 침묵 N초면 마지막 final이 자동 ask → answer_*(auto_ask=true).
AC-2: 침묵 중 발화가 재개되면 타이머가 재시작되고, 답변 진행 중 겹치지 않는다.
AC-3: VT_LIVE_AUTO_ASK_S=0이면 명시적 ask만(기존 동작), 빈 세션엔 자동 질문 없음.

"자동 질문이 안 왔는지"는 가짜 asker의 호출 횟·시각으로 판정한다 —
TestClient의 receive가 타임아웃 없이 막히기 때문에 "없음"을 대기로
확인하는 방식은 쓰지 않는다. 워치 주기가 0.25초라 FAST(0.3초)+여유를
실시간으로 두면 워치가 충분히 여러 번 돌았다.
"""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.config import Settings

from test_live import FakeAsker
from test_stream import FakeEngine, silence_pcm, tone_pcm

# 실제 침묵 시간을 짧게(0.3초) 해 테스트를 빠르게 한다. 워치 주기가 0.25초라
# 0.3초가 지나면 다음 검사에서 트리거가 된다.
FAST = 0.3


def _client(auto_ask_s: float, asker=None, engine=None, **kwargs):
    settings = Settings(
        work_dir="/tmp/voicetotext-test", vad="energy",
        live_auto_ask_s=auto_ask_s, **kwargs
    )
    return TestClient(
        create_app(
            settings=settings,
            engine=engine if engine is not None else FakeEngine("회의를 시작합니다"),
            live_asker=asker if asker is not None else FakeAsker(),
        )
    )


def _say_and_stop(ws):
    """발화 0.6초 + 침묵 1.2초 → final 확정(이후 VAD pending이 비어 침묵 시작)."""
    ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
    assert ws.receive_json()["type"] == "final"


def _hello_chat(ws):
    """자유 대화 모드(챗)로 연결한다 — 게이트가 적용되는 쪽(#47)."""
    ws.send_json({"session_id": None, "mode": "chat"})
    ready = ws.receive_json()
    assert ready["type"] == "ready"
    assert ready["mode"] == "chat"


def _drain_until(ws, types, timeout=6.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        message = ws.receive_json()
        if message["type"] in types:
            return message
    raise AssertionError(f"{types} 프레임이 오지 않았다")


# ----------------------------------------------------------------- #47 — 질문 게이트


def test_non_question_utterance_is_not_asked():
    """자유대화에서 질문 형식이 없는 발화는 자동 질문이 되지 않는다(AC-1).

    옆 사람의 '아 맞다'가 질문 문장이 되어 답까지 가는 것을 막는 것.
    """

    class NeighborEngine(FakeEngine):
        def __init__(self):
            super().__init__("아 맞다")

    asker = FakeAsker()
    client = _client(FAST, asker)
    with client.websocket_connect("/stream") as ws:
        _hello_chat(ws)
        # 발화 → final(전사: '아 맞다') → 침묵 → 게이트가 막아 자동 질문 없음
        ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
        _drain_until(ws, {"final"})
        time.sleep(FAST * 4)
        assert asker.calls == 0, "질문 형식이 아닌 발화가 자동 질문이 됐다"
        ws.send_text("stop")


def test_question_markers_are_asked():
    """'경제 뉴스 알려줘'처럼 요청 형식이 있는 발화는 자동 질문이 된다(AC-2)."""

    class NewsEngine(FakeEngine):
        def __init__(self):
            super().__init__("경제 뉴스 알려줘")

    asker = FakeAsker()
    client = _client(FAST, asker, engine=NewsEngine())
    with client.websocket_connect("/stream") as ws:
        _hello_chat(ws)
        ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
        _drain_until(ws, {"final"})
        auto = _drain_until(ws, {"auto_ask"})
        assert auto["question"] == "경제 뉴스 알려줘"
        # auto_ask 프레임은 답변 태스크 시작 **전**에 가므로 답까지 받아야 호출이
        # 실제로 됐는지 확인가능하다.
        done = _drain_until(ws, {"answer_done"})
        assert done["status"] == "answered"
        assert asker.calls == 1
        ws.send_text("stop")


def test_direct_answerable_utterance_is_asked():
    """말끝이 '~해?'가 아니어도 '삼성전자 주가'처럼 시세 질문은 자동 질문(AC-3)."""

    class StockEngine(FakeEngine):
        def __init__(self):
            super().__init__("삼성전자 주가")

    asker = FakeAsker()
    client = _client(FAST, asker, engine=StockEngine())
    with client.websocket_connect("/stream") as ws:
        _hello_chat(ws)
        ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
        _drain_until(ws, {"final"})
        auto = _drain_until(ws, {"auto_ask"})
        assert auto["question"] == "삼성전자 주가"
        done = _drain_until(ws, {"answer_done"})
        assert done["status"] == "answered"
        assert asker.calls == 1
        ws.send_text("stop")


def test_auto_ask_uses_last_utterance_only():
    """질문 문장은 마지막 확정 발화다 — 앞 전사가 붙지 않는다(AC-4)."""

    class TwoUtterances:
        """첫 발화: '삼성전자 주가', 두 번째 발화: '아 맞다'."""

        name = "fake"
        _texts = ["삼성전자 주가", "아 맞다"]
        calls = 0

        def available(self):
            return True

        def transcribe(self, wav_path):
            index = min(self.calls, len(self._texts) - 1)
            self.calls += 1
            return self._texts[index]

    asker = FakeAsker()
    client = _client(FAST, asker, engine=TwoUtterances())
    with client.websocket_connect("/stream") as ws:
        _hello_chat(ws)
        # 첫 발화: '삼성전자 주가' → 자동 질문
        ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
        _drain_until(ws, {"final"})
        first = _drain_until(ws, {"auto_ask"})
        assert first["question"] == "삼성전자 주가"
        _drain_until(ws, {"answer_done"})
        # 두 번째 발화(옆 사람): '아 맞다' → 질문 형식 없음 → 자동 질문 없음.
        # 질문이 '삼성전자 주가 아 맞다'가 되어서도 안 된다.
        ws.send_bytes(tone_pcm(0.6, amp=20_000) + silence_pcm(1.2))
        _drain_until(ws, {"final"})
        time.sleep(FAST * 4)
        assert asker.calls == 1, "두 번째 발화에 자동 질문이 갔다"
        ws.send_text("stop")


def test_evidence_mode_and_explicit_ask_skip_gate():
    """회의 근거 모드와 명시적 ask는 게이트를 거치지 않는다(AC-5)."""
    asker = FakeAsker()
    # 근거 모드: 질문 형식이 '회의를 시작합니다'에도 자동 질문이 온다(기존 동작).
    client = _client(FAST, asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})  # 기본 모드 = evidence
        ws.receive_json()
        _say_and_stop(ws)
        _drain_until(ws, {"auto_ask"})  # 게이트 없이 자동 질문
        _drain_until(ws, {"answer_done"})
        assert asker.calls == 1
        ws.send_text("stop")

    # 명시적 ask: 자유대화여도 게이트를 거치지 않는다(사용자가 직접 보낸 것).
    asker = FakeAsker()
    client = _client(0.0, asker)  # auto off
    with client.websocket_connect("/stream") as ws:
        _hello_chat(ws)
        ws.send_json({"type": "ask", "question": "회의를 시작합니다"})
        done = _drain_until(ws, {"answer_done"})
        assert done["status"] == "answered"
        assert asker.calls == 1
        ws.send_text("stop")


# ----------------------------------------------------------------- AC-1


def test_silence_triggers_auto_ask():
    """말하고 침묵 N초 → 마지막 final이 자동 질문이 되고 auto_ask=true로 답이 온다."""
    asker = FakeAsker()
    client = _client(FAST, asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_and_stop(ws)

        # 침묵(프레임 안 보냄) → 워치가 트리거한다
        auto = _drain_until(ws, {"auto_ask"})
        assert auto["type"] == "auto_ask"
        assert auto["question"] == "회의를 시작합니다"  # 마지막 final 전사문

        # 그 질문에 대한 답변은 auto_ask 표시가 붙어 온다
        first = _drain_until(ws, {"answer_evidence", "answer_delta"})
        assert first.get("auto_ask") is True
        done = _drain_until(ws, {"answer_done"})
        assert done["auto_ask"] is True
        assert done["status"] == "answered"
        assert asker.calls == 1  # 모델은 자동 질문 한 번만 불렀다


def test_explicit_ask_frames_keep_no_auto_flag():
    """명시적 ask에는 auto_ask 표시가 없다(기존 프레임과 구별)."""
    asker = FakeAsker()
    client = _client(0.0, asker)  # auto off — 명시적 ask만
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_and_stop(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        for _ in range(10):
            message = ws.receive_json()
            if message["type"] in {"answer_evidence", "answer_delta", "answer_done"}:
                assert "auto_ask" not in message
            if message["type"] == "answer_done":
                assert message["status"] == "answered"
                break
        ws.send_text("stop")


# ----------------------------------------------------------------- AC-2


def test_speech_during_silence_cancels_auto_ask():
    """침묵 타이머 중 말을 이으면 재시작돼(아직) 자동 질문이 안 된다."""
    asker = FakeAsker()
    client = _client(FAST, asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
        assert ws.receive_json()["type"] == "final"
        # final 직후(타이머 시작)에 바로 다시 말하기 시작 → pending → 재시작
        ws.send_bytes(tone_pcm(0.6, amp=20_000))
        # final 직후이므로 워치가 다음 틱에 봐도 경과 < FAST — 트리거 안 됨.
        # 그 뒤엔 발화 pending이라 재시작돼 침묵이 안 쌓인다.
        time.sleep(FAST + 1.0)  # 워치 여러 틱이 지난다
        assert asker.calls == 0, "발화 재개에도 자동 질문이 트리거됐다"
        ws.send_text("stop")


def test_no_retrigger_while_answer_in_progress():
    """답변이 진행 중이면(동시 1개) 새 전사문이 나와도 자동 질문이 겹치지 않는다.

    첫 답변이 2초 걸리는 동안 새로운 발화(새 전사문)가 확정된다. 그새 자동
    질문이 겹치는 것은 허용하지 않으므로 두 번째 질문은 첫 답변이 끝나
    **이후**에만 시작해야 한다.
    """

    class TimedAsker(FakeAsker):
        def __init__(self):
            super().__init__()
            self.started_at = []

        def stream_generate(self, system, prompt):
            self.started_at.append(time.monotonic())
            yield "느린"
            time.sleep(2.0)  # 답변이 침묵 시간보다 오래 걸린다
            yield " 답"

    asker = TimedAsker()
    client = _client(FAST, asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_and_stop(ws)
        _drain_until(ws, {"auto_ask"})  # 첫 자동 질문
        # auto_ask 프레임은 답변 태스크 시작 **전**에 가므로 모델 호출을 기다린다.
        deadline = time.time() + 5
        while time.time() < deadline and len(asker.started_at) < 1:
            time.sleep(0.05)
        assert len(asker.started_at) == 1
        # 첫 답변 진행 중(2초)에 새 발화 → 새 전사문
        ws.send_bytes(tone_pcm(0.6) + silence_pcm(1.2))
        _drain_until(ws, {"final"})
        # 첫 답변 완료(≈2초)를 기다린다
        time.sleep(3.0)
        assert len(asker.started_at) >= 2, "첫 답변 후 새 전사문에 자동 질문이 없다"
        # 두 번째는 첫 번째가 **끝난 뒤**(2초 후)에야 시작 — 진행 중 겹침 없음
        gap = asker.started_at[1] - asker.started_at[0]
        assert gap >= 1.9, f"답변 진행 중에 자동 질문이 겹쳤다(gap={gap:.2f}s)"
        ws.send_text("stop")


def test_same_transcript_not_asked_twice():
    """같은 전사문은 자동 질문이 한 번만 — 침묵이 더 이어져도 다시 물지 않는다."""
    asker = FakeAsker()
    client = _client(FAST, asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_and_stop(ws)
        _drain_until(ws, {"auto_ask"})
        _drain_until(ws, {"answer_done"})
        # 답변이 끝나도 전사문은 그대로 — 워치가 계속 봐도 재질문 금지
        time.sleep(FAST * 4)
        assert asker.calls == 1, "같은 전사문에 자동 질문이 두 번 이상 갔다"
        ws.send_text("stop")


# ----------------------------------------------------------------- AC-3


def test_disabled_when_zero_keeps_explicit_ask_only():
    """VT_LIVE_AUTO_ASK_S=0이면 침묵을 두어도 자동 질문이 없다(기존 동작)."""
    asker = FakeAsker()
    client = _client(0.0, asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_and_stop(ws)
        time.sleep(FAST * 4)  # 워치가 돌았을 충분한 침묵
        assert asker.calls == 0, "off 상태인데 자동 질문이 갔다"

        # 명시적 ask는 그대로 동작한다
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        done = _drain_until(ws, {"answer_done"})
        assert done["status"] == "answered"
        ws.send_text("stop")
    assert asker.calls == 1


def test_empty_session_never_auto_asks():
    """전사(발화)가 없으면 아무리 침묵을 둬도 자동 질문이 없다(빈 세션 안전)."""
    asker = FakeAsker()
    client = _client(FAST, asker)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        time.sleep(FAST * 4)
        assert asker.calls == 0, "전사가 없는 세션에 자동 질문이 갔다"
        ws.send_text("stop")
