"""전사 기록에 질문하기(Issue #17) — 검색 근거·답·근거 밖 내용 표시·로컬 제약.

AC-1(답 + evidence 반환), AC-2(evidence에 기록 id·시각·화자·문장), AC-3(근거에
없는 고유명사·수치 표시), AC-4(모델 없음·비로컬 주소는 외부 전송 없이 503),
AC-5(근거가 없으면 모델 호출 없이 not_found)를 가짜 모델로 검사한다.
실제 모델 검증은 docs/verification-issue-17.md에 있다.
"""

from __future__ import annotations

import json
import socket

import pytest
from conftest import FakeEngine, make_tone

from voicetotext.api import create_app
from voicetotext.ask import (
    Answer,
    AskError,
    ask_question,
    build_asker,
    evidence_block,
    find_evidence,
    keywords,
    rank_segments,
)
from voicetotext.config import Settings
from voicetotext.search import SearchIndex
from voicetotext.summarize import OllamaSummarizer, SummaryError

SEGMENTS = [
    {"start": 0.0, "end": 6.0, "speaker": "화자1", "text": "자, 오늘 예산 심의 회의 시작하겠습니다."},
    {"start": 6.5, "end": 12.0, "speaker": "화자2", "text": "저희 팀은 신규 장비 구매가 밀려서 78퍼센트 정도였습니다."},
    {"start": 16.2, "end": 22.5, "speaker": "화자2", "text": "저는 10퍼센트 증액을 요청드리고 싶습니다."},
    {
        "start": 22.8,
        "end": 31.0,
        "speaker": "화자1",
        "text": "그럼 예산은 10퍼센트 증액으로 결정하겠습니다. 김 대리님이 다음 주 금요일까지 보고서를 제출해 주세요.",
    },
    {"start": 36.4, "end": 41.0, "speaker": "화자1", "text": "그리고 화상회의 녹화본 백업은 이번 달 안으로 끝내죠."},
]
LABELS = {"화자1": "박 팀장", "화자2": "김 대리"}


