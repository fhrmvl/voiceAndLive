"""발화 약한 고유명사 구제(Issue #26).

AC-1: 오인식 표기에서 짧은 창 재전사가 원 표기를 찾아 붙인다.
AC-2: 구제 실패·후보 없으면 기존 전사가 그대로(변형 없음, 엔진 호출 최소화).
"""

from __future__ import annotations

from pathlib import Path

from voicetotext.config import Settings
from voicetotext.hotwords import set_hotwords
from voicetotext.jobs import rescue_hotwords
from voicetotext.rescue import _edit_distance, find_rescue_windows, is_candidate

WORDS = [
    {"word": "점심", "start": 10.0, "end": 10.3},
    {"word": "에", "start": 10.3, "end": 10.4},
    {"word": "경민터트", "start": 10.4, "end": 10.8},
    {"word": "이", "start": 10.8, "end": 10.9},
    {"word": "갔습니다", "start": 10.9, "end": 11.3},
]


def _words():
    return [dict(w) for w in WORDS]


def _settings(tmp_path, on=True):
    return Settings(data_dir=str(tmp_path), work_dir=str(tmp_path), name_rescue=on)


def test_is_candidate_close_misrecognition():
    assert is_candidate("경민터트", "김경민") is True
    assert is_candidate("수윤의", "김수윤") is True
    assert is_candidate("김경민", "김경민") is False
    # 무관한 단어는 후보가 안 된다.
    assert is_candidate("점심", "김경민") is False
    # 수위에서는 같은 길이의 다른 이름도 후보 — 등록 여부를 보는 건
    # find_rescue_windows(정답 표기가 있으면 창을 만들지 않는다).
    assert is_candidate("김경민", "김수윤") is True


def test_find_windows_only_around_candidate():
    windows = find_rescue_windows(_words(), ["김경민"])
    assert len(windows) == 1
    w = windows[0]
    assert w["hotword"] == "김경민"
    assert 0 <= w["start"] <= 2 <= w["end"] <= 4
    assert w["start_time"] <= 10.4 and w["end_time"] >= 10.8


def test_find_windows_skips_when_correct_form_present():
    words = _words()
    words[2] = {"word": "김경민", "start": 10.4, "end": 10.8}
    assert find_rescue_windows(words, ["김경민"]) == []


def test_rescue_replaces_window_with_correct_form(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    set_hotwords(Path(settings.data_dir) / "hotwords.json", ["김경민"])
    engine = _FakeRescueEngine()
    monkeypatch.setattr("voicetotext.media.cut_chunk", lambda *a, **k: None)
    monkeypatch.setattr("voicetotext.words.transcribe_words", _fake_transcribe)
    out = rescue_hotwords(engine, Path("a.wav"), tmp_path, _words(), settings)
    assert "김경민" in " ".join(w["word"] for w in out)
    # 창 밖 단어는 그대로.
    assert out[0]["word"] == "점심"


def test_rescue_keeps_original_when_hint_gives_nothing(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    set_hotwords(Path(settings.data_dir) / "hotwords.json", ["김경민"])
    engine = _FakeRescueEngine()

    def no_name(*a, **k):
        return [{"word": "점심", "start": 0.0, "end": 0.3}], None

    monkeypatch.setattr("voicetotext.media.cut_chunk", lambda *a, **k: None)
    monkeypatch.setattr("voicetotext.words.transcribe_words", no_name)
    out = rescue_hotwords(engine, Path("a.wav"), tmp_path, _words(), settings)
    assert out == _words()


def test_rescue_off_does_nothing(tmp_path, monkeypatch):
    settings = _settings(tmp_path, on=False)
    set_hotwords(Path(settings.data_dir) / "hotwords.json", ["김경민"])
    calls = []

    def spy(*a, **k):
        calls.append(1)

    monkeypatch.setattr("voicetotext.words.transcribe_words", spy)
    out = rescue_hotwords(_FakeRescueEngine(), Path("a.wav"), tmp_path, _words(), settings)
    assert out == _words()
    assert calls == []


def test_rescue_without_dictionary_does_nothing(tmp_path):
    settings = _settings(tmp_path)
    out = rescue_hotwords(_FakeRescueEngine(), Path("a.wav"), tmp_path, _words(), settings)
    assert out == _words()


def _fake_transcribe(engine, chunk_path, language, hint):
    from voicetotext.language import ChunkResult

    words = [
        {"word": "점심", "start": 0.0, "end": 0.3},
        {"word": "에", "start": 0.3, "end": 0.4},
        {"word": "김경민", "start": 0.4, "end": 0.8},
    ]
    result = ChunkResult(text="점심에 김경민", language="ko", detected=True, language_probability=0.9)
    return words, result


class _FakeRescueEngine:
    def transcribe_chunk(self, path, **kwargs):
        return []
