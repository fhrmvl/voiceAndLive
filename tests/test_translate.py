"""번역(Issue #9) — 세그먼트 병렬 번역·언어 고르기·번역기 교체.

AC-1(세그먼트 수·translated_text 유지), AC-2(start·end 차이 0),
AC-3(설정만으로 번역기 교체), AC-4(유료 키 없이 동작)를 가짜 번역기로 검사한다.
실제 모델 검증은 실제 NLLB 호출 테스트와 docs/verification-issue-9.md에 있다.
"""

from __future__ import annotations

import pytest
from conftest import FakeEngine, make_tone

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext.jobs import Job
from voicetotext.language import UnsupportedLanguage
from voicetotext.translate import (
    TRANSLATORS,
    LibreTranslateTranslator,
    NllbTranslator,
    TranslationError,
    build_translator,
    check_language,
    resolve_source,
    translate_job,
    translate_segments,
)


class UpperTranslator:
    """번역 흉내 — 길이를 유지하고 문장별로 바꿀 수 있게 한다."""

    name = "upper"

    def __init__(self, mapping: dict[str, str] | None = None, *, drop: bool = False):
        self.mapping = mapping or {}
        self.drop = drop
        self.calls: list[tuple[list[str], str, str]] = []

    def translate(self, texts: list[str], source: str, target: str) -> list[str]:
        self.calls.append((list(texts), source, target))
        out = [self.mapping.get(text, f"[{target}] {text}") for text in texts]
        return out[:-1] if self.drop else out


SEGMENTS = [
    {"start": 0.0, "end": 2.34, "text": "안녕하세요 오늘 회의를 시작하겠습니다", "speaker": "화자1"},
    {"start": 2.9, "end": 5.1, "text": "네 자료 먼저 공유드릴게요", "speaker": "화자2"},
    {"start": 65.0, "end": 67.5, "text": "다음 주에 다시 확인하죠", "speaker": "화자1"},
]


def make_job(segments=None, **kwargs) -> Job:
    job = Job(id="job-1", filename="meeting.wav")
    job.state = "done"
    job.segments = [dict(s) for s in (SEGMENTS if segments is None else segments)]
    job.transcript = " ".join(str(s.get("text", "")) for s in job.segments)
    job.duration_seconds = 90.0
    for key, value in kwargs.items():
        setattr(job, key, value)
    return job


# --- AC-1 세그먼트 수·번역문 ------------------------------------------------


def test_all_segments_get_translated_text():
    got = translate_segments(SEGMENTS, UpperTranslator(), "ko", "en")
    assert len(got) == len(SEGMENTS)
    assert [s["start"] for s in got] == [s["start"] for s in SEGMENTS]
    assert got[0]["translated_text"] == "[en] 안녕하세요 오늘 회의를 시작하겠습니다"
    assert got[0]["text"] == SEGMENTS[0]["text"]  # 원문은 남는다


def test_translation_keeps_segment_count_for_ten_segments():
    """AC-1: 10개를 번역해도 10개다."""
    segments = [{"start": i * 2.0, "end": i * 2.0 + 1.5, "text": f"문장 {i}"} for i in range(10)]
    got = translate_segments(segments, UpperTranslator(), "ko", "en")
    assert len(got) == 10
    assert all(segment["translated_text"] for segment in got)


def test_mismatched_count_is_an_error_not_silently_padded():
    """번역기가 문장을 빠뜨리면 자막이 밀리므로 조용히 넘어가지 않는다."""
    with pytest.raises(TranslationError):
        translate_segments(SEGMENTS, UpperTranslator(drop=True), "ko", "en")


def test_batching_sends_every_segment_once():
    translator = UpperTranslator()
    segments = [{"start": i, "end": i + 1, "text": f"s{i}"} for i in range(10)]
    translate_segments(segments, translator, "ko", "en", batch_size=4)
    sent = [text for texts, _, _ in translator.calls for text in texts]
    assert sent == [f"s{i}" for i in range(10)]
    assert [len(texts) for texts, _, _ in translator.calls] == [4, 4, 2]


def test_blank_segments_are_kept_with_empty_translation():
    segments = [
        {"start": 0.0, "end": 1.0, "text": "  "},
        {"start": 1.0, "end": 2.0, "text": "남는 문장"},
    ]
    got = translate_segments(segments, UpperTranslator(), "ko", "en")
    assert len(got) == 2
    assert got[0]["translated_text"] == ""
    assert got[1]["translated_text"].endswith("남는 문장")


# --- AC-2 타임스탬프 보존 ---------------------------------------------------


def test_timestamps_are_identical_to_the_original():
    got = translate_segments(SEGMENTS, UpperTranslator(), "ko", "en")
    for before, after in zip(SEGMENTS, got, strict=True):
        assert after["start"] == before["start"]
        assert after["end"] == before["end"]


