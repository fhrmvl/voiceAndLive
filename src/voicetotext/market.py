"""시세 — 환율과 주가를 '지금 값'으로 붙인다(Issue #44).

원칙은 #43과 같다. 키·가입·유료 API 없이, **숫자는 응답에서 직접** 문장으로
만든다(모델에게 옮겨 적게 하면 지어낸다 — #37).

* **환율** : ``open.er-api.com``(ExchangeRate-API 무료 판, 출처 표기 조건).
  실패하면 ECB 기반 ``api.frankfurter.app``로 한 번 더 시도한다.
* **주가** : 네이버 금융 폴링 JSON(키 없음). **공식 API가 아니다** — 예고 없이
  바뀔 수 있으므로 실패는 조용히 넘긴다. 종목은 아래 고정 목록만 알아본다:
  이름으로 종목 코드를 찾는 공개 API가 없어, 모르는 종목을 지어내는 것보다
  "모른다"고 답하는 편이 낫다.

밖으로 나가는 것은 **종목 코드·통화 코드**뿐이다. 질문 문장은 보내지 않는다.
"""

from __future__ import annotations

import email.utils
import re
from datetime import timezone

from .fetch import get_json

SOURCE_FX = "ExchangeRate-API"
SOURCE_FX_FALLBACK = "Frankfurter (ECB)"
SOURCE_STOCK = "네이버 금융"

FX_URL = "https://open.er-api.com/v6/latest/USD"
FX_FALLBACK_URL = "https://api.frankfurter.app/latest"
STOCK_URL = "https://polling.finance.naver.com/api/realtime/domestic/stock/{}"
INDEX_URL = "https://polling.finance.naver.com/api/realtime/domestic/index/{}"
WORLD_STOCK_URL = "https://polling.finance.naver.com/api/realtime/worldstock/stock/{}"

# 통화 — (한국어 이름, 100단위로 보여 줄지)
_CURRENCIES = {
    "USD": ("달러", False, "달러"),
    "JPY": ("엔", True, "엔"),
    "EUR": ("유로", False, "유로"),
    "CNY": ("위안", False, "위안"),
    "GBP": ("파운드", False, "파운드"),
}

_CURRENCY_WORDS = {
    "USD": ("달러", "미국 돈", "usd"),
    "JPY": ("엔화", "엔", "일본 돈", "jpy"),
    "EUR": ("유로", "유럽 돈", "eur"),
    "CNY": ("위안", "중국 돈", "cny", "rmb"),
    "GBP": ("파운드", "영국 돈", "gbp"),
}

# 환율을 묻는 말 — 이것 없이 통화 이름만 나오면 환율 질문으로 보지 않는다.
_FX_MARKERS = ("환율", "환전", "시세", "얼마", "몇 ", "가격", "지금", "오늘")

# 종목 — 이름 → 코드. 국내는 6자리, 미국은 ``심볼.O``(나스닥)·``.N``(뉴욕).
DOMESTIC_STOCKS: dict[str, str] = {
    "삼성전자": "005930",
    "SK하이닉스": "000660",
    "LG에너지솔루션": "373220",
    "삼성바이오로직스": "207940",
    "현대차": "005380",
    "기아": "000270",
    "NAVER": "035420",
    "카카오": "035720",
    "셀트리온": "068270",
    "POSCO홀딩스": "005490",
    "삼성SDI": "006400",
    "LG화학": "051910",
    "KB금융": "105560",
    "신한지주": "055550",
    "삼성물산": "028260",
    "현대모비스": "012330",
    "삼성생명": "032830",
    "하나금융지주": "086790",
    "SK이노베이션": "096770",
    "LG전자": "066570",
    "삼성전기": "009150",
    "한화에어로스페이스": "012450",
    "두산에너빌리티": "034020",
    "크래프톤": "259960",
    "엔씨소프트": "036570",
    "넷마블": "251270",
    "HD현대중공업": "329180",
    "한국전력": "015760",
    "KT": "030200",
}

# 미국 주식 — 한국어 이름으로 묻는다.
WORLD_STOCKS: dict[str, str] = {
    "애플": "AAPL.O",
    "테슬라": "TSLA.O",
    "엔비디아": "NVDA.O",
    "마이크로소프트": "MSFT.O",
    "알파벳": "GOOGL.O",
    "구글": "GOOGL.O",
    "아마존": "AMZN.O",
    "메타": "META.O",
    "페이스북": "META.O",
}

INDEXES: dict[str, str] = {"코스피": "KOSPI", "코스닥": "KOSDAQ"}
# 미국 지수는 국내와 주소가 다르다(``worldstock/index``). 코드는 야후식(.IXIC 等).
WORLD_INDEXES: dict[str, str] = {
    "나스닥": ".IXIC",
    "다우존스": ".DJI",
    "다우": ".DJI",
    "S&P500": ".INX",
    "에스앤피": ".INX",
}
WORLD_INDEX_URL = "https://polling.finance.naver.com/api/realtime/worldstock/index/{}"

# 종목을 묻는 말 — 종목 이름만으로는 부족하다("삼성전자 회의" 같은 말과 구분).
_STOCK_MARKERS = ("주가", "주식", "시세", "종가", "얼마", "어때", "시장", "지수", "오늘")


