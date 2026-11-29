"""전사 끝나면 회의 정리 자동 생성 + 보관함 기록 회의 정리 검증 (2026-11-29).

- 업로드에 ``auto_summary=1`` → 전사가 끝나면 **요약 버튼을 안 눌러도**
  ``summary.json``이 생긴다(모델 실패는 전사 결과를 해치지 않는다).
- ``POST /recordings/{id}/summarize`` — 보관함 기록을 회의 정리로 만든다.
- UI: 업로드 화면에 "회의 정리 자동" 체크, 보관함 목록에 "회의 정리" 버튼.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import FakeEngine
from test_summarize import SEGMENTS, FakeSummarizer, wait_done

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext.summarize import SummaryError


def make_app(tmp_path, monkeypatch, summarizer=None):
    """전사(가짜 엔진) + 회의 정리(주입)가 되는 앱."""
    import voicetotext.summarize as summarize_module

    if summarizer is not None:
        monkeypatch.setattr(summarize_module, "build_summarizer", lambda settings: summarizer)
    settings = Settings(
        work_dir=str(tmp_path / "work"),
        data_dir=str(tmp_path / "data"),
        engine="faster-whisper",
        summarizer="none",
    )
    return TestClient(create_app(settings, engine=FakeEngine(), summarizer=summarizer)), settings


def upload_and_done(client, tmp_path, auto_summary: str | None = None) -> str:
    from conftest import make_tone

    data = {"auto_summary": auto_summary} if auto_summary is not None else {}
    response = client.post(
        "/jobs",
        files={"file": ("clip.wav", make_tone(tmp_path / "clip.wav", seconds=1.0).read_bytes(), "audio/wav")},
        data=data,
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    assert wait_done(client, job_id)["state"] == "done"
    return job_id


def put_segments(client, job_id) -> None:
    """요약이 쓸 세그먼트를 작업에 넣는다(가짜 엔진은 세그먼트를 안 준다)."""
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")


# --- 전사 끝나면 자동 회의 정리 ---------------------------------------------


def test_auto_summary_after_transcription(tmp_path, monkeypatch):
    summarizer = FakeSummarizer()
    client, settings = make_app(tmp_path, monkeypatch, summarizer)
    job_id = upload_and_done(client, tmp_path, auto_summary="1")
    put_segments(client, job_id)

    assert summarizer.prompts, "전사 끝나면 바로 정리를 만들어야 한다"
    summary_path = Path(settings.data_dir) / job_id / "summary.json"
    assert summary_path.exists()
    saved = json.loads(summary_path.read_text(encoding="utf-8"))
    assert saved["summary"]["source_kind"] == "job"


def test_no_auto_summary_by_default(tmp_path, monkeypatch):
    summarizer = FakeSummarizer()
    client, _ = make_app(tmp_path, monkeypatch, summarizer)
    job_id = upload_and_done(client, tmp_path)
    put_segments(client, job_id)

    assert summarizer.prompts == [], "체크 안 하면 자동으로 정리를 만들면 안 된다"


def test_auto_summary_failure_does_not_fail_job(tmp_path, monkeypatch):
    class Broken:
        name = "broken"
        model = "broken-1"

        def generate(self, system, prompt):
            raise SummaryError("모델 없음")

    client, _ = make_app(tmp_path, monkeypatch, Broken())
    job_id = upload_and_done(client, tmp_path, auto_summary="1")
    put_segments(client, job_id)

    info = client.get(f"/jobs/{job_id}").json()
    assert info["state"] == "done", "정리를 못 만들어도 전사 결과는 유효해야 한다"
    assert "summary_error" in info


def test_manual_summarize_after_auto_does_not_refuse(tmp_path, monkeypatch):
    summarizer = FakeSummarizer()
    client, _ = make_app(tmp_path, monkeypatch, summarizer)
    job_id = upload_and_done(client, tmp_path, auto_summary="1")
    put_segments(client, job_id)
    assert summarizer.prompts

    response = client.post(f"/jobs/{job_id}/summarize")
    assert response.status_code == 200, response.text
    assert len(summarizer.prompts) > 1, "자동 정리 이후에도 수동은 다시 만들어야 한다"


# --- 보관함 기록 회의 정리 ---------------------------------------------------


def test_recording_summarize_endpoint(tmp_path, monkeypatch):
    summarizer = FakeSummarizer()
    client, _ = make_app(tmp_path, monkeypatch, summarizer)
    job_id = upload_and_done(client, tmp_path)
    put_segments(client, job_id)

    response = client.post(f"/recordings/{job_id}/summarize")
    assert response.status_code == 200, response.text
    body = response.json()
    assert summarizer.prompts
    assert body["source_kind"] == "recording"
    assert body["source"]["recording_id"] == job_id
    # 만든 정리를 다시 읽을 수 있다.
    assert client.get(f"/recordings/{job_id}/summary").status_code == 200


def test_recording_summarize_missing_recording(tmp_path, monkeypatch):
    client, _ = make_app(tmp_path, monkeypatch, FakeSummarizer())
    assert client.post("/recordings/does-not-exist/summarize").status_code == 404


def test_recording_summary_not_created_yet(tmp_path, monkeypatch):
    client, _ = make_app(tmp_path, monkeypatch, FakeSummarizer())
    job_id = upload_and_done(client, tmp_path)
    assert client.get(f"/recordings/{job_id}/summary").status_code == 404


def test_recording_summarize_reuses_previous(tmp_path, monkeypatch):
    summarizer = FakeSummarizer()
    client, _ = make_app(tmp_path, monkeypatch, summarizer)
    job_id = upload_and_done(client, tmp_path)
    put_segments(client, job_id)

    assert client.post(f"/recordings/{job_id}/summarize").status_code == 200
    calls = len(summarizer.prompts)
    assert client.post(f"/recordings/{job_id}/summarize").status_code == 200
    assert len(summarizer.prompts) == calls, "만든 정리가 있으면 모델을 다시 부르지 않는다"


# --- UI ------------------------------------------------------------------


def test_upload_page_has_auto_summary_option():
    page = Path("src/voicetotext/web/index.html").read_text(encoding="utf-8")
    assert 'name="auto_summary"' in page
    assert "회의 정리" in page
    assert "showSummary" in page


def test_library_page_has_summary_button():
    page = Path("src/voicetotext/web/library.html").read_text(encoding="utf-8")
    assert "회의 정리" in page
    assert "/summarize" in page
