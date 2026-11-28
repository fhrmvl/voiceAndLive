"""요약(Issue #13) — 로컬 모델만 쓰기·인용 검사·근거 붙이기·map-reduce.

AC-1(5문장 이내·고유명사 원문 존재), AC-2(decisions·todos 배열·todos 근거),
AC-3(60분 처리·시간 기준), AC-4(외부 API 없이 동작)를 가짜 모델로 검사한다.
실제 모델 검증은 docs/verification-issue-13.md에 있다.
"""

from __future__ import annotations

import json

import pytest
from conftest import FakeEngine, make_tone

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext.jobs import Job
from voicetotext.summarize import (
    SUMMARY_BACKENDS,
    LlamaCppSummarizer,
    OllamaSummarizer,
    SummaryError,
    build_summarizer,
    check_local_url,
    clean_summary,
    drop_unsupported,
    limit_sentences,
    load_summary,
    make_chunks,
    normalize_summary,
    parse_json_response,
    pick_evidence,
    proper_nouns,
    save_summary,
    split_sentences,
    summarize_job,
    summarize_segments,
    unsupported_terms,
)

SEGMENTS = [
    {"start": 0.0, "end": 6.2, "speaker": "화자1", "text": "자, 오늘 예산 심의 회의 시작하겠습니다."},
    {"start": 6.5, "end": 12.0, "speaker": "화자2", "text": "저희 팀은 신규 장비 구매가 밀려서 78퍼센트 정도였습니다."},
    {"start": 16.2, "end": 22.5, "speaker": "화자2", "text": "저는 10퍼센트 증액을 요청드리고 싶습니다."},
    {"start": 22.8, "end": 31.0, "speaker": "화자1", "text": "그럼 예산은 10퍼센트 증액으로 결정하겠습니다. 김 대리님이 다음 주 금요일까지 보고서를 제출해 주세요."},
    {"start": 36.4, "end": 41.0, "speaker": "화자1", "text": "그리고 화상회의 녹화본 백업은 이번 달 안으로 끝내죠."},
]


