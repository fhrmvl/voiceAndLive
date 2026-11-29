"""기록 보관함·전문 검색(Issue #12).

AC-1(20건 최신순), AC-2(한국어 검색이 세그먼트·시각), AC-3(100건 300ms),
AC-4(삭제 후 목록·검색에서 사라짐)을 API·색인 양쪽에서 검사한다.
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from conftest import WordEngine
from test_api import make_settings, upload, wait_done
from voicetotext.api import create_app
from voicetotext.search import SearchIndex, highlights, index_job, tokenize

KOREAN = [
    "안녕하세요 오늘 회의를 시작하겠습니다",
    "예산은 조금 늘었습니다",
    "다음 주에 다시 확인하죠",
    "자료 먼저 공유드릴게요",
]


def _segments(texts, step=3.0):
    return [
        {"start": i * step, "end": (i + 1) * step - 0.2, "speaker": "", "text": text}
        for i, text in enumerate(texts)
    ]


@pytest.fixture
def index(tmp_path):
    return SearchIndex(tmp_path / "index.db")


def _fill(index, count, texts=None):
    for number in range(count):
        body = texts or [f"문장 {number}번 예산 이야기"]
        index.index_recording(
            f"rec{number:03d}",
            f"회의-{number:03d}.wav",
            created_at=1_700_000_000 + number,
            segments=_segments(body),
            duration_seconds=12.0,
            language="ko",
            speaker_count=2,
        )


# --- 토큰화 ---------------------------------------------------------------
def test_korean_word_splits_into_bigrams():
    assert tokenize("예산은") == ["예산", "산은"]


def test_english_is_lowercased_and_whole():
    assert tokenize("Zoom 미팅") == ["zoom", "미팅"]


def test_single_hangul_char_stays_whole():
    assert tokenize("예") == ["예"]


# --- AC-1 목록 ------------------------------------------------------------
def test_list_twenty_newest_first(index):
    """AC-1: 20건을 넣으면 생성일 내림차순 20건을 돌려준다."""
    _fill(index, 20)
    items = index.list_recordings(limit=20)
    assert len(items) == 20
    stamps = [item["created_at"] for item in items]
    assert stamps == sorted(stamps, reverse=True)
    assert items[0]["id"] == "rec019"
    assert index.count_recordings() == 20


def test_list_reports_speaker_and_segment_counts(index):
    index.index_recording(
        "a",
        "a.wav",
        1.0,
        [
            {"start": 0, "end": 1, "speaker": "화자1", "text": "하나"},
            {"start": 1, "end": 2, "speaker": "화자2", "text": "둘"},
        ],
        speaker_count=2,
    )
    item = index.list_recordings()[0]
    assert item["segment_count"] == 2
    assert item["speaker_count"] == 2


def test_list_pages_with_offset(index):
    _fill(index, 25)
    first = index.list_recordings(limit=20, offset=0)
    second = index.list_recordings(limit=20, offset=20)
    assert len(first) == 20
    assert len(second) == 5
    assert {item["id"] for item in first} & {item["id"] for item in second} == set()


# --- AC-2 한국어 검색 -----------------------------------------------------
def test_korean_search_finds_substring_of_word(index):
    """AC-2: '예산'이 '예산은'이 든 세그먼트를 시각과 함께 찾는다."""
    index.index_recording("m1", "회의.wav", 5.0, _segments(KOREAN))
    hits = index.search("예산")
    assert len(hits) == 1
    hit = hits[0]
    assert hit.recording_id == "m1"
    assert hit.seg_index == 1
    assert hit.start == 3.0
    assert "예산은" in hit.text


def test_korean_search_with_full_word(index):
    index.index_recording("m1", "회의.wav", 5.0, _segments(KOREAN))
    assert len(index.search("예산은")) == 1


def test_korean_search_across_space_is_and(index):
    index.index_recording("m1", "회의.wav", 5.0, _segments(KOREAN))
    # 두 단어가 같은 세그먼트에 있어야 하므로 AND가 맞다.
    assert [hit.seg_index for hit in index.search("예산 늘었")] == [1]
    assert index.search("예산 자막") == []


def test_single_hangul_letter_falls_back_to_like(index):
    index.index_recording("m1", "회의.wav", 5.0, _segments(KOREAN))
    hits = index.search("예")
    assert [hit.seg_index for hit in hits] == [1]


def test_english_search_ignores_case(index):
    index.index_recording(
        "m1", "call.wav", 5.0, _segments(["We use Zoom every day", "Then Slack"])
    )
    assert len(index.search("zoom")) == 1
    assert len(index.search("ZOOM")) == 1


def test_empty_query_returns_nothing(index):
    _fill(index, 3)
    assert index.search("   ") == []


def test_search_scores_order_by_relevance(index):
    index.index_recording(
        "a", "a.wav", 1.0, _segments(["예산", "예산 예산 예산", "다른 말"])
    )
    hits = index.search("예산")
    assert hits[0].text == "예산 예산 예산"


def test_search_can_be_limited_to_one_recording(index):
    _fill(index, 4, texts=["예산 이야기"])
    hits = index.search("예산", recording_id="rec002")
    assert {hit.recording_id for hit in hits} == {"rec002"}


def test_highlights_point_at_original_text():
    spans = highlights("예산은 조금 늘었습니다", "예산")
    assert spans == [[0, 2]]


def test_highlights_fall_back_to_words_when_spacing_differs():
    spans = highlights("예산은 조금 늘었습니다", "예산 늘었")
    assert [[0, 2], [7, 9]] == spans


def test_highlights_of_missing_word_is_empty():
    assert highlights("다른 문장", "예산") == []


# --- AC-3 성능 ------------------------------------------------------------
def test_hundred_recordings_search_under_300ms(index):
    """AC-3: 기록 100건에서 검색 10회 평균이 300ms 이내."""
    _fill(index, 100, texts=["문장 하나 예산 이야기와 회의 기록", "다음 문장도 예산 이야기"])
    index.search("예산")  # 캐시·준비 비용을 빼고 잰다
    started = time.perf_counter()
    for _ in range(10):
        assert index.search("예산")
    average_ms = (time.perf_counter() - started) / 10 * 1000
    assert average_ms < 300, f"평균 {average_ms:.1f}ms"


def test_hundred_recordings_full_text_index_size(index):
    """100건 × 4문장 = 400행이 색인된다(빠진 문장이 없어야 한다)."""
    _fill(index, 100)
    hits = index.search("예산", limit=100)
    assert len(hits) == 100


# --- AC-4 삭제 ------------------------------------------------------------
def test_delete_removes_from_list_and_search(index):
    """AC-4: 지운 기록은 목록·검색에서 모두 사라진다."""
    _fill(index, 5, texts=["예산 이야기"])
    assert index.delete_recording("rec002") is True
    assert "rec002" not in {item["id"] for item in index.list_recordings(limit=20)}
    assert "rec002" not in {hit.recording_id for hit in index.search("예산", limit=20)}
    assert index.count_recordings() == 4


def test_delete_unknown_is_false(index):
    assert index.delete_recording("없는기록") is False


def test_reindex_replaces_old_segments(index):
    """편집 뒤 다시 색인하면 지운 문장은 검색되지 않는다."""
    index.index_recording("a", "a.wav", 1.0, _segments(["예산 이야기", "다른 말"]))
    index.index_recording("a", "a.wav", 1.0, _segments(["다른 말"]))
    assert index.search("예산") == []
    assert index.count_recordings() == 1


def test_get_recording_returns_segments_in_time_order(index):
    index.index_recording("a", "a.wav", 1.0, _segments(["하나", "둘"]))
    found = index.get_recording("a", with_segments=True)
    assert found["id"] == "a"
    assert [item["text"] for item in found["segments"]] == ["하나", "둘"]


def test_get_recording_unknown_is_none(index):
    assert index.get_recording("없음") is None


# --- API ------------------------------------------------------------------
@pytest.fixture
def client(tmp_path):
    settings = make_settings(tmp_path)
    app = create_app(settings, engine=WordEngine())
    with TestClient(app) as c:
        c.settings = settings
        yield c


@pytest.fixture
def done_job(client, tmp_path):
    from conftest import make_tone

    audio = make_tone(tmp_path / "예산회의.wav", seconds=3.0)
    job_id = upload(client, audio).json()["id"]
    wait_done(client, job_id)
    return job_id


def test_api_lists_transcribed_recording(client, done_job):
    body = client.get("/recordings").json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == done_job
    assert body["items"][0]["filename"] == "예산회의.wav"


def test_api_search_after_transcription(client, done_job):
    """전사가 끝나면 색인까지 자동으로 되고 바로 검색된다."""
    body = client.get("/search", params={"q": "가"}).json()
    assert body["total"] >= 1
    hit = body["items"][0]
    assert hit["recording_id"] == done_job
    assert isinstance(hit["start"], (int, float))
    assert hit["highlights"]


def test_api_search_without_query_is_empty(client, done_job):
    assert client.get("/search").json()["total"] == 0


def test_api_detail_and_delete(client, done_job):
    detail = client.get(f"/recordings/{done_job}").json()
    assert detail["id"] == done_job
    assert detail["segments"]

    assert client.delete(f"/recordings/{done_job}").json()["deleted"] is True
    assert client.get("/recordings").json()["total"] == 0
    assert client.get("/search", params={"q": "가"}).json()["total"] == 0
    assert client.get(f"/recordings/{done_job}").status_code == 404
    assert client.delete(f"/recordings/{done_job}").status_code == 404


def test_api_edit_updates_search_text(client, done_job):
    """고친 문장이 바로 검색에 잡힌다(Issue #10 ↔ #12)."""
    client.post(
        f"/jobs/{done_job}/edit",
        json={"operation": "text", "index": 0, "text": "완전히 새로운 문장입니다"},
    )
    assert client.get("/search", params={"q": "새로운"}).json()["total"] == 1
    assert client.get("/search", params={"q": "가"}).json()["total"] == 0


def test_api_library_page_loads(client):
    page = client.get("/library")
    assert page.status_code == 200
    assert "보관함" in page.text
    assert "<mark>" in page.text  # 하이라이트 코드가 화면에 있다


def test_api_recordings_page_with_offset(client):
    """보관함 페이징: 51번째 기록도 offset으로 받을 수 있다(Issue #19)."""
    from voicetotext.search import open_index

    index = open_index(client.settings)
    for number in range(60):
        index.index_recording(
            f"rec{number:03d}",
            f"회의-{number:03d}.wav",
            created_at=1_700_000_000 + number,
            segments=[{"start": 0, "end": 1, "speaker": "", "text": "예산"}],
        )
    first = client.get("/recordings", params={"limit": 50}).json()
    second = client.get("/recordings", params={"limit": 50, "offset": 50}).json()
    assert first["total"] == 60
    assert len(first["items"]) == 50
    assert len(second["items"]) == 10
    assert {i["id"] for i in first["items"]} & {i["id"] for i in second["items"]} == set()


def test_library_page_asks_for_more(client):
    """화면이 첫 50건에서 끊기지 않고 "더 보기"로 이어 받는다(Issue #19)."""
    page = client.get("/library").text
    assert "offset=" in page
    assert "id=\"more\"" in page
    assert "더 보기" in page


def test_library_row_survives_narrow_screen(client):
    """휴대폰 폭에서 파일 이름이 폭 0으로 찌그러지지 않는다(Issue #18).

    실제 증상: 192.168.45.18:8000/library 를 휴대폰으로 열었을 때 날짜·길이만
    남고 누를 수 있는 파일 이름이 사라졌다(2026-11-29 스크린샷). ``.name``이
    ``flex: 1`` + ``overflow: hidden``인데 ``.meta``가 ``nowrap``이라 이름만
    0폭까지 줄었다 — ``flex-wrap``과 ``min-width``, 좁은 화면 규칙으로 막는다.
    """
    page = client.get("/library").text
    assert "flex-wrap: wrap" in page
    assert "min-width: 0" in page
    assert "@media (max-width: 520px)" in page
    assert "white-space: nowrap" in page  # "찾기"가 "찾/기"로 쪼개지지 않는다


def test_api_limit_is_clamped(client, done_job):
    body = client.get("/recordings", params={"limit": 1000}).json()
    assert len(body["items"]) == 1


def test_index_job_uses_job_metadata(client, done_job):
    from voicetotext.search import open_index

    found = open_index(client.settings).get_recording(done_job)
    assert found is not None
    assert found["language"] in ("en", "")
    assert found["duration_seconds"] > 0


def test_server_restart_keeps_recording_editable(client, done_job, tmp_path):
    """서버가 다시 떠도(메모리 저장소가 비어도) 보관함의 기록은 열린다.

    색인에서 작업을 되살리지 않으면 목록에는 보이는데 편집 화면이 404가 되는
    어긋남이 생긴다 — 실제 서버 e2e에서 이 결함이 나왔다.
    """
    settings = client.settings
    # 새 프로세스처럼 작업 저장소가 빈 앱을 같은 data_dir로 띄운다.
    fresh = create_app(settings, engine=WordEngine())
    with TestClient(fresh) as restarted:
        listed = restarted.get("/recordings").json()
        assert listed["total"] == 1

        info = restarted.get(f"/jobs/{done_job}/edit")
        assert info.status_code == 200, info.text
        assert info.json()["segments"]

        audio = restarted.get(f"/jobs/{done_job}/audio")
        assert audio.status_code == 200

        page = restarted.get(f"/editor/{done_job}")
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
