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
