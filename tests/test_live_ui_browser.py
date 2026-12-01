"""실시간 대화 UI 브라우저 통합 검증(Issue #30 AC-1·AC-2).

Chromium headless에서 /live를 열고, WebSocket과 getUserMedia만 가짜로 대치한
뒤 프레임(ready·answer_delta·answer_audio)이 화면에 렌더되는지, 질문 입력이
WS ask 프레임으로 나가는지 확인한다. 서버의 전사·답변 엔진은 가짜를 쓴다.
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
  window.WebSocket = class FakeWS {
    static OPEN = 1;
    constructor(url) {
      this.readyState = 0;
      this.url = url;
      setTimeout(() => {
        this.readyState = 1;
        this.onopen && this.onopen();
        this.onmessage && this.onmessage({ data: JSON.stringify({ type: "ready", session_id: "sess-fake" }) });
      }, 10);
    }
    send(data) {
      window.__wsSends.push(data);
      if (typeof data === "string" && data.startsWith("{")) {
        const msg = JSON.parse(data);
        if (msg.type === "ask") {
          const fire = (obj) => setTimeout(() => this.onmessage && this.onmessage({ data: JSON.stringify(obj) }), 5);
          fire({ type: "answer_delta", id: "t1", text: "회의를 " });
          fire({ type: "answer_delta", id: "t1", text: "예산으로 시작했습니다." });
          fire({ type: "answer_done", id: "t1", status: "answered", answer: "회의를 예산으로 시작했습니다." });
          fire({ type: "answer_audio", id: "t1", url: "/files/tts/fake.wav" });
        }
      }
    }
    close() { this.readyState = 3; this.onclose && this.onclose(); }
  };
  window.__micClicks = 0;
  navigator.mediaDevices.getUserMedia = () =>
    Promise.resolve({ getTracks: () => [{ stop() {} }] });
  window.AudioContext = class FakeAC {
    constructor() { this.state = "running"; }
    resume() { return Promise.resolve(); }
    createMediaStreamSource() { return { connect() {} }; }
    createScriptProcessor() { return { connect() {}, disconnect() {}, set onaudioprocess(v) {} }; }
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

        # 마이크 버튼 → GUM 호출 + 상태 변경
        page.click("#mic")
        page.wait_for_function("document.getElementById('status').textContent.includes('들리고')")
        assert "들리고" in page.locator("#status").inner_text()

        # 질문 → WS ask 프레임, 답변 스트리밍 + 음성 재생 시도까지 렌더
        page.fill("#q", "예산은 얼마였어?")
        page.click("#send")
        page.wait_for_function("window.__wsSends.some(s => typeof s === 'string' && s.includes('question'))")
        sends = page.evaluate("window.__wsSends")
        asked = [json.loads(s) for s in sends if isinstance(s, str) and s.startswith("{")]
        assert any(m.get("type") == "ask" and m.get("question") == "예산은 얼마였어?" for m in asked)

        page.wait_for_selector("#ans-t1")
        assert "회의를 예산으로 시작했습니다." in page.locator("#ans-t1").inner_text()
        page.wait_for_selector("#ans-t1 .tts")  # answer_audio → 재생 시도 표시
        browser.close()
