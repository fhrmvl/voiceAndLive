"""긴 파일 구간 처리와 진행률(AC-3), 실패 경로."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voicetotext.api import create_app

from conftest import FakeEngine, make_tone
from test_api import make_settings, upload, wait_done


@pytest.fixture
def client(tmp_path):
    settings = make_settings(tmp_path, chunk_seconds=1)
    app = create_app(settings, engine=FakeEngine("구간텍스트"))
    with TestClient(app) as c:
        yield c


def test_long_file_is_split_and_finishes_at_100(client, tmp_path):
    # 5초를 1초 구간으로 나누면 5구간 — 진행률이 여러 번 갱신된다
    audio = make_tone(tmp_path / "long.wav", seconds=5.0)
    job_id = upload(client, audio).json()["id"]

    seen_progress = set()
    deadline = time.time() + 60
    final = {}
    while time.time() < deadline:
        final = client.get(f"/jobs/{job_id}").json()
        seen_progress.add(final["progress"])
        if final["state"] in ("done", "failed"):
            break
        time.sleep(0.05)

    assert final["state"] == "done", final
    assert final["progress"] == 100
    assert len(seen_progress) > 1, seen_progress


def test_engine_failure_marks_job_failed(tmp_path):
    class BrokenEngine(FakeEngine):
        def transcribe(self, wav_path: Path) -> str:
            raise RuntimeError("엔진 폭발")

    settings = make_settings(tmp_path)
    app = create_app(settings, engine=BrokenEngine())
    with TestClient(app) as c:
        audio = make_tone(tmp_path / "a.wav", seconds=1.0)
        job_id = upload(c, audio).json()["id"]
        final = wait_done(c, job_id)
        assert final["state"] == "failed"
        assert "엔진 폭발" in final["error"]
        assert c.get(f"/jobs/{job_id}/transcript").status_code == 409