class FakeSummarizer:
    """모델 없이 요약 흐름을 검사하는 가짜 요약기.

    ``responses``를 주면 호출 순서대로 꺼내 쓴다(map 단계를 흉내 낼 때).
    """

    name = "fake"
    model = "fake-1"

    def __init__(self, payload=None, responses: list[str] | None = None):
        self.payload = payload or {
            "summary": "예산을 10퍼센트 증액하기로 결정했습니다.",
            "topics": ["예산", "증액"],
            "decisions": ["예산 10퍼센트 증액 결정"],
            "todos": ["김 대리가 보고서를 제출"],
            "sentiment": "긍정적",
        }
        self.responses = list(responses or [])
        self.prompts: list[str] = []

    def generate(self, system: str, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.responses:
            return self.responses.pop(0)
        return json.dumps(self.payload, ensure_ascii=False)


def make_job(segments=None, **kwargs) -> Job:
    job = Job(id="job-13", filename="회의.wav")
    job.state = "done"
    job.segments = [dict(s) for s in (SEGMENTS if segments is None else segments)]
    job.transcript = " ".join(str(s.get("text", "")) for s in job.segments)
    job.duration_seconds = 45.0
    job.speaker_labels = {"화자1": "박 팀장", "화자2": "김 대리"}
    for key, value in kwargs.items():
        setattr(job, key, value)
    return job


# --- AC-1 요약문·고유명사 --------------------------------------------------


def test_summary_is_five_sentences_at_most():
    six = " ".join(f"문장 번호 {i}입니다." for i in range(1, 7))
    assert len(split_sentences(six)) == 6
    got = limit_sentences(six)
    assert len(split_sentences(got)) == 5
    assert got.startswith("문장 번호 1입니다.")
    assert "문장 번호 6입니다." not in got


def test_short_summary_is_not_cut():
    short = "예산을 증액했습니다. 보고서를 제출합니다."
    assert limit_sentences(short) == short


def test_instruction_echo_and_same_sentence_are_removed():
    """모델이 지시문을 옮긴 문장과 같은 문장 반복은 요약에서 덜어 낸다.

    실제 검증에서 1.5B 모델이 "전사문은 회의록의 요약을 위해 5문장 이내로 요약했습니다."를
    첫 문장으로 내보냈다.
    """
    text = (
        "전사문은 회의록의 요약을 위해 5문장 이내로 요약했습니다. "
        "예산을 10퍼센트 증액하기로 결정했습니다. "
        "예산을 10퍼센트 증액하기로 결정했습니다."
    )
    cleaned = clean_summary(text)
    assert "5문장 이내" not in cleaned
    assert cleaned == "예산을 10퍼센트 증액하기로 결정했습니다."


def test_clean_summary_keeps_text_when_every_sentence_looks_like_an_echo():
    """전부 걸러도 빈 요약을 만들지는 않는다."""
    assert clean_summary("전사문은 다음 5문장 이내로 요약") != ""


def test_proper_nouns_picks_numbers_latin_titles_and_quotes():
    text = '김 대리님이 10퍼센트 증액과 Zoom 사용을 "신규 백업" 계획으로 정리했습니다.'
    found = proper_nouns(text)
    assert "10퍼센트" in found
    assert "Zoom" in found
    assert "김 대리" in found  # 직함이 붙은 이름
    assert "신규 백업" in found


def test_numbers_in_summary_must_exist_in_source():
    """AC-1: 요약의 고유명사가 원문에 없으면 문제로 잡는다."""
    assert unsupported_terms("예산을 30퍼센트 늘렸습니다.", "예산을 10퍼센트 늘렸습니다.") == [
        "30퍼센트"
    ]
    assert unsupported_terms("예산을 10퍼센트 늘렸습니다.", "예산을 10퍼센트 늘렸습니다.") == []


def test_percent_and_word_forms_are_the_same_number():
    """``10%``와 ``10퍼센트``는 표기만 다르다 — 없는 내용으로 몰지 않는다."""
    assert unsupported_terms("예산 10% 증액", "예산 10퍼센트 증액") == []


def test_percent_with_space_from_asr_is_the_same_number():
    """ASR은 ``10 %``처럼 띄어 쓰기도 한다 — 실제 검증에서 요약 문장이 버려졌다."""
    assert unsupported_terms("예산 10% 증액", "내년 예산은 10 % 중액으로 결정") == []
    assert unsupported_terms("예산 10 퍼센트 증액", "예산은 10%입니다") == []


def test_fabricated_sentence_is_dropped():
    summary = "예산을 10퍼센트 증액했습니다. 김 부장님이 3월에 재검토합니다."
    kept, missing = drop_unsupported(summary, "예산을 10퍼센트 증액했습니다.")
    assert "재검토" not in kept
    assert "3월" in missing


def test_summary_never_becomes_empty():
    """전부 걸러도 빈 요약을 주지 않는다 — 요약이 사라지는 것이 더 나쁘다."""
    kept, _missing = drop_unsupported("Zoom 3월 40퍼센트", "전혀 다른 원문")
    assert kept.strip()


# --- AC-2 decisions·todos·근거 ---------------------------------------------


def test_decisions_and_todos_are_arrays_with_evidence():
    result = summarize_segments(SEGMENTS, FakeSummarizer(), labels={"화자1": "박 팀장"})
    assert len(result.decisions) > 0
    assert len(result.todos) > 0
    for todo in result.todos:
        assert todo["evidence"], "할 일마다 근거 문장이 있어야 한다"
        # 근거는 모델이 만든 문장이 아니라 원문 세그먼트에서 온 것이어야 한다.
        assert todo["evidence"] in [s["text"] for s in SEGMENTS]
        assert todo["start"] >= 0.0


def test_evidence_comes_from_the_original_segments():
    segments = [
        {"start": 0.0, "end": 2.0, "text": "예산 이야기를 합니다."},
        {"start": 2.0, "end": 5.0, "text": "김 대리가 다음 주까지 보고서를 제출합니다."},
    ]
    evidence = pick_evidence("김 대리가 보고서를 제출", segments)
    assert evidence is not None
    assert evidence["start"] == 2.0
    assert evidence["text"] == "김 대리가 다음 주까지 보고서를 제출합니다."


def test_evidence_is_none_when_nothing_matches():
    assert pick_evidence("터키 여행 계획", SEGMENTS) is None


def test_merge_keeps_the_longer_of_two_similar_items():
    """비슷한 항목은 **더 긴 쪽**을 남긴다 — 짧은 쪽만 남기면 정보가 사라진다."""
    from voicetotext.summarize import _merge_items

    target: list[str] = ["예산 결정"]
    _merge_items(target, ["예산을 10퍼센트 증액하기로 결정"])
    assert target == ["예산을 10퍼센트 증액하기로 결정"]


def test_topic_word_is_not_a_decision():
    """주제 낱말을 결정으로 올린 경우 — 결졍 목록이 아니다(실제 검증에서 발생)."""
    payload = {
        "summary": "예산을 증액했습니다.",
        "topics": ["예산"],
        "decisions": ["지평률", "예산 결정", "예산을 10퍼센트 증액하기로 결정"],
        "todos": [],
        "sentiment": "중립",
    }
    result = summarize_segments(SEGMENTS, FakeSummarizer(payload))
    assert result.decisions == ["예산을 10퍼센트 증액하기로 결정"]
    assert any("결정으로 보기 어려운" in note for note in result.notes)


def test_non_action_item_is_not_reported_as_todo():
    """회의를 여는 말은 할 일이 아니다(실제 60분 검증에서 할 일로 올라왔다)."""
    payload = {
        "summary": "예산을 증액했습니다.",
        "topics": ["예산"],
        "decisions": [],
        "todos": ["예산 심의 회의 시작", "김 대리가 보고서를 제출"],
        "sentiment": "중립",
    }
    result = summarize_segments(SEGMENTS, FakeSummarizer(payload))
    assert [t["text"] for t in result.todos] == ["김 대리가 보고서를 제출"]
    assert any("할 일로 보기 어려운" in note for note in result.notes)


def test_todo_without_evidence_is_reported_not_hidden():
    """근거를 못 찾았으면 조용히 넘기지 않고 사유를 남긴다."""
    payload = {
        "summary": "예산을 증액했습니다.",
        "topics": ["예산"],
        "decisions": [],
        "todos": ["터키 여행 계획을 점검하기"],
        "sentiment": "중립",
    }
    result = summarize_segments(SEGMENTS, FakeSummarizer(payload))
    assert result.todos[0]["evidence"] is None
    assert any("근거" in note for note in result.notes)


def test_fabricated_decision_is_removed():
    payload = {
        "summary": "예산을 증액했습니다.",
        "topics": ["예산"],
        "decisions": ["예산 10퍼센트 증액 결정", "3월 15일 재검토 결정"],
        "todos": [],
        "sentiment": "중립",
    }
    result = summarize_segments(SEGMENTS, FakeSummarizer(payload))
    assert result.decisions == ["예산 10퍼센트 증액 결정"]
    assert any("결정" in note for note in result.notes)


def test_answer_without_json_is_reported_as_error():
    with pytest.raises(SummaryError):
        summarize_segments(SEGMENTS, FakeSummarizer(responses=["요약은 여기 있습니다"]))


def test_json_inside_code_fence_is_accepted():
    raw = '```json\n{"summary": "예산 증액", "topics": [], "decisions": [], "todos": []}\n```'
    assert parse_json_response(raw)["summary"] == "예산 증액"


def test_json_with_chatty_prefix_is_accepted():
    raw = '다음과 같습니다.\n{"summary": "예산 증액"}'
    assert parse_json_response(raw)["summary"] == "예산 증액"


def test_string_values_are_split_into_lists():
    """모델이 배열 대신 줄바꿈·쉼표 문자열을 줘도 받아 준다."""
    got = normalize_summary(
        {"summary": "예산을 증액했습니다.", "topics": "예산, 증액, 보고서", "todos": "보고서 제출\n백업 마무리"}
    )
    assert got["topics"] == ["예산", "증액", "보고서"]
    assert got["todos"] == ["보고서 제출", "백업 마무리"]


def test_sentence_with_comma_is_not_split():
    """결정·할 일 문장 안의 쉼표는 목록 구분이 아니다."""
    got = normalize_summary(
        {"summary": "예산을 증액했습니다.", "decisions": "예산을 늘리고, 보고서를 쓴다"}
    )
    assert got["decisions"] == ["예산을 늘리고, 보고서를 쓴다"]


def test_topic_list_in_summary_slot_is_moved_to_topics():
    """작은 모델은 요약 자리에 주제 낱말을 늘어놓기도 한다(실제 검증에서 발생)."""
    got = normalize_summary(
        {"summary": "집행률, 장비 구매, 보안 교육", "topics": [], "decisions": [], "todos": []}
    )
    assert got["summary"] == ""
    assert got["topics"] == ["집행률", "장비 구매", "보안 교육"]


def test_missing_summary_falls_back_to_source_excerpt():
    """요약문이 없으면 원문 문장을 골라 발췌 요약을 만든다 — 빈 요약을 주지 않는다."""
    payload = {"summary": "예산, 증액", "topics": [], "decisions": [], "todos": []}
    result = summarize_segments(SEGMENTS, FakeSummarizer(payload))
    assert result.summary
    assert any(sentence in " ".join(s["text"] for s in SEGMENTS) for sentence in split_sentences(result.summary))
    assert any("발췌" in note for note in result.notes)


def test_schema_drift_is_retried_with_half_the_chunk():
    """형식을 잃은 응답을 받으면 구간을 나눠 다시 묻는다(1.5B 모델 대응).

    실제 검증에서 긴 입력에 ``{"meeting": {...}}`` 같은 다른 JSON을 냈다.
    """
    drifted = json.dumps({"meeting": {"1": {"topic": "예산"}}}, ensure_ascii=False)
    lines = [f"{i}번째 발언입니다. 예산을 논의합니다." for i in range(8)]
    segments = [{"start": float(i), "end": float(i) + 1, "text": t} for i, t in enumerate(lines)]
    fake = FakeSummarizer(responses=[drifted, drifted, drifted, drifted, drifted, drifted, drifted, drifted])
    result = summarize_segments(segments, fake, chunk_chars=10_000)
    assert any("반으로 나눠" in note for note in result.notes)
    assert len(fake.prompts) > 1
    # 끝까지 형식을 못 지켜도 예외를 던지지 않고 원문 발췌로 채운다.
    assert result.summary


def test_partials_are_merged_without_another_model_call():
    parts = [
        {"summary": "예산을 증액했습니다.", "topics": ["예산"], "decisions": ["증액 결정"], "todos": ["보고서 제출"], "sentiment": "긍정"},
        {"summary": "백업을 마무리합니다.", "topics": ["백업"], "decisions": [], "todos": ["백업 마무리"], "sentiment": ""},
    ]
    from voicetotext.summarize import _merge_partials

    merged = _merge_partials(parts)
    assert merged["summary"] == "예산을 증액했습니다. 백업을 마무리합니다."
    assert merged["topics"] == ["예산", "백업"]
    assert merged["decisions"] == ["증액 결정"]
    assert merged["todos"] == ["보고서 제출", "백업 마무리"]
    assert merged["sentiment"] == "긍정"


# --- AC-3 map-reduce ------------------------------------------------------


def test_long_transcript_is_split_and_reduced():
    lines = [f"{i}번째 문장입니다. 회의 내용을 길게 적습니다." for i in range(400)]
    summarizer = FakeSummarizer()
    result = summarize_segments(SEGMENTS, summarizer, chunk_chars=600)
    assert result.chunks == 1  # 첫 호출은 짧은 전사문

    fake = FakeSummarizer()
    long_segments = [
        {"start": float(i), "end": float(i) + 1.0, "text": line} for i, line in enumerate(lines)
    ]
    result = summarize_segments(long_segments, fake, chunk_chars=600)
    assert result.chunks > 1, "긴 전사문은 나눠 요약해야 한다"
    # 나눈 구간 수만큼만 모델을 부른다 — 합치기는 코드로 한다(형식 이탈 방지).
    assert len(fake.prompts) == result.chunks
    assert any("구간" in note for note in result.notes)


def test_chunks_do_not_split_a_line():
    lines = ["가" * 100, "나" * 100, "다" * 100]
    chunks = make_chunks(lines, chunk_chars=500)
    assert len(chunks) == 1  # 500 이하이므로 나누지 않는다
    chunks = make_chunks(lines, chunk_chars=1000)
    for chunk in chunks:
        for line in chunk.splitlines():
            assert line in lines


def test_budget_is_twice_the_audio_duration():
    """AC-3: 처리 시간이 전사 시간의 2배를 넘지 않는지 판단할 수 있어야 한다."""
    result = summarize_segments(SEGMENTS, FakeSummarizer(), duration_seconds=1800.0)
    assert result.budget_seconds == 3600.0
    assert result.as_dict()["within_budget"] is True


# --- AC-4 로컬만 ----------------------------------------------------------


def test_remote_url_is_refused():
    with pytest.raises(SummaryError):
        check_local_url("https://api.example.com")
    with pytest.raises(SummaryError):
        OllamaSummarizer(url="http://192.168.0.10:11434")
    with pytest.raises(SummaryError):
        LlamaCppSummarizer(url="http://ollama.example.com:8080")


def test_local_urls_are_accepted():
    assert check_local_url("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert check_local_url("http://localhost:8080")


def test_setting_switch_selects_summarizer():
    assert isinstance(build_summarizer(Settings(summarizer="ollama")), OllamaSummarizer)
    assert isinstance(build_summarizer(Settings(summarizer="llamacpp")), LlamaCppSummarizer)
    assert set(SUMMARY_BACKENDS) == {"ollama", "llamacpp"}


def test_unknown_or_off_summarizer_is_rejected():
    for name in ("openai", "none", ""):
        with pytest.raises(SummaryError):
            build_summarizer(Settings(summarizer=name))


def test_ollama_payload_forces_json_and_local_model(monkeypatch):
    """``format: json``이 없으면 작은 모델이 지시문을 값으로 베낀다."""
    calls: list[dict] = []

    def fake_post(url, payload, timeout):
        calls.append({"url": url, "payload": payload, "timeout": timeout})
        return {"message": {"content": '{"summary": "예산 증액"}'}}

    import voicetotext.summarize as module

    monkeypatch.setattr(module, "_post_json", fake_post)
    summarizer = OllamaSummarizer("qwen2.5:1.5b-instruct")
    got = summarizer.generate("system", "prompt")

    assert got == '{"summary": "예산 증액"}'
    assert calls[0]["url"] == "http://127.0.0.1:11434/api/chat"
    assert calls[0]["payload"]["format"] == "json"
    assert calls[0]["payload"]["model"] == "qwen2.5:1.5b-instruct"
    assert calls[0]["payload"]["options"]["temperature"] == 0


def test_llamacpp_uses_openai_compatible_path(monkeypatch):
    calls: list[dict] = []

    def fake_post(url, payload, timeout):
        calls.append({"url": url, "payload": payload})
        return {"choices": [{"message": {"content": '{"summary": "요약"}'}}]}

    import voicetotext.summarize as module

    monkeypatch.setattr(module, "_post_json", fake_post)
    assert LlamaCppSummarizer().generate("system", "prompt") == '{"summary": "요약"}'
    assert calls[0]["url"] == "http://127.0.0.1:8080/v1/chat/completions"


def test_unreachable_model_is_a_summary_error(monkeypatch):
    import voicetotext.summarize as module

    def boom(url, payload, timeout):
        raise OSError("연결 거부")

    monkeypatch.setattr(module, "_post_json", boom)
    with pytest.raises(SummaryError):
        OllamaSummarizer().generate("system", "prompt")


# --- 보관 -----------------------------------------------------------------


def test_summary_is_saved_and_loaded(tmp_path):
    settings = Settings(data_dir=str(tmp_path / "data"))
    payload = {"summary": "예산 증액", "topics": ["예산"]}
    saved_at = save_summary(settings, "job-13", payload)
    assert saved_at > 0
    assert load_summary(settings, "job-13") == payload
    assert load_summary(settings, "nope") is None


def test_edited_segments_are_summarized(tmp_path):
    """편집한 문장이 요약 대상이 되어야 한다(Issue #10과 이어진다)."""
    from voicetotext.edits import save_segments

    settings = Settings(data_dir=str(tmp_path / "data"))
    edited = [{"start": 0.0, "end": 3.0, "text": "수정된 문장만 남겼습니다."}]
    save_segments(settings, "job-13", edited)
    summary = summarize_job(make_job(), settings, summarizer=FakeSummarizer())
    assert summary.summary
    assert summary.model == "fake-1"


def test_job_without_text_is_an_error(tmp_path):
    job = make_job(segments=[], transcript="")
    with pytest.raises(SummaryError):
        summarize_job(job, Settings(data_dir=str(tmp_path / "data")), summarizer=FakeSummarizer())


def test_transcript_without_segments_is_summarized_as_one_block(tmp_path):
    job = make_job(segments=[], transcript="세그먼트 없이 전사문만 있습니다.", duration_seconds=5.0)
    summary = summarize_job(job, Settings(data_dir=str(tmp_path / "data")), summarizer=FakeSummarizer())
    assert summary.chunks == 1
    assert summary.summary


def test_speaker_labels_are_used_in_prompt():
    summarizer = FakeSummarizer()
    summarize_segments(SEGMENTS, summarizer, labels={"화자1": "박 팀장", "화자2": "김 대리"})
    assert "박 팀장:" in summarizer.prompts[0]
    assert "김 대리:" in summarizer.prompts[0]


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


def client_with_job(tmp_path, monkeypatch, summarizer=None):
    """전사까지 끝낸 클라이언트. 요약기는 가짜로 바꿔 실제 모델을 부르지 않는다."""
    from fastapi.testclient import TestClient
    import voicetotext.summarize as summarize_module

    if summarizer is not None:
        monkeypatch.setattr(
            summarize_module, "build_summarizer", lambda settings: summarizer
        )
    settings = Settings(
        work_dir=str(tmp_path / "work"),
        data_dir=str(tmp_path / "data"),
        engine="faster-whisper",
        summarizer="none",
    )
    client = TestClient(create_app(settings, engine=FakeEngine()))
    response = client.post(
        "/jobs",
        files={"file": ("clip.wav", make_tone(tmp_path / "clip.wav", seconds=1.0).read_bytes(), "audio/wav")},
    )
    job_id = response.json()["id"]
    assert wait_done(client, job_id)["state"] == "done"
    return client, job_id


def test_summarize_endpoint_returns_structured_result(tmp_path, monkeypatch):
    client, job_id = client_with_job(tmp_path, monkeypatch, FakeSummarizer())
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")

    got = client.post(f"/jobs/{job_id}/summarize")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["summary"]
    assert body["decisions"]
    assert body["todos"][0]["evidence"]
    assert body["backend"] == "fake"
    assert body["saved_at"] > 0

    again = client.get(f"/jobs/{job_id}/summary")
    assert again.status_code == 200
    assert again.json()["summary"] == body["summary"]
    assert again.json()["todos"] == body["todos"]


def test_summary_before_any_summary_is_404(tmp_path, monkeypatch):
    client, job_id = client_with_job(tmp_path, monkeypatch, FakeSummarizer())
    assert client.get(f"/jobs/{job_id}/summary").status_code == 404


def test_summarize_unknown_job_is_404(tmp_path, monkeypatch):
    client, _ = client_with_job(tmp_path, monkeypatch, FakeSummarizer())
    assert client.post("/jobs/nope/summarize").status_code == 404


def test_summarize_failure_is_503(tmp_path, monkeypatch):
    class BrokenSummarizer:
        name = "broken"
        model = "broken-1"

        def generate(self, system, prompt):
            raise SummaryError("모델 없음")

    client, job_id = client_with_job(tmp_path, monkeypatch, BrokenSummarizer())
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    got = client.post(f"/jobs/{job_id}/summarize")
    assert got.status_code == 503
    assert "모델 없음" in got.text


def test_summarize_off_by_setting_is_503(tmp_path, monkeypatch):
    """``VT_SUMMARIZER=none``이면 모델을 부르지 않고 503으로 알린다."""
    client, job_id = client_with_job(tmp_path, monkeypatch, None)
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    got = client.post(f"/jobs/{job_id}/summarize")
    assert got.status_code == 503
    assert "꺼져" in got.text
