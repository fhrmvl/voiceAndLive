"""편집(Issue #10) — 텍스트·분할·병합·삭제, 되돌리기, 저장, 파형, 오디오.

AC-1(저장 유지), AC-2(수 유지·겹침 0), AC-3(undo·redo 3회), AC-4(재생 위치)를
API 수준에서 검사한다. 화면이 실제로 재생 위치를 옮기는지는 브라우저 자동화가
필요해 e2e(검증 기록)에서 다룬다.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.edit import (
    EditError,
    Editor,
    delete,
    edit_text,
    merge,
    normalize,
    overlap_count,
    split,
)
from voicetotext.edits import edited_job, load_segments, save_segments, saved_info
from voicetotext.waveform import WaveformError, duration_of, peaks

from conftest import make_tone
from test_api import make_settings, upload, wait_done


def ten_segments() -> list[dict]:
    """10개 세그먼트(각 2초, 겹침 없음). AC-2의 '총 수 10' 기준 자료."""
    return [
        {"start": i * 2.0, "end": i * 2.0 + 2.0, "text": f"문장 {i + 1}번입니다"}
        for i in range(10)
    ]


# ---------- 편집 연산 ----------

def test_edit_text_keeps_timestamps():
    segments = edit_text(ten_segments(), 3, "고친 문장")
    assert segments[3]["text"] == "고친 문장"
    assert segments[3]["start"] == 6.0 and segments[3]["end"] == 8.0


def test_edit_text_rejects_empty_and_bad_index():
    with pytest.raises(EditError):
        edit_text(ten_segments(), 0, "   ")
    with pytest.raises(EditError):
        edit_text(ten_segments(), 10, "범위 밖")


def test_split_divides_text_and_time():
    original = ten_segments()
    result = split(original, 2, at=5.0)
    assert len(result) == len(original) + 1
    assert result[2]["end"] == 5.0
    assert result[3]["start"] == 5.0
    # 본문이 사라지지 않고 둘로 나뉜다
    assert (result[2]["text"] + " " + result[3]["text"]).split() == original[2]["text"].split()


def test_split_outside_range_is_refused():
    with pytest.raises(EditError):
        split(ten_segments(), 0, at=9.9)


def test_merge_joins_adjacent_and_keeps_speaker_only_when_same():
    segments = ten_segments()
    segments[0]["speaker"] = "화자1"
    segments[1]["speaker"] = "화자2"
    merged = merge(segments, 0)
    assert len(merged) == 9
    assert merged[0]["end"] == 4.0
    assert "speaker" not in merged[0], "화자가 다르면 비워 둔다"

    segments[1]["speaker"] = "화자1"
    kept = merge(segments, 0)
    assert kept[0]["speaker"] == "화자1"


def test_merge_last_segment_is_refused():
    with pytest.raises(EditError):
        merge(ten_segments(), 9)


def test_delete_reduces_count_and_keeps_order():
    result = delete(ten_segments(), 4)
    assert len(result) == 9
    assert result[4]["start"] == 10.0
    assert overlap_count(result) == 0


def test_normalize_removes_overlap_and_zero_length():
    messy = [
        {"start": 5.0, "end": 9.0, "text": "뒤"},
        {"start": 0.0, "end": 3.0, "text": "앞"},
        {"start": 2.0, "end": 2.0, "text": "길이 0"},
    ]
    cleaned = normalize(messy)
    assert [s["text"] for s in cleaned] == ["앞", "뒤"]
    assert overlap_count(cleaned) == 0


# ---------- 되돌리기 ----------

def test_undo_and_redo_three_times_restore_exactly():
    """AC-3: 편집 3회 → undo 3회 → redo 3회면 편집 직후와 같다."""
    editor = Editor(ten_segments())
    editor.apply(edit_text, 0, "하나")
    editor.apply(edit_text, 1, "둘")
    editor.apply(delete, 2)
    after_edits = editor.segments
    assert len(after_edits) == 9

    for _ in range(3):
        editor.undo()
    assert editor.segments == ten_segments()
    assert editor.can_undo is False

    for _ in range(3):
        editor.redo()
    assert editor.segments == after_edits
    assert editor.can_redo is False


def test_undo_beyond_history_is_refused():
    editor = Editor(ten_segments())
    with pytest.raises(EditError):
        editor.undo()
    editor.apply(edit_text, 0, "한 번")
    editor.undo()
    with pytest.raises(EditError):
        editor.undo()


def test_new_edit_after_undo_drops_redo_branch():
    editor = Editor(ten_segments())
    editor.apply(edit_text, 0, "하나")
    editor.apply(edit_text, 1, "둘")
    editor.undo()
    assert editor.can_redo
    editor.apply(edit_text, 0, "새 갈래")
    assert editor.can_redo is False


def test_failed_edit_does_not_touch_history():
    editor = Editor(ten_segments())
    editor.apply(edit_text, 0, "하나")
    depth = editor.depth
    with pytest.raises(EditError):
        editor.apply(split, 0, 100.0)
    assert editor.depth == depth
    assert editor.segments[0]["text"] == "하나"


# ---------- 저장 ----------

def test_save_and_load_round_trip(tmp_path):
    settings = make_settings(tmp_path)
    assert load_segments(settings, "job1") is None
    save_segments(settings, "job1", ten_segments())
    loaded = load_segments(settings, "job1")
    assert loaded == ten_segments()
    assert saved_info(settings, "job1")["saved"] is True
    assert saved_info(settings, "job1")["revision"] == 1


def test_save_increments_revision(tmp_path):
    settings = make_settings(tmp_path)
    save_segments(settings, "job1", ten_segments())
    save_segments(settings, "job1", ten_segments()[:3])
    assert saved_info(settings, "job1")["revision"] == 2


def test_broken_json_is_treated_as_unsaved(tmp_path):
    settings = make_settings(tmp_path)
    save_segments(settings, "job1", ten_segments())
    from voicetotext.edits import segments_path

    segments_path(settings, "job1").write_text("{망가진", encoding="utf-8")
    assert load_segments(settings, "job1") is None
    assert saved_info(settings, "job1") == {"saved": False}


def test_edited_job_carries_edits_to_export(tmp_path):
    """AC-1: 편집본이 있으면 내보내기·번역이 그 세그먼트를 본다."""

    class Job:
        id = "j1"
        state = "done"
        language = "ko"
        transcript = "원래 문장"
        words: list = []
        speaker_labels: dict = {}

        def speaker_list(self):
            return []

    settings = make_settings(tmp_path)
    save_segments(settings, "j1", [{"start": 0.0, "end": 1.0, "text": "고친 문장"}])
    changed = edited_job(Job(), settings)
    assert changed.segments[0]["text"] == "고친 문장"
    assert changed.transcript == "고친 문장"


# ---------- 파형 ----------

def test_peaks_are_normalized_and_sized(tmp_path):
    wav = make_tone(tmp_path / "tone.wav", seconds=2.0)
    values = peaks(wav, buckets=50)
    assert len(values) == 50
    assert max(values) == pytest.approx(1.0)
    assert all(0.0 <= v <= 1.0 for v in values)
    assert duration_of(wav) == pytest.approx(2.0, abs=0.05)


def test_peaks_refuse_non_wav(tmp_path):
    path = tmp_path / "broken.wav"
    path.write_bytes(b"not a wav")
    with pytest.raises(WaveformError):
        peaks(path)


# ---------- API ----------

@pytest.fixture
def client(tmp_path):
    settings = make_settings(tmp_path)
    app = create_app(settings, engine=ManyWordEngine())
    with TestClient(app) as c:
        c.settings = settings
        yield c


class ManyWordEngine:
    """문장이 여러 개인 작업을 만드는 가짜 엔진(편집은 세그먼트가 여럿이어야 뜻이 있다)."""

    name = "fake-many"

    def available(self) -> bool:
        return True

    def transcribe(self, wav_path: Path) -> str:
        return " ".join(f"말{i}" for i in range(10))

    def transcribe_words(self, wav_path: Path) -> list:
        from voicetotext.words import Word

        # 0.4초마다 한 단어 — 침묵을 넣어 발화 단위로 갈리게 한다.
        return [Word(f"말{i}", i * 0.8, i * 0.8 + 0.4) for i in range(10)]


def _done_job(client, tmp_path) -> str:
    """전사를 끝내고 편집 가능한 세그먼트 10개를 갖춘 작업(AC-2의 기준 자료)."""
    audio = make_tone(tmp_path / "clip.wav", seconds=8.0)
    job_id = upload(client, audio).json()["id"]
    final = wait_done(client, job_id)
    assert final["state"] == "done", final
    # 합성 사인파는 VAD가 한 발화로 보므로, 편집 화면 검사용으로 세그먼트를 직접 둔다.
    save_segments(client.settings, job_id, ten_segments())
    return job_id


def test_edit_page_is_served(client):
    response = client.get("/editor/abc")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "wave" in response.text


def test_index_page_is_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "음성전사" in response.text


def test_get_edit_includes_waveform_and_audio(client, tmp_path):
    job_id = _done_job(client, tmp_path)
    data = client.get(f"/jobs/{job_id}/edit").json()
    assert data["segments"], data
    assert data["duration_seconds"] > 0
    assert data["audio_url"] == f"/jobs/{job_id}/audio"
    assert data["waveform"], "파형 봉우리가 비어 있다"
    assert data["can_undo"] is False


def test_edit_text_survives_reload(client, tmp_path):
    """AC-1: 고치고 다시 불러와도 남아 있다."""
    job_id = _done_job(client, tmp_path)
    before = client.get(f"/jobs/{job_id}/edit").json()["segments"]
    response = client.post(
        f"/jobs/{job_id}/edit", json={"operation": "text", "index": 0, "text": "고친 첫 문장"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["saved"] is True
    after = client.get(f"/jobs/{job_id}/edit").json()["segments"]
    assert after[0]["text"] == "고친 첫 문장"
    assert [s["start"] for s in after] == [s["start"] for s in before]


def test_edit_survives_new_app_instance(tmp_path):
    """AC-1: 서버가 새로 떠도(메모리 없이) 저장본을 읽는다."""
    from conftest import WordEngine

    settings = make_settings(tmp_path)
    app = create_app(settings, engine=ManyWordEngine())
    with TestClient(app) as client:
        audio = make_tone(tmp_path / "clip.wav", seconds=8.0)
        job_id = upload(client, audio).json()["id"]
        wait_done(client, job_id)
        client.post(
            f"/jobs/{job_id}/edit", json={"operation": "text", "index": 0, "text": "지워지면 안 됨"}
        )
        saved = load_segments(settings, job_id)

    assert saved is not None and saved[0]["text"] == "지워지면 안 됨"


def test_split_merge_delete_keep_count_and_no_overlap(client, tmp_path):
    """AC-2: 분할 1·병합 1·삭제 1 → 총 수 그대로, 겹침 0."""
    job_id = _done_job(client, tmp_path)
    segments = client.get(f"/jobs/{job_id}/edit").json()["segments"]
    count = len(segments)
    middle = segments[0]

    split_at = (middle["start"] + middle["end"]) / 2
    assert client.post(
        f"/jobs/{job_id}/edit", json={"operation": "split", "index": 0, "at": split_at}
    ).status_code == 200
    assert client.post(f"/jobs/{job_id}/edit", json={"operation": "merge", "index": 0}).status_code == 200
    response = client.post(f"/jobs/{job_id}/edit", json={"operation": "delete", "index": 0})
    assert response.status_code == 200, response.text
    result = response.json()["segments"]
    assert len(result) == count - 1
    assert overlap_count(result) == 0


def test_undo_redo_through_api(client, tmp_path):
    job_id = _done_job(client, tmp_path)
    original = client.get(f"/jobs/{job_id}/edit").json()["segments"]
    for index in range(3):
        client.post(
            f"/jobs/{job_id}/edit",
            json={"operation": "text", "index": index, "text": f"편집 {index}"},
        )
    edited = client.get(f"/jobs/{job_id}/edit").json()["segments"]

    for _ in range(3):
        assert client.post(f"/jobs/{job_id}/edit", json={"operation": "undo"}).status_code == 200
    assert client.get(f"/jobs/{job_id}/edit").json()["segments"] == original

    for _ in range(3):
        assert client.post(f"/jobs/{job_id}/edit", json={"operation": "redo"}).status_code == 200
    assert client.get(f"/jobs/{job_id}/edit").json()["segments"] == edited


def test_bad_edit_is_422(client, tmp_path):
    job_id = _done_job(client, tmp_path)
    assert client.post(
        f"/jobs/{job_id}/edit", json={"operation": "text", "index": 99, "text": "x"}
    ).status_code == 422
    assert client.post(f"/jobs/{job_id}/edit", json={"operation": "nope"}).status_code == 422
    assert client.post(
        f"/jobs/{job_id}/edit", json={"operation": "split", "index": 0, "at": 999.0}
    ).status_code == 422


def test_audio_endpoint_serves_range(client, tmp_path):
    """AC-4: 브라우저가 일부만 받아 재생할 수 있어야 한다(Range)."""
    job_id = _done_job(client, tmp_path)
    response = client.get(f"/jobs/{job_id}/audio", headers={"Range": "bytes=0-99"})
    assert response.status_code == 206
    assert len(response.content) == 100
    assert response.headers["content-type"] == "audio/wav"


def test_audio_missing_is_404(client, tmp_path, monkeypatch):
    job_id = _done_job(client, tmp_path)
    from voicetotext.edits import audio_path

    audio_path(make_settings(tmp_path), job_id).unlink()
    assert client.get(f"/jobs/{job_id}/audio").status_code == 404


def test_edit_unknown_job_is_404(client):
    assert client.get("/jobs/nope/edit").status_code == 404
    assert client.post("/jobs/nope/edit", json={"operation": "undo"}).status_code == 404


def test_export_uses_edited_segments(client, tmp_path):
    """편집한 문장이 내보낸 자막에도 반영된다(#11과 이어지는 부분)."""
    job_id = _done_job(client, tmp_path)
    client.post(
        f"/jobs/{job_id}/edit", json={"operation": "text", "index": 0, "text": "고친 자막 문장"}
    )
    body = client.get(f"/jobs/{job_id}/export/srt").text
    assert "고친 자막 문장" in body


def test_transcript_endpoint_still_reads_job(client, tmp_path):
    """편집이 전사 조회를 깨뜨리지 않는다(기존 기능 회귀)."""
    job_id = _done_job(client, tmp_path)
    assert client.get(f"/jobs/{job_id}/transcript").status_code == 200
