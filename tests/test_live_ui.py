"""실시간 대화 웹 UI(Issue #30) 검증.

AC-1: /live가 페이지를 제공한다(마이크·전사·질문·음성 요소 포함).
AC-4: 화면이 외부 리소스(CDN 등)를 참조하지 않는다 — 로컬·무료 원칙.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from test_tts import FakeAsker, FakeEngine  # noqa: E402

from voicetotext.api import create_app  # noqa: E402
from voicetotext.config import Settings  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def test_live_page_is_served():
    client = TestClient(create_app(settings=Settings(work_dir="/tmp/voicetotext-test", vad="energy")))
    res = client.get("/live")
    assert res.status_code == 200
    html = res.text
    assert "getUserMedia" in html
    assert "/stream" in html
    # 질문 입력 대신 마이크 하나로 대화한다(Issue #34).
    assert 'id="q"' not in html
    assert 'id="mic"' in html
    assert "JSON.stringify({ session_id: sessionId })" in html  # hello를 먼저 보낸다


def test_live_page_has_no_external_resources():
    client = TestClient(create_app(settings=Settings(work_dir="/tmp/voicetotext-test", vad="energy")))
    html = client.get("/live").text
    # http(s)로 시작하는 src/href(프로토콜 상대 // 포함)는 인터넷 의존이다.
    refs = re.findall(r'(?:src|href)\s*=\s*["\']([^\s"\']+)["\']', html)
    external = [r for r in refs if r.startswith(("http:", "https:", "//"))]
    assert not external, f"외부 리소스 참조: {external}"