def test_job_translation_keeps_every_timestamp():
    result = translate_job(
        make_job(language="ko"), Settings(), "en", translator=UpperTranslator()
    )
    assert [(s["start"], s["end"]) for s in result.segments] == [
        (s["start"], s["end"]) for s in SEGMENTS
    ]


# --- 언어 고르기 -----------------------------------------------------------


def test_target_language_is_normalized():
    assert check_language("EN") == "en"
    assert check_language("한국어") == "ko"
    assert check_language("ko-KR") == "ko"


def test_unknown_target_language_is_rejected():
    with pytest.raises(UnsupportedLanguage):
        check_language("fr")


def test_empty_target_language_is_rejected():
    with pytest.raises(UnsupportedLanguage):
        check_language(None)


def test_source_falls_back_to_detected_language():
    assert resolve_source(None, "ja") == "ja"
    assert resolve_source("ko", "ja") == "ko"  # 지정이 우선


def test_source_unknown_is_an_error():
    with pytest.raises(TranslationError):
        resolve_source(None, None)


def test_same_source_and_target_is_refused():
    """같은 언어면 모델을 돌리지 않고 요청 오류(422)로 돌려준다."""
    with pytest.raises(UnsupportedLanguage):
        translate_job(
            make_job(language="ko"), Settings(), "ko", translator=UpperTranslator()
        )


# --- AC-3 번역기 교체 ------------------------------------------------------


def test_setting_switch_selects_translator():
    assert isinstance(build_translator(Settings(translator="nllb")), NllbTranslator)
    assert isinstance(
        build_translator(Settings(translator="libretranslate")), LibreTranslateTranslator
    )
    assert set(TRANSLATORS) == {"nllb", "libretranslate"}


def test_unknown_or_off_translator_is_rejected():
    for name in ("deepl", "none", ""):
        with pytest.raises(TranslationError):
            build_translator(Settings(translator=name))


def test_same_language_does_not_call_the_model():
    """언어가 같으면 모델을 돌리지 않고 원문을 그대로 준다(낭비 방지)."""
    translator = NllbTranslator()
    assert translator.translate(["그대로"], "ko", "ko") == ["그대로"]
    assert translator._loaded is None  # 모델을 불러오지 않았다


def test_libretranslate_posts_batch_and_parses_list(monkeypatch):
    calls: list[dict] = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"translatedText": ["one", "two"]}

    import httpx

    def fake_post(url, json, timeout):
        calls.append({"url": url, "json": json, "timeout": timeout})
        return FakeResponse()

    monkeypatch.setattr(httpx, "post", fake_post)
    translator = LibreTranslateTranslator("http://127.0.0.1:5000/")
    got = translator.translate(["하나", "둘"], "ko", "en")

    assert got == ["one", "two"]
    assert calls[0]["url"] == "http://127.0.0.1:5000/translate"
    assert calls[0]["json"]["q"] == ["하나", "둘"]
    assert calls[0]["json"]["source"] == "ko"
    assert calls[0]["json"]["target"] == "en"


def test_libretranslate_single_string_response_is_accepted(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"translatedText": "하나"}

    import httpx

    monkeypatch.setattr(httpx, "post", lambda url, json, timeout: FakeResponse())
    assert LibreTranslateTranslator().translate(["one"], "en", "ko") == ["하나"]


def test_libretranslate_unreachable_is_a_translation_error(monkeypatch):
    import httpx

    def boom(url, json, timeout):
        raise ConnectionError("연결 거부")

    monkeypatch.setattr(httpx, "post", boom)
    with pytest.raises(TranslationError):
        LibreTranslateTranslator("http://127.0.0.1:5000").translate(["하나"], "ko", "en")


# --- 세그먼트가 없을 때 ----------------------------------------------------


def test_job_without_segments_translates_the_transcript():
    job = make_job(segments=[], transcript="세그먼트가 없는 전사문", duration_seconds=3.0, language="ko")
    result = translate_job(job, Settings(translator="none"), "en", translator=UpperTranslator())
    assert len(result.segments) == 1
    assert result.segments[0]["start"] == 0.0
    assert result.segments[0]["end"] == 3.0
    assert result.segments[0]["translated_text"].endswith("세그먼트가 없는 전사문")


def test_empty_transcript_is_an_error():
    with pytest.raises(TranslationError):
        translate_job(make_job(segments=[], transcript=""), Settings(), "en")


def test_speaker_names_follow_labels():
    job = make_job(language="ko", speaker_labels={"화자1": "김민수"})
    result = translate_job(job, Settings(), "en", translator=UpperTranslator())
    assert result.segments[0]["speaker_name"] == "김민수"
    assert result.segments[1]["speaker_name"] == "화자2"


