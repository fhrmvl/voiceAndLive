"""다국어·언어 자동 검출 (Issue #8).

AC-1 검출값, AC-2 지정 시 검출 생략, AC-3 코드 스위칭 표기 유지, AC-4 로컬 전용을
회귀 검사한다. 실제 3개 언어 검출 정확도는 docs/verification-issue-8.md 실측으로 확인한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext.language import (
    ChunkResult,
    UnsupportedLanguage,
    language_info,
    language_name,
    normalize_language,
    supported_languages,
)
from voicetotext.stream import Segment, StreamSession, StreamTranscriber

from conftest import make_tone


def make_client(engine):
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    return TestClient(create_app(settings=settings, engine=engine))


class LangEngine:
    """언어를 검출하는 가짜 엔진 — 지정하면 검출을 건너뛴다(AC-1·AC-2)."""

    name = "fake"
    device = "cpu"

    def __init__(self, detected: str = "ko", probability: float = 0.97, text: str = "안녕하세요"):
        self.detected = detected
        self.probability = probability
        self.text = text
        self.calls: list[str | None] = []

    def available(self) -> bool:
        return True

    def transcribe(self, wav_path):
        return self.text

    def transcribe_chunk(self, wav_path, language=None):
        self.calls.append(language)
        # 단어 시각을 주지 않는 엔진(텍스트만) — 텍스트 경로가 쓰인다.
        if language:
            return ChunkResult(text=self.text, words=[], language=language,
                               language_probability=None, detected=False,
                               words_supported=False)
        return ChunkResult(text=self.text, words=[], language=self.detected,
                           language_probability=self.probability, detected=True,
                           words_supported=False)


def upload(client, wav, language=None):
    data = {"language": language} if language else {}
    return client.post(
        "/jobs",
        files={"file": (wav.name, wav.read_bytes(), "audio/wav")},
        data=data,
    )


def wait_done(client, job_id):
    for _ in range(200):
        body = client.get(f"/jobs/{job_id}").json()
        if body["state"] in {"done", "failed"}:
            return body
        import time

        time.sleep(0.02)
    raise AssertionError("작업이 끝나지 않았다")


# ------------------------------------------------------------ 언어 코드 (AC-2)


def test_normalize_accepts_aliases_and_regions():
    assert normalize_language("ko-KR") == "ko"
    assert normalize_language(" Korean ") == "ko"
    assert normalize_language("JA") == "ja"
    assert normalize_language("zh-TW") == "zh"


def test_empty_or_auto_means_detect():
    for value in (None, "", "  ", "auto", "자동"):
        assert normalize_language(value) is None


def test_unsupported_language_is_refused_not_silently_changed():
    """지원 밖 언어를 조용히 한국어로 바꾸면 결과가 조용히 망가진다."""
    with pytest.raises(UnsupportedLanguage, match="지원하지 않는 언어"):
        normalize_language("fr")


def test_four_languages_with_names():
    codes = [item["code"] for item in supported_languages()]
    assert codes == ["ko", "en", "ja", "zh"]
    assert language_name("ja") == "일본어"
    assert language_name(None) is None


def test_language_info_records_skip_and_confidence():
    skipped = language_info("ko", None, None)
    assert skipped.skipped_detection and skipped.confident and skipped.code == "ko"

    detected = language_info(None, "en", 0.92, threshold=0.5)
    assert not detected.skipped_detection and detected.confident
    assert detected.as_dict()["detected_language"] == "en"

    unsure = language_info(None, "ja", 0.2, threshold=0.5)
    assert not unsure.confident


# --------------------------------------------------- 업로드 API (AC-1·AC-2)


def test_detected_language_is_reported(tmp_path):
    engine = LangEngine(detected="en", probability=0.93)
    client = make_client(engine)
    job_id = upload(client, make_tone(tmp_path / "a.wav", seconds=1.0)).json()["id"]
    assert wait_done(client, job_id)["state"] == "done"

    body = client.get(f"/jobs/{job_id}/transcript").json()
    assert body["language"] == "en"
    assert body["detected_language"] == "en"
    assert body["detection_skipped"] is False
    assert body["language_probability"] == pytest.approx(0.93)
    assert body["language_name"] == "영어"


def test_specified_language_skips_detection(tmp_path):
    """AC-2: language=ko면 엔진에 검출을 시키지 않는다."""
    engine = LangEngine()
    client = make_client(engine)
    job_id = upload(client, make_tone(tmp_path / "b.wav", seconds=1.0), language="ko").json()["id"]
    assert wait_done(client, job_id)["state"] == "done"

    body = client.get(f"/jobs/{job_id}/language").json()
    assert body["language"] == "ko"
    assert body["detection_skipped"] is True
    assert body["detected_language"] is None
    assert engine.calls == ["ko"]  # 검출 호출 없이 지정 언어로 바로 전사


def test_unsupported_language_on_upload_is_422(tmp_path):
    client = make_client(LangEngine())
    response = upload(client, make_tone(tmp_path / "c.wav", seconds=0.5), language="fr")
    assert response.status_code == 422
    assert "지원하지 않는 언어" in response.json()["detail"]


def test_capabilities_lists_languages():
    client = make_client(LangEngine())
    body = client.get("/capabilities").json()
    assert [item["code"] for item in body["languages"]] == ["ko", "en", "ja", "zh"]


def test_code_switching_keeps_original_spelling(tmp_path):
    """AC-3: 한국어 문장 속 영어 단어가 원 표기로 남는다."""
    engine = LangEngine(detected="ko", text="회의는 zoom으로 합니다")
    client = make_client(engine)
    job_id = upload(client, make_tone(tmp_path / "d.wav", seconds=1.0)).json()["id"]
    wait_done(client, job_id)
    text = client.get(f"/jobs/{job_id}/transcript").json()["text"]
    assert "zoom" in text


# ------------------------------------------------------------- 스트리밍 (AC-1)


def test_stream_pins_first_detected_language():
    engine = LangEngine(detected="ja")
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    session = StreamSession(session_id="s8")
    transcriber = StreamTranscriber(session, engine, settings)
    transcriber._commit(type("U", (), {"pcm": b"\x00\x00" * 1600, "start": 0.0, "end": 0.1})())
    assert session.language == "ja"
    assert session.as_dict()["language"] == "ja"
    assert engine.calls[0] is None        # 첫 발화는 검출
    transcriber._commit(type("U", (), {"pcm": b"\x00\x00" * 1600, "start": 0.1, "end": 0.2})())
    assert engine.calls[1] == "ja"        # 두 번째부터는 고정된 언어


def test_stream_language_can_be_specified():
    engine = LangEngine()
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    session = StreamSession(session_id="s9", requested_language="en", detection_skipped=True,
                            language="en")
    transcriber = StreamTranscriber(session, engine, settings)
    transcriber._commit(type("U", (), {"pcm": b"\x00\x00" * 1600, "start": 0.0, "end": 0.1})())
    assert engine.calls == ["en"]
    assert session.as_dict()["detection_skipped"] is True


def test_segment_carries_language():
    assert Segment("x", 0.0, 1.0, "hi", "en").as_dict()["language"] == "en"
    assert "language" not in Segment("x", 0.0, 1.0, "hi").as_dict()


# --------------------------------------------------------------- 로컬 전용 (AC-4)


def test_language_support_is_offline_only():
    """AC-4: 언어 처리에 유료 API·외부 호출이 없다."""
    import voicetotext.language as language_module

    source = open(language_module.__file__, encoding="utf-8").read().lower()
    for forbidden in ("api_key", "requests.", "httpx", "urllib", "deepgram", "soniox", "google"):
        assert forbidden not in source


# ---------------------------------------------------------------------------
# 어휘 힌트 정책(AC-3)
# ---------------------------------------------------------------------------


def test_hint_dominated_detects_vocabulary_collapse():
    from voicetotext.hintpolicy import hint_dominated

    hints = ["Zoom", "Slack", "GitHub"]
    # 힌트 단어가 결과 대부분을 차지하면 잠식으로 본다(힌트가 해를 끼친 경우).
    assert hint_dominated("Next, Slack, GitHub, Zoom", hints) is True
    # 정상 문장은 잠식이 아니다.
    assert hint_dominated("회의는 Zoom으로 하고 자료는 GitHub에 올립니다", hints) is False
    # 너무 짧은 결과는 판단하지 않는다.
    assert hint_dominated("Slack", hints) is False


def test_policy_off_does_not_use_hints():
    from voicetotext.hintpolicy import normalize_policy

    assert normalize_policy("off") == "off"
    assert normalize_policy("이상한값") == "auto"
    assert normalize_policy(None) == "auto"


def test_strip_leaked_hint_removes_dangling_tokens():
    from voicetotext.hints import strip_leaked_hint

    hints = ["Zoom", "Google Meet"]
    # 문장 흐름을 끊은 문장부호를 지운다.
    assert strip_leaked_hint("회의는 Zoom.으로 합니다", hints) == "회의는 Zoom으로 합니다"
    # 발화에 없던 힌트 단어가 문장 끝에 홀로 남은 경우 지운다.
    assert strip_leaked_hint("자료를 공유합니다. Google Meet.", hints) == "자료를 공유합니다."


def test_hint_retry_when_result_is_dominated(monkeypatch):
    """힌트가 문장을 어휘 목록으로 바꾸면 힌트 없이 다시 전사해 나은 쪽을 쓴다."""

    class TwoFaceEngine:
        name = "fake"
        device = "cpu"

        def __init__(self):
            self.calls = []

        def available(self):
            return True

        def transcribe(self, wav_path):
            return "다음 주에 자료 공유합니다"

        def transcribe_chunk(self, wav_path, language=None, hint=None):
            self.calls.append(hint)
            if hint:
                # 힌트에 끌려 문장이 어휘 목록으로 변질된 결과
                text = "Next, Slack, GitHub, Zoom"
            else:
                text = "다음 주에 자료 공유합니다"
            return ChunkResult(text=text, words=[], language="ko",
                               language_probability=0.9, detected=True,
                               words_supported=False)

    engine = TwoFaceEngine()
    settings = Settings(
        work_dir="/tmp/voicetotext-hint",
        vad="energy",
        chunk_seconds=30,
        hint_policy="auto",
        language_hints="Zoom,Slack,GitHub",
    )
    client = TestClient(create_app(settings=settings, engine=engine))

    wav = make_tone(Path("/tmp/voicetotext-hint/tone.wav"), seconds=1.0)
    response = client.post("/jobs", files={"file": ("a.wav", wav.read_bytes(), "audio/wav")})
    job_id = response.json()["id"]
    body = wait_done(client, job_id)

    assert body["state"] == "done"
    # 힌트를 붙여 한 번, 잠식이 확인되어 힌트 없이 한 번 — 두 번 불렀다.
    assert len(engine.calls) == 2
    assert engine.calls[0]  # 첫 호출은 힌트와 함께
    assert engine.calls[1] == ""  # 재전사는 힌트 없이
    # 채택된 것은 힌트에 끌리지 않은 쪽이다(전사문은 전용 엔드포인트로 확인).
    assert client.get(f"/jobs/{job_id}/transcript").json()["text"] == "다음 주에 자료 공유합니다"