def is_fx_question(question: str) -> bool:
    """환율을 묻는가 — 통화 이름 + '얼마·환율' 같은 말이 함께 있을 때."""
    text = (question or "").lower()
    if not text:
        return False
    has_currency = any(
        word in text for words in _CURRENCY_WORDS.values() for word in words
    )
    return has_currency and any(marker in text for marker in _FX_MARKERS)


def fx_currency(question: str) -> str:
    """질문에 나온 통화. 못 찾으면 ``USD``(가장 흔한 질문)."""
    text = (question or "").lower()
    best = ""
    best_pos = len(text) + 1
    for code, words in _CURRENCY_WORDS.items():
        for word in words:
            pos = text.find(word)
            if pos >= 0 and pos < best_pos:
                best, best_pos = code, pos
    return best or "USD"


def _kx_rate(rates: dict, code: str) -> float | None:
    """미국 달러 기준 표 → 1단위당 원화."""
    usd_krw = rates.get("KRW")
    if not isinstance(usd_krw, (int, float)):
        return None
    if code == "USD":
        return float(usd_krw)
    per_usd = rates.get(code)
    if not isinstance(per_usd, (int, float)) or not per_usd:
        return None
    return float(usd_krw) / float(per_usd)


def _korean_stamp(text: str) -> str:
    """'Wed, 02 Dec 2026 00:02:32 +0000' → '12월 2일 00:02 UTC'. 못 읽으면 그대로."""
    raw = str(text or "").replace(" +0000", " UTC").strip()
    try:
        stamp = email.utils.parsedate_to_datetime(str(text or "").strip())
    except (TypeError, ValueError):
        return raw
    if stamp is None:
        return raw
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc)
    return f"{stamp.month}월 {stamp.day}일 {stamp:%H:%M} UTC"


def fx_fact(question: str, timeout: float = 3.0) -> dict | None:
    """환율 값 — ``{code, name, per_won, hundred, stamp, source}``. 실패하면 ``None``.

    숫자는 응답 그대로 담는다. 문장 만들기는 ``fx_line``·``fx_sentence``가 한다.
    """
    code = fx_currency(question)
    name, hundred, _ = _CURRENCIES.get(code, ("달러", False, "달러"))
    data = get_json(FX_URL, {}, timeout)
    source = SOURCE_FX
    rates = (data or {}).get("rates") or {}
    stamp = _korean_stamp(str((data or {}).get("time_last_update_utc") or ""))
    if not rates:
        # 한 곳이 죽으면 ECB 기준으로 한 번 더.
        data = get_json(FX_FALLBACK_URL, {"from": "USD", "to": "KRW," + code}, timeout)
        rates = (data or {}).get("rates") or {}
        source = SOURCE_FX_FALLBACK
        date = str((data or {}).get("date") or "")
        stamp = f"{date} 기준" if date else ""
    per_won = _kx_rate(rates, code) if rates else None
    if per_won is None:
        return None
    return {
        "code": code,
        "name": name,
        "per_won": per_won,
        "hundred": hundred,
        "stamp": stamp,
        "source": source,
    }


def fx_line(question: str, timeout: float = 3.0) -> tuple[str, str] | None:
    """환율 한 줄과 출처(모델 프롬프트용). 실패하면 ``None``."""
    fact = fx_fact(question, timeout)
    if not fact:
        return None
    amount = 100 if fact["hundred"] else 1
    value = f"{amount}{fact['name']} = {fact['per_won'] * amount:,.2f}원"
    when = f" ({fact['stamp']})" if fact["stamp"] else ""
    return f"{value}{when}", fact["source"]


def _topic(word: str) -> str:
    """'은/는'을 받침에 맞춰 고른다 — '100엔는'·'애플는' 같은 말이 나오지 않게."""
    text = str(word or "").strip()
    if not text:
        return "은"
    last = text[-1]
    if "가" <= last <= "힣":
        has_batchim = (ord(last) - ord("가")) % 28 != 0
        return "은" if has_batchim else "는"
    # 숫자로 끝나면 읽는 소리로 본다: 1(일)→은, 2(이)→는, 3(삼)→은, 5(오)→는…
    if last.isdigit():
        return "은" if last in "013678" else "는"
    return "은"


def fx_sentence(question: str, timeout: float = 3.0) -> tuple[str, str] | None:
    """환율을 **답 문장으로** 만든다(모델을 부르지 않는다)."""
    fact = fx_fact(question, timeout)
    if not fact:
        return None
    amount = 100 if fact["hundred"] else 1
    unit = f"{amount}{fact['name']}"
    text = f"지금 {unit}{_topic(unit)} {fact['per_won'] * amount:,.2f}원입니다."
    if fact["stamp"]:
        text += f" {fact['stamp']} 기준입니다."
    return text, fact["source"]


def _market_word(status: str) -> str:
    text = str(status or "").upper()
    if text in ("OPEN", "TRADING"):
        return "장중"
    if text == "CLOSE":
        return "장 마감"
    return ""


