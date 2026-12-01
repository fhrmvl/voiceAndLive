"""실시간 대화 UI 브라우저 통합 검증(Issue #30 AC-1·AC-2).

Chromium headless에서 /live를 열고, WebSocket과 getUserMedia만 가짜로 대치한
뒤 프레임(ready·final·auto_ask·answer_*)이 화면에 렌더되는지, 마이크 오디오가
WS 바이너리로 나가는지 확인한다. 질문 입력은 없다(Issue #34) — 말하면 서버가
침묵을 보고 스스로 묻는다. 서버의 전사·답변 엔진은 가짜를 쓴다.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import pytest  # noqa: E402

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

REPO = Path(__file__).parent.parent
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"

FAKE_WS_SCRIPT = """
(() => {
  window.__wsSends = [];
  window.__binarySends = 0;
  const fire = (ws, obj, ms) => setTimeout(() => ws.onmessage && ws.onmessage({ data: JSON.stringify(obj) }), ms);
  window.WebSocket = class FakeWS {
    static OPEN = 1;
    constructor(url) {
      this.readyState = 0;
      this.url = url;
      window.__lastWs = this;
      setTimeout(() => {
        this.readyState = 1;
        this.onopen && this.onopen();
        this.onmessage && this.onmessage({ data: JSON.stringify({ type: "ready", session_id: "sess-fake" }) });
      }, 10);
    }
    send(data) {
      window.__wsSends.push(data);
      if (typeof data !== "string") {   // 마이크 오디오(바이너리)
        window.__binaryBytes = (window.__binaryBytes || 0) + (data.byteLength || 0);
        window.__binaryCount = (window.__binaryCount || 0) + 1;
        return;
      }
      const msg = JSON.parse(data);
      if (msg.type !== "hello") return;
    }
    // 테스트가 "말했다"를 흉내 낸다 — 서버의 final → 자동 질문(침묵) → 답변 흐름.
    __speak() {
      fire(this, { type: "final", segment: { text: "회의는 예산으로 시작했습니다." } }, 5);
      fire(this, { type: "auto_ask", id: "t1", question: "회의는 예산으로 시작했습니다." }, 15);
      fire(this, { type: "answer_delta", id: "t1", text: "회의를 " }, 20);
      fire(this, { type: "answer_delta", id: "t1", text: "예산으로 시작했습니다." }, 25);
      fire(this, { type: "answer_done", id: "t1", status: "answered",
                   answer: "회의를 예산으로 시작했습니다.", auto_ask: true }, 30);
      fire(this, { type: "answer_sentence", id: "t1", seq: 0, text: "회의를 예산으로 시작했습니다.",
                   url: "/files/tts/fake.wav" }, 35);
    }
    close() { this.readyState = 3; this.onclose && this.onclose(); }
  };
  window.__lastWs = null;
  navigator.mediaDevices.getUserMedia = () =>
    Promise.resolve({ getTracks: () => [{ stop() {} }] });
  window.AudioContext = class FakeAC {
    constructor() { this.state = "running"; }
    resume() { return Promise.resolve(); }
    createMediaStreamSource() { return { connect() {} }; }
    createScriptProcessor() {
      window.__proc = { connect() {}, disconnect() {}, onaudioprocess: null };
      return window.__proc;
    }
  };
  window.webkitAudioContext = window.AudioContext;
})();
"""


@pytest.fixture(scope="module")
def server():
    data_dir = Path(tempfile.mkdtemp(prefix="votx-liveui-"))
    code = (
        f"import sys; sys.path[:0] = [{str(REPO / 'src')!r}, {str(REPO / 'tests')!r}]\n"
        "import uvicorn, voicetotext.api as api, voicetotext.config as cfg\n"
        f"settings = cfg.Settings(work_dir={str(data_dir / 'work')!r}, "
        f"data_dir={str(data_dir / 'data')!r}, vad='energy')\n"
        "from test_tts import FakeAsker, FakeEngine\n"
        f"app = api.create_app(settings=settings, engine=FakeEngine('t'), live_asker=FakeAsker())\n"
        f"uvicorn.run(app, host='127.0.0.1', port={PORT}, log_level='error')\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        cwd=str(REPO),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    import urllib.request

    for _ in range(60):
        try:
            urllib.request.urlopen(BASE + "/health", timeout=1)
            break
        except Exception:
            if proc.poll() is not None:
                raise RuntimeError("서버가 시작되지 않았습니다")
            time.sleep(0.5)
    else:
        proc.terminate()
        raise RuntimeError("서버 health 타임아웃")
    yield
    proc.terminate()
    proc.wait(timeout=10)


def test_live_page_browser_flow(server):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.add_init_script(FAKE_WS_SCRIPT)
        page.goto(BASE + "/live")
        page.wait_for_function("window.__wsSends !== undefined")

        # ready → 세션 id 표시
        page.wait_for_function("document.getElementById('sess').textContent === 'sess-fake'")

        # 마이크 버튼(대화 시작) → GUM 호출 + 상태 변경
        page.click("#mic")
        page.wait_for_function("document.getElementById('status').textContent.includes('들리고')")
        assert "들리고" in page.locator("#status").inner_text()
        # 마이크 오디오가 WS 바이너리로 나간다(16kHz PCM16)
        page.evaluate("""
          (() => {
            const p = window.__proc;
            if (!p || !p.onaudioprocess) return;
            const ch = new Float32Array(4096).fill(0.1);
            p.onaudioprocess({ inputBuffer: { getChannelData: () => ch } });
          })()
        """)
        page.wait_for_function("window.__binaryBytes > 0")
        assert page.evaluate("window.__binaryCount") == 1
        assert page.evaluate("window.__binaryBytes") == 4096 * 2  # Int16 프레임 하나

        # 말하면(final) 자동 질문 → 답변 스트리밍 + 음성 재생 시도까지 렌더
        assert page.locator("#q").count() == 0  # 질문 입력·버튼은 없다(Issue #34)
        page.evaluate("window.__lastWs.__speak()")
        page.wait_for_function(
            "document.getElementById('ans-t1') && "
            "document.getElementById('ans-t1').textContent.includes('회의를 예산으로 시작했습니다.')"
        )
        page.wait_for_selector("#ans-t1 .tts")  # answer_sentence → 재생 시도 표시
        browser.close()


# ---------------------------------------------------------------- Issue #36
# 재생 중단이 **오디오 자체**를 멈추는지 — 예전에는 큐만 비워서 이전 답변이
# 계속 울렸고, 새 답변 음성과 겹쳐 들렸다.

FAKE_AUDIO_SCRIPT = """
(() => {
  window.__audios = [];
  window.Audio = class FakeAudio {
    constructor(url) { this.url = url; this.paused = false; this.playing = false; window.__audios.push(this); }
    play() { this.playing = true; return Promise.resolve(); }
    pause() { this.paused = true; this.playing = false; }
  };
})();
"""


def _fire(page, frames, gap_ms=30):
    """가짜 WS로 서버 프레임을 순서대로 흘려보낸다."""
    page.evaluate(
        """([frames, gap]) => {
             const ws = window.__lastWs;
             frames.forEach((f, i) => setTimeout(
               () => ws.onmessage && ws.onmessage({ data: JSON.stringify(f) }), i * gap));
           }""",
        [frames, gap_ms],
    )


def _sentence(task_id, seq, text):
    return {"type": "answer_sentence", "id": task_id, "seq": seq, "text": text,
            "url": f"/files/tts/{task_id}-{seq}.wav"}


def test_new_answer_stops_previous_playback(server):
    """새 답변이 시작되면 이전 답변의 재생이 즉시 멈춘다(Issue #36 AC-1)."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.add_init_script(FAKE_WS_SCRIPT)
        page.add_init_script(FAKE_AUDIO_SCRIPT)
        page.goto(BASE + "/live")
        page.wait_for_function("document.getElementById('sess').textContent === 'sess-fake'")

        # 첫 답변: 문장 두 개가 큐에 들어가 첫 문장이 재생 중이다.
        _fire(page, [
            {"type": "answer_delta", "id": "a1", "text": "첫 답변입니다."},
            {"type": "answer_done", "id": "a1", "status": "answered", "answer": "첫 답변입니다."},
            _sentence("a1", 0, "첫 답변입니다."),
            _sentence("a1", 1, "이어집니다."),
        ])
        page.wait_for_function("window.__audios.length === 1")

        # 둘째 답변이 시작된다 — 첫 답변의 재생 중 오디오가 멈춰야 한다.
        _fire(page, [
            {"type": "answer_delta", "id": "a2", "text": "둘째 답변입니다."},
            _sentence("a2", 0, "둘째 답변입니다."),
        ])
        page.wait_for_function("window.__audios.length === 2")
        state = page.evaluate("window.__audios.map(a => ({u: a.url, p: a.playing, paused: a.paused}))")
        by_url = {s["u"]: s for s in state}
        assert by_url["/files/tts/a1-0.wav"]["paused"] is True, (
            "새 답변이 시작됐는데 이전 답변 오디오가 멈추지 않았다"
        )
        assert by_url["/files/tts/a2-0.wav"]["p"] is True, "새 답변 음성이 재생되지 않았다"
        # 멈춘 첫 답변의 남은 문장(늦게 도착)도 재생하지 않는다.
        count_before = page.evaluate("window.__audios.length")
        _fire(page, [_sentence("a1", 1, "이어집니다.")])
        page.wait_for_timeout(250)
        assert page.evaluate("window.__audios.length") == count_before, (
            "멈춘 답변의 늦은 문장이 재생됐다"
        )
        # 이전 답변 줄에는 중단 표시가 남는다
        assert "재생 중단" in page.inner_text("#ans-a1 .tts")
        browser.close()


def test_interrupt_stops_playing_audio_and_late_sentences(server):
    """answer_interrupted는 재생 중 오디오를 멈추고, 늦게 온 문장은 재생하지 않는다(Issue #36 AC-2·AC-3)."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.add_init_script(FAKE_WS_SCRIPT)
        page.add_init_script(FAKE_AUDIO_SCRIPT)
        page.goto(BASE + "/live")
        page.wait_for_function("document.getElementById('sess').textContent === 'sess-fake'")

        _fire(page, [
            {"type": "answer_delta", "id": "b1", "text": "재생 중인 답변입니다."},
            {"type": "answer_done", "id": "b1", "status": "answered", "answer": "재생 중인 답변입니다."},
            _sentence("b1", 0, "재생 중인 답변입니다."),
            _sentence("b1", 1, "아직 재생되지 않은 문장."),
        ])
        page.wait_for_function("window.__audios.length === 1")

        # 사용자가 말을 했다 — 재생 중 오디오가 즉시 멈춘다.
        _fire(page, [{"type": "answer_interrupted", "id": "b1"}])
        page.wait_for_function("document.getElementById('ans-b1').textContent.includes('재생 중단')")
        assert page.evaluate("window.__audios[0].paused") is True, (
            "answer_interrupted를 받았는데 재생 중 오디오가 멈추지 않았다"
        )

        # 늦게 도착한 문장(중단 전에 합성되던 것)은 재생하지 않는다.
        count_before = page.evaluate("window.__audios.length")
        _fire(page, [_sentence("b1", 2, "뒤늦게 도착한 문장.")])
        page.wait_for_timeout(300)
        assert page.evaluate("window.__audios.length") == count_before, (
            "중단된 답변의 문장이 뒤늦게 재생됐다"
        )
        # 큐도 비어 다음 답변에 영향이 없다
        assert "재생 중단" in page.inner_text("#ans-b1 .tts")
        browser.close()


# ---------------------------------------------------------------- Issue #40
# 답변 음성이 재생되면 마이크가 그 소리를 다시 받아 전사·질문에 섞이는
# **자기 되먹임 루프**. 재생 중에는 전송을 멈추고(AC-1), 사용자가 실제로
# 말하면(barge-in) 재생을 중단하고 전송을 재개한다(AC-2).

def _mic_frame(page, amplitude, times=1):
    """마이크 입력 프레임을 amplitude 크기로 흉내 낸다. send 수를 돌려준다."""
    return page.evaluate(
        """([amp, times]) => {
             const before = window.__binaryCount || 0;
             const p = window.__proc;
             const ch = new Float32Array(4096).fill(amp);
             for (let i = 0; i < times; i++) p.onaudioprocess({ inputBuffer: { getChannelData: () => ch } });
             return (window.__binaryCount || 0) - before;
           }""",
        [amplitude, times],
    )


def test_no_send_while_tts_playing(server):
    """재생 중에는 마이크 오디오를 서버에 보내지 않는다(Issue #40 AC-1)."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.add_init_script(FAKE_WS_SCRIPT)
        page.add_init_script(FAKE_AUDIO_SCRIPT)
        page.goto(BASE + "/live")
        page.wait_for_function("document.getElementById('sess').textContent === 'sess-fake'")
        page.click("#mic")
        page.wait_for_function("document.getElementById('status').textContent.includes('들리고')")

        # 재생이 없다 — 그대로 전송된다(회귀 방지)
        assert _mic_frame(page, 0.1) == 1
        assert page.evaluate("window.isPlaying()") is False

        # 답변 재생이 시작된다
        _fire(page, [
            {"type": "answer_delta", "id": "p1", "text": "재생 중인 답변입니다."},
            {"type": "answer_done", "id": "p1", "status": "answered", "answer": "재생 중인 답변입니다."},
            _sentence("p1", 0, "재생 중인 답변입니다."),
        ])
        page.wait_for_function("window.__audios.length === 1")
        assert page.evaluate("window.isPlaying()") is True

        # 재생 중 — TTS 자기 소리(AEC 잔향, 임계 미만)는 send가 안 된다(AC-1)
        assert _mic_frame(page, 0.02) == 0, "재생 중인데 마이크 오디오를 보냈다"
        assert _mic_frame(page, 0.02, times=5) == 0
        assert page.evaluate("window.__audios[0].paused") is False, "잔향에 재생이 멈췄다"

        # 사용자가 실제로 말하면(barge-in) — 임계 넘는 프레임이 연속 2개면
        # 재생을 중단하고 그 말부터 보낸다(AC-2). 1번째는 감지용(안 보냄).
        assert _mic_frame(page, 0.5) == 0, "barge-in 1번째 프레임은 보냈으면 안 된다"
        assert page.evaluate("window.__audios[0].paused") is False, "1개 프레임에 재생이 멈췄다"
        # 2번째 연속 — 재생 중단 + 그 말은 보내진다
        assert _mic_frame(page, 0.5) == 1, "barge-in 2번째 프레임에서 중단·전송이 안 됐다"
        page.wait_for_function("window.__audios[0].paused === true")
        assert page.evaluate("window.isPlaying()") is False, "barge-in에 재생이 멈추지 않았다"
        # 중단 후 — 보통 음성 크기만으로도 바로 전송된다
        assert _mic_frame(page, 0.1) == 1, "중단 후에도 전송이 재개되지 않았다"
        assert "재생 중단" in page.inner_text("#ans-p1 .tts")
        browser.close()


def test_barge_in_needs_two_consecutive_frames(server):
    """임계 넘는 프레임 하나(연속 두 개 아님)로는 재생이 안 멈춘다(Issue #40 AC-2)."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.add_init_script(FAKE_WS_SCRIPT)
        page.add_init_script(FAKE_AUDIO_SCRIPT)
        page.goto(BASE + "/live")
        page.wait_for_function("document.getElementById('sess').textContent === 'sess-fake'")
        page.click("#mic")
        page.wait_for_function("document.getElementById('status').textContent.includes('들리고')")

        _fire(page, [
            {"type": "answer_delta", "id": "n1", "text": "재생 중인 답변입니다."},
            _sentence("n1", 0, "재생 중인 답변입니다."),
        ])
        page.wait_for_function("window.__audios.length === 1")
        assert page.evaluate("window.isPlaying()") is True

        # 임계 넘는 프레임 **하나** — 카운트 1, 보냄도·중단도 안 되고(2연속 필요)
        assert _mic_frame(page, 0.5) == 0
        assert page.evaluate("window.__audios[0].paused") is False, "단 프레임에 재생이 멈췄다"
        # 이어서 작아지면 카운트가 리셋되어 재생은 계속된다
        assert _mic_frame(page, 0.01) == 0, "재생 중인데 보냈으면 안 된다"
        assert page.evaluate("window.__audios[0].paused") is False
        # 다시 임계 1개 — 다시 카운트 1부터(연속 두 개가 아니므로 중단 안 함)
        assert _mic_frame(page, 0.5) == 0
        assert page.evaluate("window.__audios[0].paused") is False
        browser.close()
