"""내보내기(Issue #11) — SRT·WebVTT·TXT·JSON.

AC-1(네 형식), AC-2(화자 라벨 포함), AC-3(시각 형식·골든 파일 바이트 일치),
AC-4(라벨 이름 변경 반영)를 회귀 검사한다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import FakeEngine, make_tone

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext.export import (
    FORMATS,
    filename_for,
    format_info,
    is_supported,
    render,
    srt_time,
    to_json,
    to_srt,
    to_txt,
    to_vtt,
    vtt_time,
)
from voicetotext.jobs import Job

GOLDEN = Path(__file__).parent / "golden"

SEGMENTS = [
    {"start": 0.0, "end": 2.34, "text": "안녕하세요 오늘 회의를 시작하겠습니다", "speaker": "화자1"},
    {"start": 2.9, "end": 5.1, "text": "네 자료 먼저 공유드릴게요", "speaker": "화자2"},
    {"start": 65.0, "end": 67.5, "text": "다음 주에 다시 확인하죠", "speaker": "화자1"},
]


def make_job(**kwargs) -> Job:
    job = Job(id="job-1", filename="meeting.wav")
    job.state = "done"
    job.segments = [dict(s) for s in kwargs.pop("segments", SEGMENTS)]
    job.transcript = " ".join(s["text"] for s in job.segments)
    job.speaker_labels = kwargs.pop("labels", {})
    for key, value in kwargs.items():
        setattr(job, key, value)
    return job


# --- 시각 형식(AC-3) --------------------------------------------------------


def test_srt_time_uses_comma_and_vtt_uses_dot():
    assert srt_time(0.0) == "00:00:00,000"
    assert srt_time(1.2345) == "00:00:01,234"  # 반올림
    assert srt_time(3661.001) == "01:01:01,001"
    assert vtt_time(3661.001) == "01:01:01.001"


def test_times_are_clamped_and_zero_padded():
    assert srt_time(-5) == "00:00:00,000"
    assert srt_time(59.999) == "00:00:59,999"  # 반올림이 초를 넘긴다
    assert srt_time(9.05) == "00:00:09,050"


# --- 골든 파일(AC-3) -------------------------------------------------------


@pytest.mark.parametrize("fmt", ["srt", "vtt", "txt"])
def test_golden_files_match_byte_for_byte(fmt):
    expected = (GOLDEN / f"sample.{fmt}").read_text(encoding="utf-8")
    assert render(fmt, make_job()) == expected


@pytest.mark.parametrize("fmt", ["srt", "vtt", "txt"])
def test_output_is_deterministic(fmt):
    assert render(fmt, make_job()) == render(fmt, make_job())


# --- 형식 규칙 ------------------------------------------------------------


def test_srt_structure():
    body = to_srt(SEGMENTS)
    blocks = body.strip().split("\n\n")
    assert len(blocks) == 3
    assert blocks[0].splitlines()[0] == "1"
    assert "-->" in blocks[0].splitlines()[1]
    assert body.endswith("\n")
    assert "WEBVTT" not in body


def test_vtt_structure():
    body = to_vtt(SEGMENTS)
    assert body.startswith("WEBVTT\n")
    assert "-->" in body
    assert "," not in body.split("-->")[1].split("\n")[0]  # VTT는 쉼표를 쓰지 않는다


def test_empty_transcript_gives_empty_output_not_crash():
    assert to_srt([]) == ""
    assert to_txt([]) == ""
    assert to_vtt([]) == "WEBVTT\n\n"


def test_blank_segments_are_skipped():
    body = to_srt([{"start": 0, "end": 1, "text": "  "}, {"start": 1, "end": 2, "text": "남는 문장"}])
    assert "남는 문장" in body
    assert body.count("-->") == 1
    assert body.splitlines()[0] == "1"  # 번호가 비지 않는다


def test_end_before_start_is_clamped():
    body = to_srt([{"start": 5.0, "end": 4.0, "text": "뒤집힌 구간"}])
    assert "00:00:05,000 --> 00:00:05,000" in body


# --- 화자 라벨(AC-2·AC-4) -------------------------------------------------


def test_speaker_labels_are_included():
    body = to_srt(SEGMENTS)
    assert "화자1: 안녕하세요" in body
    assert "화자2: 네 자료" in body


def test_renamed_labels_are_used():
    labels = {"화자1": "김민수", "화자2": "이서연"}
    body = to_srt(SEGMENTS, labels)
    assert "김민수: 안녕하세요" in body
    assert "이서연: 네 자료" in body
    assert "화자1:" not in body


def test_segments_without_speaker_have_no_prefix():
    body = to_srt([{"start": 0, "end": 1, "text": "화자 없는 문장"}])
    assert body.splitlines()[2] == "화자 없는 문장"


# --- JSON(AC-4) -----------------------------------------------------------


def test_json_carries_segments_speakers_and_language():
    job = make_job(language="ko", labels={"화자1": "김민수"})
    job.words = [{"word": "안녕하세요", "start": 0.0, "end": 1.0}]
    payload = json.loads(to_json(job))
    assert payload["language"] == "ko"
    assert payload["id"] == "job-1"
    assert payload["segments"][0]["speaker"] == "화자1"
    assert payload["segments"][0]["speaker_name"] == "김민수"
    assert payload["segments"][1]["speaker_name"] == "화자2"  # 이름 없으면 코드 그대로
    assert payload["words"][0]["word"] == "안녕하세요"
    assert len(payload["speakers"]) == 2


def test_json_is_sorted_and_stable():
    text = to_json(make_job())
    assert text.endswith("\n")
    assert list(json.loads(text)) == sorted(json.loads(text))
    assert to_json(make_job()) == text


def test_json_round_trips_non_ascii():
    payload = json.loads(to_json(make_job()))
    assert payload["segments"][0]["text"] == SEGMENTS[0]["text"]


# --- 형식 등록 ------------------------------------------------------------


def test_formats_and_mime_types():
    assert set(FORMATS) == {"srt", "vtt", "txt", "json"}
    assert format_info("SRT")["mime"] == "application/x-subrip"
    assert format_info("vtt")["mime"].startswith("text/vtt")
    assert is_supported("json") and not is_supported("docx")
    assert filename_for("abc", "srt") == "transcript-abc.srt"


def test_unknown_format_raises():
    with pytest.raises(ValueError):
        format_info("docx")
    with pytest.raises(ValueError):
        render("docx", make_job())


# --- HTTP 경로 ------------------------------------------------------------


def wait_done(client, job_id, timeout: float = 30.0) -> dict:
    import time

    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        last = client.get(f"/jobs/{job_id}").json()
        if last["state"] in ("done", "failed"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"job이 끝나지 않았다: {last}")


def upload(client, wav, **extra):
    return client.post(
        "/jobs",
        files={"file": (wav.name, wav.read_bytes(), "audio/wav")},
        data=extra,
    )


def test_export_endpoint_serves_each_format(tmp_path):
    settings = Settings(work_dir=str(tmp_path / "work"), engine="faster-whisper")
    client = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
        create_app(settings, engine=FakeEngine())
    )
    response = upload(client, make_tone(tmp_path / "clip.wav", seconds=2.0))
    job_id = response.json()["id"]
    assert wait_done(client, job_id)["state"] == "done"

    for fmt, mime in (("srt", "application/x-subrip"), ("vtt", "text/vtt"), ("txt", "text/plain")):
        got = client.get(f"/jobs/{job_id}/export/{fmt}")
        assert got.status_code == 200, got.text
        assert got.headers["content-type"].startswith(mime)
        assert f"transcript-{job_id}.{fmt}" in got.headers["content-disposition"]
        assert got.text.strip()

    got_json = client.get(f"/jobs/{job_id}/export/json")
    assert got_json.status_code == 200
    assert json.loads(got_json.text)["id"] == job_id


def test_export_is_byte_identical_across_calls(tmp_path):
    settings = Settings(work_dir=str(tmp_path / "work"), engine="faster-whisper")
    client = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
        create_app(settings, engine=FakeEngine())
    )
    job_id = upload(client, make_tone(tmp_path / "clip.wav", seconds=2.0)).json()["id"]
    wait_done(client, job_id)
    first = client.get(f"/jobs/{job_id}/export/srt")
    second = client.get(f"/jobs/{job_id}/export/srt")
    assert first.content == second.content
    assert first.headers["x-content-sha256"] == second.headers["x-content-sha256"]


def test_export_unknown_format_is_415(tmp_path):
    settings = Settings(work_dir=str(tmp_path / "work"), engine="faster-whisper")
    client = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
        create_app(settings, engine=FakeEngine())
    )
    job_id = upload(client, make_tone(tmp_path / "clip.wav", seconds=1.0)).json()["id"]
    wait_done(client, job_id)
    assert client.get(f"/jobs/{job_id}/export/docx").status_code == 415


def test_export_unknown_job_is_404(tmp_path):
    settings = Settings(work_dir=str(tmp_path / "work"), engine="faster-whisper")
    client = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
        create_app(settings, engine=FakeEngine())
    )
    assert client.get("/jobs/nope/export/srt").status_code == 404


def finished_client(tmp_path, segments=None):
    """전사까지 끝낸 클라이언트와 job id를 준다. 세그먼트는 직접 넣어 화자 결과를 흉내낸다."""
    from fastapi.testclient import TestClient

    app = create_app(Settings(work_dir=str(tmp_path / "work"), engine="faster-whisper"), engine=FakeEngine())
    client = TestClient(app)
    job_id = upload(client, make_tone(tmp_path / "clip.wav", seconds=2.0)).json()["id"]
    assert wait_done(client, job_id)["state"] == "done"
    if segments is not None:
        app.state.store.update(job_id, segments=[dict(s) for s in segments])
    return client, job_id


def test_renamed_speakers_flow_into_export(tmp_path):
    """AC-4: 이름을 바꾸면 내보내기 파일에 그 이름이 쓰인다."""
    client, job_id = finished_client(tmp_path, SEGMENTS)

    before = client.get(f"/jobs/{job_id}/export/srt").text
    assert "화자1: " in before

    renamed = client.patch(f"/jobs/{job_id}/speakers", json={"labels": {"화자1": "김민수"}})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["speakers"][0]["label"] == "김민수"

    after = client.get(f"/jobs/{job_id}/export/srt").text
    assert "김민수: " in after
    assert "화자1: " not in after
    # 나머지 화자는 그대로다.
    assert "화자2: " in after


def test_rename_speakers_body_needs_labels_key(tmp_path):
    """본문을 맨 dict로 보내면 422와 함께 무엇이 빠졌는지 알려 준다."""
    client, job_id = finished_client(tmp_path, SEGMENTS)
    bare = client.patch(f"/jobs/{job_id}/speakers", json={"화자1": "김민수"})
    assert bare.status_code == 422
    assert "labels" in bare.text
    assert "화자1: " in client.get(f"/jobs/{job_id}/export/srt").text


def test_rename_unknown_speaker_is_422(tmp_path):
    client, job_id = finished_client(tmp_path, SEGMENTS)
    got = client.patch(f"/jobs/{job_id}/speakers", json={"labels": {"화자9": "없는 사람"}})
    assert got.status_code == 422
    assert "화자9" in got.text


def test_rename_blank_label_is_422(tmp_path):
    client, job_id = finished_client(tmp_path, SEGMENTS)
    assert client.patch(f"/jobs/{job_id}/speakers", json={"labels": {"화자1": "  "}}).status_code == 422
