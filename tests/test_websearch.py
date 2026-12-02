"""웹검색(Issue #43) — 판정 규칙과 블록 조립. 네트워크 없이 돈다."""

from __future__ import annotations

import pytest

from voicetotext import websearch
from voicetotext.live import LiveAnswerer, MODE_CHAT


# --------------------------------------------------------------- 질문 판정
def test_weather_questions_are_detected():
    for q in ("오늘 날씨 어때?", "서울 날씨 알려줘", "부산은 지금 비 와?", "내일 비 와요?"):
        assert websearch.is_weather_question(q), q
    for q in ("오늘 기분이 어떠세요?", "점심 뭐 먹을까?", "회의는 몇 시에 시작해요?"):
        assert not websearch.is_weather_question(q), q


def test_place_is_extracted_and_noise_words_are_not():
    assert websearch.extract_place("서울 날씨 알려줘") == "서울"
    # '지금'이 지명으로 잡히면 안 된다 — 부산이 기본값(서울)으로 떨어진다
    assert websearch.extract_place("부산은 지금 비 와?") == "부산"
    assert websearch.extract_place("오늘 날씨 어때?") == ""


def test_fact_questions_only():
    for q in ("세종대왕은 누구야?", "광합성이 뭐야?", "임진왜란에 대해 알려줘"):
        assert websearch.is_fact_question(q), q
    for q in ("오늘 기분이 어떠세요?", "고마워", "배고파"):
        assert not websearch.is_fact_question(q), q


# --------------------------------------------------------------- 블록 조립
def test_lookup_is_offline_when_both_sources_fail(monkeypatch):
    monkeypatch.setattr(websearch, "_get_json", lambda *a, **k: None)
    block, sources = websearch.lookup("서울 날씨 어때?")
    assert block == "" and sources == []


def test_search_failure_is_logged_without_the_query(monkeypatch, caplog):
    """AC-5: 실패는 조용히 넘어가되 로그로 남는다. 검색어·지명은 로그에 남기지 않는다."""
    import logging

    def boom(*a, **k):
        raise TimeoutError("timed out")

    monkeypatch.setattr(websearch.urllib.request, "urlopen", boom)
    with caplog.at_level(logging.INFO, logger="voicetotext.websearch"):
        block, sources = websearch.lookup("제주도 날씨 어때?")
    assert block == "" and sources == []
    logged = caplog.text
    assert "TimeoutError" in logged
    assert "제주" not in logged  # 검색어는 로그에 남기지 않는다


def test_lookup_formats_weather_as_numbers(monkeypatch):
    def fake(url, params, timeout):
        if "geocoding" in url:
            return {"results": [{"latitude": 37.5, "longitude": 127.0, "name": "서울"}]}
        return {
            "current": {
                "temperature_2m": 7.4,
                "relative_humidity_2m": 46,
                "apparent_temperature": 5.1,
                "weather_code": 3,
                "wind_speed_10m": 8.2,
            }
        }

    monkeypatch.setattr(websearch, "_get_json", fake)
    block, sources = websearch.lookup("서울 날씨 어때?")
    assert "Open-Meteo" in sources
    assert "7.4" in block and "46" in block


def test_lookup_uses_wikipedia_for_fact_question(monkeypatch):
    """사실 질문은 위키백과 요약을 근거로 삼는다(AC-4)."""

    def fake(url, params, timeout):
        if "wikipedia" not in url:
            return None
        if "srsearch" in params:
            return {"query": {"search": [{"title": "세종대왕"}]}}
        return {"query": {"pages": {"1": {"extract": "세종대왕은 조선의 제4대 국왕이다."}}}}

    monkeypatch.setattr(websearch, "_get_json", fake)
    block, sources = websearch.lookup("세종대왕은 누구야?")
    assert "세종대왕" in block
    assert any("위키백과" in s for s in sources), sources


def test_lookup_skips_wiki_for_small_talk(monkeypatch):
    called = []

    def fake(url, params, timeout):
        called.append(url)
        return None

    monkeypatch.setattr(websearch, "_get_json", fake)
    block, sources = websearch.lookup("오늘 기분이 어떠세요?")
    assert block == "" and sources == []
    assert called == []  # 바깥으로 나간 요청이 없다


def test_weather_without_place_uses_default(monkeypatch):
    """지명을 말하지 않으면 설정된 기본 위치로 조회한다(AC-3)."""
    asked = []

    def fake(url, params, timeout):
        asked.append(params.get("name") or "")
        if "geocoding" in url:
            return {"results": [{"latitude": 37.5, "longitude": 127.0, "name": "서울"}]}
        return {
            "current": {"temperature_2m": 7.4, "relative_humidity_2m": 46, "weather_code": 3}
        }

    monkeypatch.setattr(websearch, "_get_json", fake)
    block, sources = websearch.lookup("오늘 날씨 어때?", default_place="부산")
    assert "부산" in asked, asked  # 기본 위치로 물었다
    assert "Open-Meteo" in sources


# --------------------------------------------------------------- live 연결
class _Backend:
    name = "fake"
    model = "fake"

    def __init__(self):
        self.system = ""

    def stream_generate(self, system, prompt, *, temperature=0):
        self.system = system
        yield "서울은 7.4도입니다. "


def test_chat_off_sends_no_search_and_no_web_system():
    backend = _Backend()
    answerer = LiveAnswerer(backend, web_search=False)
    final = None
    for kind, payload in answerer.chat("오늘 날씨 어때?"):
        if kind == "done":
            final = payload
    assert final.sources == []
    assert "웹 검색" not in backend.system


def test_chat_on_puts_web_block_in_system_and_reports_sources():
    backend = _Backend()
    answerer = LiveAnswerer(
        backend,
        web_search=True,
        web_lookup=lambda q: ("[웹 검색 결과]\n- 서울 현재 7.4도, 흐림, 습도 46%", ["Open-Meteo"]),
    )
    final = None
    for kind, payload in answerer.chat("오늘 날씨 어때?"):
        if kind == "done":
            final = payload
    assert final.sources == ["Open-Meteo"]
    assert "7.4" in backend.system  # 숫자는 프롬프트에 실재로 들어간다
    assert "7.4" in final.answer


def test_search_failure_does_not_break_the_answer():
    backend = _Backend()

    def boom(question):
        raise RuntimeError("네트워크 없음")

    answerer = LiveAnswerer(backend, web_search=True, web_lookup=boom)
    final = None
    for kind, payload in answerer.chat("오늘 날씨 어때?"):
        if kind == "done":
            final = payload
    assert final.answer.strip()  # 검색이 깨져도 답은 나온다
    assert final.sources == []


def test_evidence_mode_never_searches():
    """회의 근거 모드는 검색하지 않는다 — 근거는 회의 전사뿐이다(AC-7)."""
    from voicetotext.live import MODE_EVIDENCE

    backend = _Backend()
    answerer = LiveAnswerer(
        backend,
        web_search=True,
        web_lookup=lambda q: ("[웹 검색 결과]\n- 서울 7.4도", ["Open-Meteo"]),
    )
    segments = [{"start": 0, "end": 1, "text": "회의는 다음 주 월요일 오전 열 시에 시작합니다."}]
    final = None
    for kind, payload in answerer.answer("회의는 몇 시에 시작해요?", segments, mode=MODE_EVIDENCE):
        if kind == "done":
            final = payload
    assert final.sources == []
    assert "Open-Meteo" not in backend.system
