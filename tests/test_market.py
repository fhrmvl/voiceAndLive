"""시세(Issue #44) — 환율·주가 판정과 문장 만들기. 네트워크 없이 돈다."""

from __future__ import annotations

import pytest

from voicetotext import market


def _rates(url, params, timeout):  # 환율 응답 흉내
    return {
        "result": "success",
        "time_last_update_utc": "Wed, 02 Dec 2026 00:02:32 +0000",
        "rates": {"KRW": 1327.176888, "JPY": 160.36042, "EUR": 0.92015},
    }


def test_fx_questions_are_detected():
    for q in (
        "달러 환율 얼마야?",
        "엔화 환율 알려줘",
        "지금 유로 얼마야",
        "원달러 환율 어떻게 돼",
    ):
        assert market.is_fx_question(q), q
    # 통화 이름만으로는 환율 질문이 아니다 — "달러 노래 틀어줘"에 환율을 답하면 안 된다.
    for q in ("오늘 기분이 어때?", "삼성전자 주가 얼마야?", "유로픽 영화 봤어?"):
        assert not market.is_fx_question(q), q


def test_currency_is_picked_from_the_question():
    assert market.fx_currency("달러 환율") == "USD"
    assert market.fx_currency("엔화 환율 알려줘") == "JPY"
    assert market.fx_currency("유로 얼마야") == "EUR"
    assert market.fx_currency("환율 알려줘") == "USD"  # 못 찾으면 가장 흔한 것


def test_fx_sentence_keeps_the_api_number(monkeypatch):
    """숫자는 응답 그대로 — 모델이 옮겨 적지 않는다(AC-1)."""
    monkeypatch.setattr(market, "get_json", _rates)
    text, source = market.fx_sentence("달러 환율 얼마야?")
    assert "1,327.18" in text
    assert "12월 2일 00:02 UTC" in text
    assert source == "ExchangeRate-API"


def test_fx_line_prints_numbers_from_the_response(monkeypatch):
    """숫자는 응답 그대로 — 모델이 옮겨 적지 않는다(AC-2)."""
    monkeypatch.setattr(market, "get_json", _rates)
    line, source = market.fx_line("달러 환율 얼마야?")
    assert "1달러 = 1,327.18원" in line
    assert "12월 2일 00:02 UTC" in line
    assert source == "ExchangeRate-API"


def test_fx_line_shows_hundred_for_yen(monkeypatch):
    """엔화는 100엔으로 보여 준다 — 1엔은 너무 작아 의미가 없다."""
    monkeypatch.setattr(market, "get_json", _rates)
    line, _ = market.fx_line("엔화 환율 알려줘")
    assert "100엔" in line
    assert "827.62원" in line


def test_fx_sentence_reads_like_an_answer(monkeypatch):
    monkeypatch.setattr(market, "get_json", _rates)
    text, source = market.fx_sentence("달러 환율 얼마야?")
    assert text.startswith("지금 1달러는 1,327.18원입니다.")
    assert "기준입니다" in text
    assert source == "ExchangeRate-API"


def test_fx_falls_back_to_ecb(monkeypatch):
    """ExchangeRate-API가 죽으면 ECB로 한 번 더."""

    def fake(url, params, timeout):
        if "er-api" in url:
            return None
        return {"date": "2026-12-01", "rates": {"KRW": 1327.45}}

    monkeypatch.setattr(market, "get_json", fake)
    got = market.fx_fact("달러 환율 얼마야?")
    assert got is not None
    assert got["source"] == "Frankfurter (ECB)"
    assert round(got["per_won"], 2) == 1327.45
    assert got["stamp"] == "2026-12-01 기준"


def test_fx_returns_none_when_both_sources_fail(monkeypatch):
    monkeypatch.setattr(market, "get_json", lambda *a, **k: None)
    assert market.fx_sentence("달러 환율 얼마야?") is None


def test_stock_names_are_found_only_with_a_price_word():
    assert market.find_stock("삼성전자 주가 얼마야?") == ("삼성전자", "005930")
    assert market.find_stock("코스피 지수 어때?") == ("코스피", "KOSPI")
    # 이름만 있는 말은 시세 질문이 아니다.
    assert market.find_stock("삼성전자 회의 자료 정리해줘") is None
    assert market.find_stock("오늘 뉴스 알려줘") is None


def test_unknown_stock_is_not_guessed():
    """목록에 없는 종목은 지어내지 않는다 — 모른다고 답하는 편이 낫다."""
    assert not market.is_stock_question("동국제강 주가 얼마야?")


def test_domestic_stock_sentence_uses_the_response(monkeypatch):
    def fake(url, params, timeout):
        assert "005930" in url  # 종목 코드만 나간다
        return {
            "datas": [
                {
                    "closePrice": "194,700",
                    "fluctuationsRatio": "-0.78",
                    "marketStatus": "CLOSE",
                }
            ]
        }

    monkeypatch.setattr(market, "get_json", fake)
    text, source = market.stock_sentence("삼성전자 주가 얼마야?")
    assert text == "삼성전자는 지금 194,700원이고, 전날보다 0.78% 내렸습니다. 장이 마감된 값입니다."
    assert source == "네이버 금융"


def test_world_stock_uses_dollars(monkeypatch):
    def fake(url, params, timeout):
        return {
            "datas": [
                {
                    "closePrice": "241.10",
                    "fluctuationsRatio": "1.20",
                    "marketStatus": "OPEN",
                    "currencyType": {"code": "USD"},
                }
            ]
        }

    monkeypatch.setattr(market, "get_json", fake)
    text, _ = market.stock_sentence("애플 주가 어때?")
    assert "241.10달러" in text
    assert "1.20% 올랐습니다" in text
    assert "장중" in text


def test_world_index_uses_its_own_endpoint(monkeypatch):
    """나스닥·다우는 국내 지수 주소가 아니라 worldstock/index를 본다(실측으로 확인)."""
    seen: list[str] = []

    def fake(url, params, timeout):
        seen.append(url)
        return {"datas": [{"closePrice": "24,800.05", "fluctuationsRatio": "1.31", "marketStatus": "CLOSE"}]}

    monkeypatch.setattr(market, "get_json", fake)
    text, _ = market.stock_sentence("나스닥 어때?", timeout=1)
    assert "worldstock/index/.IXIC" in seen[0]
    assert "나스닥은 지금 24,800.05" in text
    assert "1.31% 올랐습니다" in text


def test_stock_sentence_marks_closed_market(monkeypatch):
    """장이 끝난 값을 '지금 거래 중'처럼 말하면 안 된다(AC-2)."""

    def fake(url, params, timeout):
        return {
            "datas": [
                {"closePrice": "10,000", "fluctuationsRatio": "0", "marketStatus": "CLOSE"}
            ]
        }

    monkeypatch.setattr(market, "get_json", fake)
    text, _ = market.stock_sentence("삼성전자 주가")
    assert "장이 마감된 값" in text
    assert "장중" not in text


def test_unknown_symbol_is_not_guessed_in_a_sentence():
    """목록에 없는 종목엔 답 자체를 만들지 않는다(AC-3)."""
    assert market.stock_sentence("동국제강 주가") is None


def test_stock_returns_none_when_price_is_missing(monkeypatch):
    monkeypatch.setattr(market, "get_json", lambda *a, **k: {"datas": [{}]})
    assert market.stock_sentence("삼성전자 주가 얼마야?") is None


@pytest.mark.parametrize("raw", ["", "x", "Wed, 02 Dec 2026 00:02:32 +0000"])
def test_korean_stamp_never_raises(raw):
    assert isinstance(market._korean_stamp(raw), str)