class FakeAsker:
    """모델 없이 답변 흐름을 검사하는 가짜 답변기."""

    name = "fake"
    model = "fake-1"

    def __init__(self, payload: dict | None = None, raw: str | None = None):
        self.payload = payload if payload is not None else {"answer": "예산은 10퍼센트 증액으로 결정했습니다."}
        self.raw = raw
        self.prompts: list[str] = []

    def generate(self, system: str, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.raw is not None:
            return self.raw
        return json.dumps(self.payload, ensure_ascii=False)


# --- 검색어 뽑기 ----------------------------------------------------------
def test_keywords_drop_question_words_and_particles():
    """``예산은 얼마로 정했지?`` → 근거를 고를 낱말은 ``예산``이다."""
    assert keywords("예산은 얼마로 정했지?") == ["예산"]


def test_keywords_keep_short_nouns_that_particles_would_erase():
    """``회의는``은 조사를 떼면 한 글자 — 그대로 쓴다(``회의``가 색인에 있다)."""
    assert keywords("회의는 어땠어?") == ["회의"]


def test_keywords_support_english_words():
    assert keywords("When did we use Zoom?") == ["zoom"]


def test_keywords_of_question_without_content_words_is_empty():
    assert keywords("얼마야?") == []


# --- AC-2 근거 고르기 -----------------------------------------------------
def test_rank_segments_picks_matching_segment_with_time_and_speaker():
    """AC-2: 근거마다 기록 id·시각·화자·문장이 들어 있다."""
    evidence = rank_segments(
        "예산은 얼마로 정했지?",
        SEGMENTS,
        recording_id="rec1",
        filename="회의.wav",
        labels=LABELS,
    )
    assert evidence
    top = evidence[0]
    assert top["recording_id"] == "rec1"
    assert top["filename"] == "회의.wav"
    assert top["start"] == 22.8
    assert top["speaker"] == "화자1"
    assert top["speaker_name"] == "박 팀장"
    assert "10퍼센트" in top["text"]


def test_rank_segments_returns_nothing_for_unrelated_question():
    assert rank_segments("터키 여행 계획은?", SEGMENTS) == []


def test_rank_segments_limits_evidence():
    evidence = rank_segments("예산", SEGMENTS, limit=1)
    assert len(evidence) == 1


def test_find_evidence_reaches_the_library_index(tmp_path):
    """보관함 전체 질문은 #12 색인을 쓴다 — 낱말마다 찾아 합친다."""
    index = SearchIndex(tmp_path / "index.db")
    index.index_recording("rec1", "회의.wav", 1.0, SEGMENTS, duration_seconds=41.0)
    index.index_recording(
        "rec2",
        "다른회의.wav",
        2.0,
        [{"start": 0.0, "end": 2.0, "speaker": "", "text": "다른 회의에서는 잡담만 했습니다."}],
    )
    evidence = find_evidence(index, "예산은 얼마로 정했지?")
    assert {item["recording_id"] for item in evidence} == {"rec1"}
    assert evidence[0]["start"] == 22.8


def test_find_evidence_can_be_limited_to_one_recording(tmp_path):
    index = SearchIndex(tmp_path / "index.db")
    index.index_recording("rec1", "a.wav", 1.0, SEGMENTS)
    index.index_recording("rec2", "b.wav", 2.0, SEGMENTS)
    evidence = find_evidence(index, "예산", recording_id="rec2")
    assert {item["recording_id"] for item in evidence} == {"rec2"}


def test_find_evidence_without_content_words_does_not_search(tmp_path):
    index = SearchIndex(tmp_path / "index.db")
    index.index_recording("rec1", "a.wav", 1.0, SEGMENTS)
    assert find_evidence(index, "얼마야?") == []


def test_evidence_block_has_number_time_and_speaker():
    evidence = rank_segments("예산 증액", SEGMENTS, labels=LABELS)
    block = evidence_block(evidence)
    assert block.startswith("[1] (")
    assert "박 팀장:" in block or "김 대리:" in block


# --- AC-1 답 + 근거 -------------------------------------------------------
def test_answer_comes_with_evidence():
    """AC-1: 답변 텍스트와 근거 세그먼트가 함께 돌아온다."""
    evidence = rank_segments("예산은 얼마로 정했지?", SEGMENTS, recording_id="rec1")
    result = ask_question("예산은 얼마로 정했지?", evidence, asker=FakeAsker())
    body = result.as_dict()
    assert body["answer"] == "예산은 10퍼센트 증액으로 결정했습니다."
    assert body["status"] == "answered"
    assert body["evidence"]
    assert body["model_called"] is True
    assert body["backend"] == "fake"


def test_prompt_contains_only_the_evidence_not_the_whole_transcript():
    """전사문 전체를 넣지 않는다 — 근거 문장만 준다(범위 밖 방식 금지)."""
    evidence = rank_segments("예산", SEGMENTS[:2], recording_id="rec1")
    asker = FakeAsker()
    ask_question("예산", evidence, asker=asker)
    prompt = asker.prompts[0]
    assert "예산 심의 회의" in prompt
    assert "백업은 이번 달" not in prompt


def test_plain_text_answer_is_accepted():
    """작은 모델이 JSON을 잃고 답만 주어도 버리지 않는다."""
    evidence = rank_segments("예산", SEGMENTS)
    result = ask_question("예산", evidence, asker=FakeAsker(raw="예산을 10퍼센트 증액했습니다."))
    assert result.answer == "예산을 10퍼센트 증액했습니다."


def test_korean_answer_key_is_accepted():
    evidence = rank_segments("예산", SEGMENTS)
    result = ask_question("예산", evidence, asker=FakeAsker(payload={"답변": "증액했습니다."}))
    assert result.answer == "증액했습니다."


def test_empty_model_response_is_an_error():
    evidence = rank_segments("예산", SEGMENTS)
    with pytest.raises(AskError):
        ask_question("예산", evidence, asker=FakeAsker(raw="   "))


def test_empty_question_is_refused():
    with pytest.raises(AskError):
        ask_question("   ", rank_segments("예산", SEGMENTS), asker=FakeAsker())


# --- AC-3 근거 밖 내용 표시 -----------------------------------------------
def test_number_not_in_evidence_is_marked_unsupported():
    """AC-3: 근거에 없는 숫자를 답에 넣으면 표시된다."""
    evidence = rank_segments("예산", SEGMENTS, recording_id="rec1")
    result = ask_question(
        "예산은 얼마로 정했지?",
        evidence,
        asker=FakeAsker(payload={"answer": "예산을 30퍼센트 증액했습니다."}),
    )
    assert result.unsupported == ["30퍼센트"]
    assert any("확인되지 않는" in note for note in result.notes)


def test_answer_grounded_in_evidence_has_no_unsupported_terms():
    evidence = rank_segments("예산", SEGMENTS, recording_id="rec1")
    result = ask_question(
        "예산은 얼마로 정했지?",
        evidence,
        asker=FakeAsker(payload={"answer": "예산을 10퍼센트 증액하기로 했습니다."}),
    )
    assert result.unsupported == []


def test_model_saying_it_could_not_answer_is_noted():
    evidence = rank_segments("예산", SEGMENTS)
    result = ask_question("예산", evidence, asker=FakeAsker(payload={"answer": "근거에서 찾지 못했습니다."}))
    assert any("찾지 못했다" in note for note in result.notes)


# --- AC-5 근거 없음 -------------------------------------------------------
def test_no_evidence_means_no_model_call():
    """AC-5: 관련 근거가 없으면 모델을 부르지 않고 not_found."""
    asker = FakeAsker()
    result = ask_question("터키 여행 계획은?", [], asker=asker)
    assert result.status == "not_found"
    assert result.model_called is False
    assert asker.prompts == []
    assert "찾지 못했습니다" in result.answer


# --- AC-4 로컬만 ----------------------------------------------------------
def test_remote_model_url_is_refused_before_any_request(monkeypatch):
    """AC-4: 주소가 로컬이 아니면 요청 전에 503 — 연결 시도 0건."""
    attempts: list[str] = []
    real_connect = socket.socket.connect

    def guarded(self, address, *args, **kwargs):
        attempts.append(str(address))
        return real_connect(self, address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    settings = Settings(summarizer="ollama", summarize_url="https://api.example.com")
    with pytest.raises(AskError):
        build_asker(settings)
    assert attempts == []


def test_off_model_is_an_error():
    with pytest.raises(AskError):
        build_asker(Settings(summarizer="none"))


def test_model_setting_switches_answer_model():
    asker = build_asker(Settings(summarizer="ollama", ask_model="qwen2.5:3b-instruct"))
    assert isinstance(asker, OllamaSummarizer)
    assert asker.model == "qwen2.5:3b-instruct"


def test_default_answer_model_is_the_summary_model():
    asker = build_asker(Settings(summarizer="ollama", summarize_model="qwen2.5:1.5b-instruct"))
    assert asker.model == "qwen2.5:1.5b-instruct"


def test_unreachable_model_is_an_ask_error(monkeypatch):
    import voicetotext.summarize as module

    def boom(url, payload, timeout):
        raise OSError("연결 거부")

    monkeypatch.setattr(module, "_post_json", boom)
    asker = OllamaSummarizer()
    evidence = rank_segments("예산", SEGMENTS)
    with pytest.raises(SummaryError):
        ask_question("예산", evidence, asker=asker)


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


def client_with_job(tmp_path, monkeypatch, asker=None, **overrides):
    """전사까지 끝낸 클라이언트.

    ``asker``를 주면 답변기 선택(``ask.build_asker``)을 바꿔 실제 모델을 부르지 않는다.
    주지 않으면 설정 그대로다(모델 꺼짐을 검사할 때).
    """
    from fastapi.testclient import TestClient

    import voicetotext.ask as ask_module

    if asker is not None:
        fake = asker
        monkeypatch.setattr(
            ask_module, "build_asker", lambda settings, asker=None: asker or fake
        )
    settings = Settings(
        work_dir=str(tmp_path / "work"),
        data_dir=str(tmp_path / "data"),
        engine="faster-whisper",
        summarizer="none",
        **overrides,
    )
    client = TestClient(create_app(settings, engine=FakeEngine()))
    response = client.post(
        "/jobs",
        files={
            "file": (
                "clip.wav",
                make_tone(tmp_path / "clip.wav", seconds=1.0).read_bytes(),
                "audio/wav",
            )
        },
    )
    job_id = response.json()["id"]
    assert wait_done(client, job_id)["state"] == "done"
    return client, job_id

def test_ask_endpoint_answers_with_evidence(tmp_path, monkeypatch):
    asker = FakeAsker()
    client, job_id = client_with_job(tmp_path, monkeypatch, asker)
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")

    got = client.post(f"/jobs/{job_id}/ask", json={"question": "예산은 얼마로 정했지?"})
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["answer"] == "예산은 10퍼센트 증액으로 결정했습니다."
    assert body["status"] == "answered"
    evidence = body["evidence"][0]
    assert evidence["recording_id"] == job_id
    assert evidence["start"] == 22.8
    assert evidence["speaker"] == "화자1"
    assert evidence["text"]
    assert body["unsupported"] == []


def test_ask_endpoint_marks_numbers_outside_evidence(tmp_path, monkeypatch):
    asker = FakeAsker(payload={"answer": "예산을 30퍼센트 증액했습니다."})
    client, job_id = client_with_job(tmp_path, monkeypatch, asker)
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    body = client.post(f"/jobs/{job_id}/ask", json={"question": "예산은 얼마로 정했지?"}).json()
    assert body["unsupported"] == ["30퍼센트"]


def test_ask_endpoint_without_evidence_does_not_call_model(tmp_path, monkeypatch):
    asker = FakeAsker()
    client, job_id = client_with_job(tmp_path, monkeypatch, asker)
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    body = client.post(f"/jobs/{job_id}/ask", json={"question": "터키 여행 계획은?"}).json()
    assert body["status"] == "not_found"
    assert body["model_called"] is False
    assert asker.prompts == []


def test_ask_unknown_job_is_404(tmp_path, monkeypatch):
    client, _ = client_with_job(tmp_path, monkeypatch, FakeAsker())
    got = client.post("/jobs/nope/ask", json={"question": "예산?"})
    assert got.status_code == 404


def test_ask_empty_question_is_422(tmp_path, monkeypatch):
    client, job_id = client_with_job(tmp_path, monkeypatch, FakeAsker())
    assert client.post(f"/jobs/{job_id}/ask", json={"question": ""}).status_code == 422


def test_ask_endpoint_is_503_when_model_is_off(tmp_path, monkeypatch):
    """AC-4: 모델이 꺼져 있으면 외부로 보내지 않고 503."""
    client, job_id = client_with_job(tmp_path, monkeypatch, None)
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    got = client.post(f"/jobs/{job_id}/ask", json={"question": "예산?"})
    assert got.status_code == 503
    assert "꺼져" in got.text


def test_ask_endpoint_is_503_for_remote_model_address(tmp_path):
    from fastapi.testclient import TestClient

    settings = Settings(
        work_dir=str(tmp_path / "work"),
        data_dir=str(tmp_path / "data"),
        summarizer="ollama",
        summarize_url="https://api.example.com",
    )
    client = TestClient(create_app(settings, engine=FakeEngine()))
    response = client.post(
        "/jobs",
        files={
            "file": (
                "clip.wav",
                make_tone(tmp_path / "clip.wav", seconds=1.0).read_bytes(),
                "audio/wav",
            )
        },
    )
    job_id = response.json()["id"]
    assert wait_done(client, job_id)["state"] == "done"
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    got = client.post(f"/jobs/{job_id}/ask", json={"question": "예산은 얼마?"})
    assert got.status_code == 503


def test_library_ask_uses_the_index(tmp_path, monkeypatch):
    client, job_id = client_with_job(tmp_path, monkeypatch, FakeAsker())
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    from voicetotext.search import index_job

    index_job(client.app.state.settings, client.app.state.store.get(job_id))
    body = client.post("/ask", json={"question": "예산은 얼마로 정했지?"}).json()
    assert body["evidence"][0]["recording_id"] == job_id
    assert body["answer"]


def test_library_ask_uses_speaker_names_from_labels(tmp_path, monkeypatch):
    """보관함 질문의 근거에도 붙인 화자 이름이 나온다(색인에는 화자1만 있다)."""
    client, job_id = client_with_job(tmp_path, monkeypatch, FakeAsker())
    client.app.state.store.update(
        job_id,
        segments=[dict(s) for s in SEGMENTS],
        language="ko",
        speaker_labels=LABELS,
    )
    from voicetotext.search import index_job

    index_job(client.app.state.settings, client.app.state.store.get(job_id))
    body = client.post("/ask", json={"question": "예산은 얼마로 정했지?"}).json()
    assert body["evidence"][0]["speaker"] == "화자1"
    assert body["evidence"][0]["speaker_name"] == "박 팀장"


def test_library_ask_without_evidence_does_not_call_model(tmp_path, monkeypatch):
    asker = FakeAsker()
    client, job_id = client_with_job(tmp_path, monkeypatch, asker)
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    from voicetotext.search import index_job

    index_job(client.app.state.settings, client.app.state.store.get(job_id))
    body = client.post("/ask", json={"question": "터키 여행 계획은?"}).json()
    assert body["status"] == "not_found"
    assert asker.prompts == []
