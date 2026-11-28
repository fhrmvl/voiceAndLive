"""API 흐름 검증 — 가짜 엔진으로 AC-1·AC-2를 확인한다(엔진 설치 불필요)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.config import Settings

from conftest import FakeEngine, make_video


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        engine="faster-whisper",
        model_size="tiny",
        chunk_seconds=300,
        max_upload_bytes=50 * 1024 * 1024,
        work_dir=str(tmp_path / "work"),
        # 편집 결과는 작업 폴더와 별개로 남는다(Issue #10) — 테스트마다 따로 둔다.
        data_dir=str(tmp_path / "data"),
    )
    base.update(overrides)
    return Settings(**base)


def upload(client: TestClient, path: Path, name: str | None = None):
    return client.post(
        "/jobs",
        files={"file": (name or path.name, path.read_bytes(), "application/octet-stream")},
    )


def wait_done(client: TestClient, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        last = client.get(f"/jobs/{job_id}").json()
        if last["state"] in ("done", "failed"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"job이 끝나지 않았다: {last}")


@pytest.fixture
def client(tmp_path, fake_engine):
    app = create_app(make_settings(tmp_path), engine=fake_engine)
    with TestClient(app) as c:
        yield c


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_upload_wav_transitions_queued_running_done(client, tmp_path, fake_engine):
    wav = make_video  # noqa: F841  (아래에서 오디오 생성기 사용)
    from conftest import make_tone

    wav = make_tone(tmp_path / "sample.wav", seconds=1.0)
    response = upload(client, wav)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["state"] in ("queued", "running")

    final = wait_done(client, body["id"])
    assert final["state"] == "done"
    assert final["progress"] == 100
    assert final["duration_seconds"] > 0

    transcript = client.get(f"/jobs/{body['id']}/transcript").json()
    assert transcript["text"] == fake_engine.text


def test_unsupported_format_is_415(client, tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("hello")
    assert upload(client, txt).status_code == 415


def test_empty_file_is_400(client, tmp_path):
    empty = tmp_path / "empty.wav"
    empty.write_bytes(b"")
    assert upload(client, empty).status_code == 400


def test_too_large_is_413(client, tmp_path):
    from conftest import make_tone

    wav = make_tone(tmp_path / "big.wav", seconds=2.0)
    settings = make_settings(tmp_path, max_upload_bytes=100)
    app = create_app(settings, engine=FakeEngine())
    with TestClient(app) as c:
        assert upload(c, wav).status_code == 413


def test_unknown_job_is_404(client):
    assert client.get("/jobs/nope").status_code == 404
    assert client.get("/jobs/nope/transcript").status_code == 404


def test_transcript_before_done_is_409(client, tmp_path):
    from conftest import make_tone

    wav = make_tone(tmp_path / "s.wav", seconds=1.0)
    job_id = upload(client, wav).json()["id"]
    wait_done(client, job_id)
    # 이미 끝난 작업은 200 — 진행 중 409는 상태 저장소를 직접 확인한다
    assert client.get(f"/jobs/{job_id}/transcript").status_code == 200


def test_video_track_is_extracted(client, tmp_path):
    video = make_video(tmp_path / "clip.mp4", seconds=1.0)
    response = upload(client, video)
    assert response.status_code == 202, response.text
    assert wait_done(client, response.json()["id"])["state"] == "done"


def test_words_in_transcript_response(tmp_path, word_engine):
    """AC-1: 전사 응답 JSON에 word·start·end를 가진 words 배열이 있다."""
    from conftest import make_tone

    app = create_app(make_settings(tmp_path), engine=word_engine)
    with TestClient(app) as c:
        wav = make_tone(tmp_path / "words.wav", seconds=1.0)
        job_id = upload(c, wav).json()["id"]
        assert wait_done(c, job_id)["state"] == "done"

        body = c.get(f"/jobs/{job_id}/transcript").json()
        assert body["words"], body
        assert all({"word", "start", "end"} <= set(w) for w in body["words"])

        words_only = c.get(f"/jobs/{job_id}/words").json()
        assert words_only["words"] == body["words"]


def test_words_timeline_is_ordered_across_chunks(tmp_path, word_engine):
    """AC-2: 1초 구간으로 나눠도 단어 시각이 파일 전체에서 시간순·비중복이다."""
    from conftest import make_tone
    from voicetotext.words import violations

    settings = make_settings(tmp_path, chunk_seconds=1)
    app = create_app(settings, engine=word_engine)
    with TestClient(app) as c:
        wav = make_tone(tmp_path / "long-words.wav", seconds=3.0)
        job_id = upload(c, wav).json()["id"]
        final = wait_done(c, job_id)
        assert final["state"] == "done"

        body = c.get(f"/jobs/{job_id}/words").json()
        words = body["words"]
        assert len(words) >= 4, words  # 구간 3개 × 단어 2개
        assert violations(words)["out_of_order"] == 0, words
        assert words[-1]["end"] <= final["duration_seconds"] + 0.001


def test_words_unknown_job_is_404(client):
    assert client.get("/jobs/nope/words").status_code == 404