def _ratio(entry: dict) -> float | None:
    try:
        return float(str(entry.get("fluctuationsRatio")).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _signed(entry: dict) -> str:
    value = _ratio(entry)
    return "" if value is None else f"{value:+.2f}%"


def find_stock(question: str) -> tuple[str, str] | None:
    """질문에 나온 종목 ``(이름, 코드)``. 목록에 없으면 ``None``."""
    text = (question or "").strip()
    if not text or not any(marker in text for marker in _STOCK_MARKERS):
        return None
    found: list[tuple[int, str, str]] = []
    for table in (DOMESTIC_STOCKS, WORLD_STOCKS, INDEXES, WORLD_INDEXES):
        for name, code in table.items():
            pos = text.lower().find(name.lower())
            if pos >= 0:
                found.append((pos, name, code))
    if not found:
        return None
    found.sort(key=lambda item: (item[0], -len(item[1])))
    _, name, code = found[0]
    return name, code


def is_stock_question(question: str) -> bool:
    """주가·지수를 묻는가 — 목록에 있는 종목 이름 + 시세를 묻는 말."""
    return find_stock(question) is not None


def stock_fact(question: str, timeout: float = 3.0) -> dict | None:
    """시세 값 — ``{name, price, ratio, market, unit, source}``. 실패하면 ``None``.

    ``unit``은 화폐 단위: 국내는 ``원``, 미국은 ``달러``, 지수는 빈 문자열.
    """
    found = find_stock(question)
    if not found:
        return None
    name, code = found
    if name in INDEXES:
        data = get_json(INDEX_URL.format(code), {}, timeout)
        entry = ((data or {}).get("datas") or [{}])[0]
        unit = ""
    elif name in WORLD_INDEXES:
        data = get_json(WORLD_INDEX_URL.format(code), {}, timeout)
        entry = ((data or {}).get("datas") or [{}])[0]
        unit = ""
    elif code in DOMESTIC_STOCKS.values():
        data = get_json(STOCK_URL.format(code), {}, timeout)
        entry = ((data or {}).get("datas") or [{}])[0]
        unit = "원"
    else:
        data = get_json(WORLD_STOCK_URL.format(code), {}, timeout)
        entry = ((data or {}).get("datas") or [{}])[0]
        currency = str((entry.get("currencyType") or {}).get("code", "")).upper()
        unit = "달러" if currency == "USD" else ""
    price = str(entry.get("closePrice") or "").strip()
    if not price:
        return None
    return {
        "name": name,
        "price": price,
        "ratio": _ratio(entry),
        "market": _market_word(entry.get("marketStatus")),
        "unit": unit,
        "source": SOURCE_STOCK,
    }


def stock_line(question: str, timeout: float = 3.0) -> tuple[str, str] | None:
    """시세 한 줄과 출처(모델 프롬프트용). 실패하면 ``None``."""
    fact = stock_fact(question, timeout)
    if not fact:
        return None
    unit = fact["unit"]
    shown = f"${fact['price']}" if unit == "달러" else f"{fact['price']}{unit}"
    parts = [f"{fact['name']} {shown}"]
    if fact["ratio"] is not None:
        parts.append(f"{fact['ratio']:+.2f}%")
    if fact["market"]:
        parts.append(fact["market"])
    return ", ".join(parts), fact["source"]


def stock_sentence(question: str, timeout: float = 3.0) -> tuple[str, str] | None:
    """시세를 **답 문장으로** 만든다(모델을 부르지 않는다)."""
    fact = stock_fact(question, timeout)
    if not fact:
        return None
    if fact["unit"] == "달러":
        price = f"{fact['price']}달러"
    else:
        price = f"{fact['price']}{fact['unit']}"
    name = fact["name"]
    # 애플·코스피 같은 이름 뒤에 '는/은'을 붙이려고 받침을 본다.
    if fact["ratio"] is None:
        text = f"{name}{_topic(name)} 지금 {price}입니다."
    else:
        moved = "올랐습니다" if fact["ratio"] > 0 else "내렸습니다"
        if fact["ratio"] == 0:
            text = f"{name}{_topic(name)} 지금 {price}로 전날과 같습니다."
        else:
            text = (
                f"{name}{_topic(name)} 지금 {price}이고, "
                f"전날보다 {abs(fact['ratio']):.2f}% {moved}."
            )
    if fact["market"] == "장중":
        text += " 장중입니다."
    elif fact["market"] == "장 마감":
        text += " 장이 마감된 값입니다."
    return text, fact["source"]


def strip_noise(question: str) -> str:
    """질문에서 시세를 묻는 말을 걷어 낸다(시험·디버깅용)."""
    return re.sub(
        r"(주가|주식|시세|종가|얼마|알려|줘|어때|지금|오늘|\?)", "", question or ""
    ).strip()


__all__ = [
    "DOMESTIC_STOCKS",
    "INDEXES",
    "WORLD_STOCKS",
    "find_stock",
    "fx_currency",
    "fx_fact",
    "fx_line",
    "fx_sentence",
    "is_fx_question",
    "is_stock_question",
    "stock_fact",
    "stock_line",
    "stock_sentence",
]