def test_translation_dict_is_json_ready():
    result = translate_job(make_job(language="ko"), Settings(), "en", translator=UpperTranslator())
    payload = result.as_dict()
    assert payload["source_language"] == "ko"
    assert payload["target_language"] == "en"
    assert payload["translator"] == "upper"
    assert payload["text"].count("\n") == 2
    assert len(payload["segments"]) == 3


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


def client_with_job(tmp_path, monkeypatch, translator=None):
    """전사까지 끝낸 클라이언트. 번역기는 가짜로 바꿔 실제 모델을 부르지 않는다."""
    from fastapi.testclient import TestClient
    import voicetotext.translate as translate_module

    if translator is not None:
        monkeypatch.setattr(
            translate_module, "build_translator", lambda settings: translator
        )
    settings = Settings(work_dir=str(tmp_path / "work"), engine="faster-whisper", translator="none")
    client = TestClient(create_app(settings, engine=FakeEngine()))
    response = client.post(
        "/jobs",
        files={"file": ("clip.wav", make_tone(tmp_path / "clip.wav", seconds=1.0).read_bytes(), "audio/wav")},
    )
    job_id = response.json()["id"]
    assert wait_done(client, job_id)["state"] == "done"
    return client, job_id


def test_translate_endpoint_returns_parallel_segments(tmp_path, monkeypatch):
    client, job_id = client_with_job(tmp_path, monkeypatch, UpperTranslator())
    # 전사 결과에 세그먼트를 넣어 화자·타임스탬프가 보이게 한다.
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")

    got = client.post(f"/jobs/{job_id}/translate", json={"target": "en"})
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["source_language"] == "ko"
    assert body["target_language"] == "en"
    assert len(body["segments"]) == 3
    assert body["segments"][0]["translated_text"]
    assert body["segments"][0]["start"] == 0.0

    again = client.get(f"/jobs/{job_id}/translation/en")
    assert again.status_code == 200
    assert again.json()["segments"] == body["segments"]


def test_translate_unknown_target_is_422(tmp_path, monkeypatch):
    client, job_id = client_with_job(tmp_path, monkeypatch, UpperTranslator())
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    assert client.post(f"/jobs/{job_id}/translate", json={"target": "fr"}).status_code == 422


def test_translate_without_target_is_422(tmp_path, monkeypatch):
    client, job_id = client_with_job(tmp_path, monkeypatch, UpperTranslator())
    assert client.post(f"/jobs/{job_id}/translate", json={}).status_code == 422


def test_translate_unknown_job_is_404(tmp_path, monkeypatch):
    client, _ = client_with_job(tmp_path, monkeypatch, UpperTranslator())
    assert client.post("/jobs/nope/translate", json={"target": "en"}).status_code == 404


def test_translation_get_without_previous_translation_is_404(tmp_path, monkeypatch):
    client, job_id = client_with_job(tmp_path, monkeypatch, UpperTranslator())
    assert client.get(f"/jobs/{job_id}/translation/ja").status_code == 404


def test_translation_get_unknown_language_is_422(tmp_path, monkeypatch):
    client, job_id = client_with_job(tmp_path, monkeypatch, UpperTranslator())
    assert client.get(f"/jobs/{job_id}/translation/fr").status_code == 422


def test_translate_failure_is_503(tmp_path, monkeypatch):
    class BrokenTranslator:
        name = "broken"

        def translate(self, texts, source, target):
            raise TranslationError("모델 없음")

    client, job_id = client_with_job(tmp_path, monkeypatch, BrokenTranslator())
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    got = client.post(f"/jobs/{job_id}/translate", json={"target": "en"})
    assert got.status_code == 503
    assert "모델 없음" in got.text


def test_same_language_request_is_422_not_503(tmp_path, monkeypatch):
    """원문 언어와 같은 언어를 요청하면 서버 오류가 아니라 요청 오류다."""
    client, job_id = client_with_job(tmp_path, monkeypatch, UpperTranslator())
    client.app.state.store.update(job_id, segments=[dict(s) for s in SEGMENTS], language="ko")
    got = client.post(f"/jobs/{job_id}/translate", json={"target": "ko"})
    assert got.status_code == 422
    assert "같" in got.text


def test_offline_mode_sets_hub_switches():
    """AC-4: 오프라인이면 transformers의 백그라운드 HF 호출까지 막는다."""
    import os

    from voicetotext.translate import enable_offline_mode

    keys = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "DISABLE_SAFETENSORS_CONVERSION")
    saved = {key: os.environ.pop(key, None) for key in keys}
    try:
        enable_offline_mode()
        assert os.environ["HF_HUB_OFFLINE"] == "1"
        assert os.environ["TRANSFORMERS_OFFLINE"] == "1"
        # safetensors 변환 스레드는 import 시점 상수가 아니라 호출 때 확인된다.
        assert os.environ["DISABLE_SAFETENSORS_CONVERSION"] == "1"
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
