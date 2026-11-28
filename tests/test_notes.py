"""노트 연동(Issue #14) — Markdown·Notion, 중복 없는 폴더 저장, 공유 링크, 재시도.

AC-1(Markdown에 제목·날짜·화자·세그먼트), AC-2(재내보내기에 중복 파일 없음),
AC-3(공유 GET 200·PUT 403), AC-4(실패 사유 기록 후 재시도 성공)를 검사한다.

웹훅은 **실제 로컬 HTTP 서버**를 띄워 확인한다 — 가짜 클라이언트로는
연결 거부·타임아웃 같은 실제 실패를 재현할 수 없다.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from conftest import WordEngine, make_tone
from test_api import make_settings, upload, wait_done
from voicetotext.api import create_app
from voicetotext.jobs import Job
from voicetotext.notes import (
    DeliveryError,
    check_webhook_url,
    clock,
    deliver,
    delivery_state,
    export_to_folder,
    note_filename,
    render,
    slug_of,
    to_markdown,
    to_notion_blocks,
)
from voicetotext.share import ShareError, create_share, resolve, revoke, shared_view


def make_job(**overrides) -> Job:
    base = dict(
        id="a1b2c3d4e5f60718",
        filename="2026 예산 회의.wav",
        state="done",
        transcript="예산을 증액했습니다. 보고서를 제출합니다.",
        language="ko",
        duration_seconds=95.0,
        created_at=1_764_000_000.0,  # 2025-11-24 (로컬)
        segments=[
            {"start": 0.0, "end": 12.5, "speaker": "화자1", "text": "예산을 증액했습니다."},
            {"start": 12.5, "end": 65.0, "speaker": "화자2", "text": "보고서를 제출합니다."},
            {"start": 65.0, "end": 95.0, "speaker": "화자1", "text": "다음 주에 다시 봅니다."},
        ],
        speaker_labels={"화자1": "김민수", "화자2": "이서연"},
    )
    base.update(overrides)
    return Job(**base)


# --- AC-1: Markdown ---------------------------------------------------
def test_markdown_has_title_date_speakers_and_segments():
    body = to_markdown(make_job())
    # 제목
    assert "# 2026 예산 회의" in body
    assert 'title: "2026 예산 회의"' in body
    # 날짜(머리 정보와 frontmatter 양쪽)
    assert "date: " in body
    assert "- 날짜: " in body
    # 화자 — 라벨 이름으로 나온다
    assert "**김민수**: " in body
    assert "**이서연**: " in body
    assert 'speakers: ["김민수", "이서연"]' in body
    # 세그먼트 본문과 시각
    assert "`[00:00]`" in body
    assert "`[00:12]`" in body
    assert "예산을 증액했습니다." in body


def test_markdown_frontmatter_is_valid_yaml():
    body = to_markdown(make_job())
    assert body.startswith("---\n")
    head, rest = body.split("\n---\n", 1)
    for line in head.splitlines()[1:]:
        assert ": " in line, f"frontmatter 줄이 key: value가 아니다: {line!r}"
    assert rest.lstrip().startswith("# ")


def test_markdown_survives_quotes_in_title():
    """제목에 따옴표가 있어도 frontmatter가 깨지지 않는다."""
    body = to_markdown(make_job(filename='그의 "회의".wav'))
    assert 'title: "그의 \\"회의\\""' in body


def test_empty_transcript_still_makes_a_note():
    body = to_markdown(make_job(segments=[], transcript=""))
    assert "# 2026 예산 회의" in body
    assert "전사문이 비어 있습니다" in body


def test_clock_formats():
    assert clock(0) == "00:00"
    assert clock(12.5) == "00:12"
    assert clock(65) == "01:05"
    assert clock(3725) == "1:02:05"
    assert clock(-3) == "00:00"


def test_slug_keeps_korean_and_drops_unsafe_characters():
    assert slug_of("2026 예산 회의") == "2026-예산-회의"
    assert slug_of('a/b:c*d?"e') == "a-b-c-d-e"
    assert slug_of("///") == "transcript"


# --- AC-2: 중복 파일 없음 ----------------------------------------------
def test_filename_is_deterministic():
    job = make_job()
    assert note_filename(job) == note_filename(make_job())
    assert note_filename(job).endswith("-a1b2c3d4.md")


def test_exporting_twice_leaves_the_same_files(tmp_path):
    settings = make_settings(tmp_path)
    job = make_job()
    first = export_to_folder(settings, job)
    listing_after_first = sorted(p.name for p in (tmp_path / "data" / "notes").iterdir())
    second = export_to_folder(settings, job)
    listing_after_second = sorted(p.name for p in (tmp_path / "data" / "notes").iterdir())

    assert len(first) == 2, "Markdown과 Notion JSON 두 개를 쓴다"
    assert listing_after_first == listing_after_second, "두 번째 내보내기에 파일이 늘었다"
    assert len(listing_after_second) == 2
    # 덮어쓴 것이므로 내용도 같다.
    assert first[0]["bytes"] == second[0]["bytes"]


def test_two_recordings_with_same_title_do_not_collide(tmp_path):
    """제목이 같아도 id가 다르면 다른 파일이다 — 서로 덮어쓰지 않는다."""
    settings = make_settings(tmp_path)
    one = export_to_folder(settings, make_job(id="aaaaaaaa11112222"))
    two = export_to_folder(settings, make_job(id="bbbbbbbb33334444"))
    assert {item["path"] for item in one}.isdisjoint({item["path"] for item in two})
    assert len(list((tmp_path / "data" / "notes").iterdir())) == 4


def test_export_dir_can_be_set(tmp_path):
    settings = make_settings(tmp_path, note_export_dir=str(tmp_path / "vault" / "회의"))
    export_to_folder(settings, make_job())
    assert (tmp_path / "vault" / "회의").is_dir()
    assert len(list((tmp_path / "vault" / "회의").iterdir())) == 2


def test_export_uses_edited_segments_from_api(tmp_path):
    """편집한 문장이 노트에 실린다 — 내보내기가 편집본을 본다."""
    settings = make_settings(tmp_path)
    app = create_app(settings, engine=WordEngine())
    with TestClient(app) as client:
        audio = make_tone(tmp_path / "회의.wav", seconds=3.0)
        job_id = upload(client, audio).json()["id"]
        wait_done(client, job_id)
        client.post(
            f"/jobs/{job_id}/edit",
            json={"operation": "text", "index": 0, "text": "고친 문장입니다."},
        )
        body = client.get(f"/jobs/{job_id}/note").text
        assert "고친 문장입니다." in body
        assert "`[00:00]`" in body


# --- Notion 형식 ------------------------------------------------------
def test_notion_blocks_have_title_and_paragraphs():
    payload = to_notion_blocks(make_job())
    assert payload["object"] == "page"
    types = [block["type"] for block in payload["children"]]
    assert types[0] == "heading_1"
    assert "paragraph" in types
    paragraphs = [
        block["paragraph"]["rich_text"][0]["text"]["content"]
        for block in payload["children"]
        if block["type"] == "paragraph"
    ]
    assert any("김민수" in text for text in paragraphs)


def test_render_refuses_unknown_format():
    from voicetotext.notes import NoteError

    with pytest.raises(NoteError):
        render("docx", make_job())


# --- AC-3: 공유 링크 ---------------------------------------------------
@pytest.fixture
def client(tmp_path):
    settings = make_settings(tmp_path)
    app = create_app(settings, engine=WordEngine())
    with TestClient(app) as c:
        c.settings = settings
        yield c


@pytest.fixture
def done_job(client, tmp_path):
    audio = make_tone(tmp_path / "공유회의.wav", seconds=3.0)
    job_id = upload(client, audio).json()["id"]
    wait_done(client, job_id)
    return job_id


def test_share_get_is_200_and_put_is_403(client, done_job):
    created = client.post(f"/recordings/{done_job}/share", json={"scope": "full"}).json()
    path = created["path"]

    read = client.get(path + "?format=json")
    assert read.status_code == 200
    assert read.json()["id"] == done_job

    for method in ("put", "post", "patch", "delete"):
        call = getattr(client, method)
        try:
            refused = call(path, content=b'{"text": "\ubc14\uafd4\uce58\uae30"}')
        except TypeError:
            # httpx의 delete()는 본문 인자를 받지 않는 판이 있다.
            refused = call(path)
        assert refused.status_code == 403, f"{method.upper()}\uac00 \ub9c9\ud788\uc9c0 \uc54a\uc558\ub2e4"


def test_share_page_is_html(client, done_job):
    token_path = client.post(f"/recordings/{done_job}/share").json()["path"]
    page = client.get(token_path)
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert "읽기 전용" in page.text


def test_unknown_share_token_is_404(client):
    assert client.get("/shared/aaaaaaaaaaaaaaaaaaaaaaaa").status_code == 404
    assert client.get("/shared/aaaaaaaaaaaaaaaaaaaaaaaa?format=json").status_code == 404


def test_scope_hides_what_it_should(client, done_job):
    token_path = client.post(f"/recordings/{done_job}/share", json={"scope": "transcript"}).json()[
        "path"
    ]
    body = client.get(token_path + "?format=json").json()
    assert body["scope"] == "transcript"
    assert "text" in body
    # 전사문 범위에서는 파일 이름·시각 정보를 싣지 않는다.
    assert "filename" not in body
    assert "segments" not in body


def test_segments_scope_adds_times_but_not_filename(client, done_job):
    token_path = client.post(f"/recordings/{done_job}/share", json={"scope": "segments"}).json()[
        "path"
    ]
    body = client.get(token_path + "?format=json").json()
    assert body["segments"]
    assert "start" in body["segments"][0]
    assert "filename" not in body


def test_full_scope_includes_filename_and_summary():
    view = shared_view(
        {"id": "x", "filename": "회의.wav", "text": "본문", "segments": []},
        "full",
        summary={"summary": "요약입니다."},
    )
    assert view["filename"] == "회의.wav"
    assert view["summary"]["summary"] == "요약입니다."


def test_bad_scope_is_refused():
    with pytest.raises(ShareError):
        create_share(make_settings_for_shares(), "rec", "everything")


def make_settings_for_shares():
    from voicetotext.config import Settings

    return Settings(data_dir="/tmp/vt-share-test")


def test_revoked_link_stops_working(tmp_path):
    settings = make_settings(tmp_path)
    created = create_share(settings, "rec-1", "transcript")
    assert resolve(settings, created["token"]) is not None
    assert revoke(settings, created["token"]) is True
    assert resolve(settings, created["token"]) is None
    assert revoke(settings, created["token"]) is False


def test_share_token_is_not_the_recording_id(tmp_path):
    """토큰을 기록 id에서 유추할 수 없어야 한다."""
    settings = make_settings(tmp_path)
    created = create_share(settings, "a1b2c3d4e5f60718")
    assert "a1b2c3d4e5f60718" not in created["token"]
    assert len(created["token"]) >= 24


def test_token_is_stored_only_as_hash(tmp_path):
    settings = make_settings(tmp_path)
    created = create_share(settings, "rec-1")
    raw = (tmp_path / "data" / "shares.json").read_text(encoding="utf-8")
    assert created["token"] not in raw, "토큰 원문이 파일에 남았다"


def test_same_recording_and_scope_reuses_the_link(tmp_path):
    settings = make_settings(tmp_path)
    first = create_share(settings, "rec-1", "transcript")
    second = create_share(settings, "rec-1", "transcript")
    assert first["token"]
    assert second["existing"] is True
    # 토큰 원문은 저장하지 않으므로 기존 링크의 주소는 다시 줄 수 없다.
    assert second["token"] is None
    assert second["path"] is None
    assert second["scope"] == "transcript"


def test_other_scope_makes_a_new_link(tmp_path):
    settings = make_settings(tmp_path)
    first = create_share(settings, "rec-1", "transcript")
    second = create_share(settings, "rec-1", "full")
    assert second["existing"] is False
    assert second["token"] != first["token"]


# --- AC-4: 실패 사유 기록과 재시도 -------------------------------------
class _Hook(BaseHTTPRequestHandler):
    """테스트용 웹훅 수신기. ``status``를 바꿔 실패를 흉내 낸다."""

    status = 200
    received: list[bytes] = []

    def do_POST(self):  # noqa: N802 - 표준 라이브러리 규약
        length = int(self.headers.get("Content-Length") or 0)
        type(self).received.append(self.rfile.read(length))
        self.send_response(type(self).status)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):  # 조용히
        pass


@pytest.fixture
def hook():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Hook)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _Hook.received = []
    _Hook.status = 200
    try:
        yield f"http://127.0.0.1:{server.server_port}/hook"
    finally:
        server.shutdown()
        server.server_close()


def test_webhook_success_records_delivery(tmp_path, hook):
    settings = make_settings(tmp_path, webhook_url=hook)
    state = deliver(settings, make_job(), "webhook")
    assert state["ok"] is True
    assert state["attempts"] == 1
    assert len(_Hook.received) == 1
    assert _Hook.received[0].decode("utf-8").startswith("---")


def test_webhook_failure_keeps_the_reason_then_retry_succeeds(tmp_path, hook):
    settings = make_settings(tmp_path, webhook_url=hook)
    job = make_job()

    # 1) 대상이 거절한다(500) → 사유가 남는다.
    _Hook.status = 500
    failed = deliver(settings, job, "webhook")
    assert failed["ok"] is False
    assert "500" in failed["error"]
    assert delivery_state(settings, job.id, "webhook")["error"] == failed["error"]

    # 2) 대상을 되살려 다시 시도하면 성공하고, 시도 횟수가 늘어난다(AC-4).
    _Hook.status = 200
    retried = deliver(settings, job, "webhook")
    assert retried["ok"] is True
    assert retried["attempts"] == 2
    assert retried["error"] == ""
    assert len(_Hook.received) == 2, "재시도가 실제로 다시 보냈다"


def test_webhook_connection_refused_is_recorded(tmp_path):
    """아무도 듣지 않는 포트 — 연결 실패도 사유와 함께 남는다."""
    settings = make_settings(tmp_path, webhook_url="http://127.0.0.1:9/hook", webhook_timeout=1.0)
    state = deliver(settings, make_job(), "webhook")
    assert state["ok"] is False
    assert "연결" in state["error"]
    assert delivery_state(settings, make_job().id, "webhook")["ok"] is False


def test_webhook_url_must_be_http(tmp_path):
    with pytest.raises(DeliveryError):
        check_webhook_url("ftp://example.com/hook")
    with pytest.raises(DeliveryError):
        check_webhook_url("")
    with pytest.raises(DeliveryError):
        check_webhook_url("https://user:pw@example.com/hook")


def test_folder_delivery_succeeds_and_lists_files(tmp_path):
    settings = make_settings(tmp_path)
    state = deliver(settings, make_job(), "folder")
    assert state["ok"] is True
    assert len(state["detail"]["files"]) == 2


def test_unknown_integration_is_refused(tmp_path):
    with pytest.raises(DeliveryError):
        deliver(make_settings(tmp_path), make_job(), "notion-api")


# --- HTTP 경로 ---------------------------------------------------------
def test_integration_endpoints_report_state(client, done_job):
    from voicetotext.edits import save_segments

    job = client.app.state.store.get(done_job)
    save_segments(client.settings, done_job, job.segments)

    run = client.post(f"/jobs/{done_job}/integrations/folder")
    assert run.status_code == 200
    assert run.json()["ok"] is True

    listed = client.get(f"/jobs/{done_job}/integrations").json()
    kinds = {item["kind"]: item for item in listed["items"]}
    assert kinds["folder"]["ok"] is True
    assert kinds["webhook"]["attempts"] == 0


def test_note_endpoint_returns_markdown(client, done_job):
    response = client.get(f"/jobs/{done_job}/note", params={"fmt": "md"})
    assert response.status_code == 200
    assert "text/markdown" in response.headers["content-type"]
    assert attachment_name(response) == f"{done_job}.md"


def test_note_endpoint_can_save_to_folder(client, done_job):
    response = client.get(f"/jobs/{done_job}/note", params={"save": "true"})
    assert response.status_code == 200
    assert response.headers["x-note-files"] == "2"
    notes = client.settings.data_dir + "/notes"
    import os

    assert len(os.listdir(notes)) == 2


def test_note_endpoint_unknown_job_is_404(client):
    assert client.get("/jobs/does-not-exist/note").status_code == 404


def test_note_endpoint_refuses_unknown_format(client, done_job):
    assert client.get(f"/jobs/{done_job}/note", params={"fmt": "docx"}).status_code == 422


def test_integration_unknown_kind_is_404(client, done_job):
    assert client.post(f"/jobs/{done_job}/integrations/slack").status_code == 404


def test_share_list_and_revoke_over_http(client, done_job):
    created = client.post(f"/recordings/{done_job}/share").json()
    token = created["token"]
    assert client.get(f"/recordings/{done_job}/share").json()["items"]

    revoked = client.delete(f"/recordings/{done_job}/share/{token}")
    assert revoked.status_code == 200
    assert client.get(f"/shared/{token}").status_code == 404


def test_revoke_with_wrong_recording_is_404(client, done_job):
    created = client.post(f"/recordings/{done_job}/share").json()
    assert client.delete(f"/recordings/other/share/{created['token']}").status_code == 404


def test_share_unknown_recording_is_404(client):
    assert client.post("/recordings/nope/share").status_code == 404


def test_share_page_served_by_package(client, done_job):
    """패키지에 shared.html이 들어 있어야 한다(package_data)."""
    from voicetotext.web import PAGES, page

    assert "shared.html" in PAGES
    assert "읽기 전용" in page("shared.html")


def attachment_name(response) -> str:
    header = response.headers["content-disposition"]
    return header.split('filename="', 1)[1].rstrip('"')


def test_jobs_json_roundtrip_of_notion_payload():
    """Notion JSON은 그대로 JSON으로 읽힌다."""
    body = render("notion", make_job())
    parsed = json.loads(body)
    assert parsed["object"] == "page"
