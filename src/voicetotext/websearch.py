"""웹 검색 — 날씨·환율·주가·뉴스·일반 지식에 '지금 사실'을 붙인다(Issue #43·#44).

원칙
----
* **기본은 꺼짐**(``VT_WEB_SEARCH=1``로 켠다). 꺼져 있으면 이 모듈은
  아무 요청도 보내지 않는다.
* 키·가입·유료 API를 쓰지 않는다. 열려 있는 곳만 쓴다:

  - **Open-Meteo** (날씨) — 위경도로 현재 기온·상태.
  - **한국어 위키백과** (일반 지식) — 요약 발췌.
  - **ExchangeRate-API·Frankfurter** (환율) — ``market.py``.
  - **네이버 금융 폴링 JSON** (주가·지수) — ``market.py``.
  - **연합뉴스·BBC 코리아 RSS** (뉴스) — ``news.py``.

* 밖으로 나가는 것은 **지명·통화 코드·종목 코드·섹션** 정도다. 질문 문장,
  오디오, 전사문, 회의 내용은 나가지 않는다.
* 어떤 실패(시간 초과·오류·결과 없음)도 예외를 올리지 않는다 — 라이브 답이
  검색 때문에 깨지면 안 된다. 실패는 ``None``으로 돌려주고 부르는 쪽이
  모델 단독 답으로 돌아간다.

날씨·환율·주가 값은 모델이 아니라 **API 응답에서 직접** 문장을 만든다. 작은
모델에게 숫자를 옮겨 적게 하면 지어낼 위험이 있기 때문이다(#37).

'네이버·다음에서 검색해 오면 되지 않나'는 요청(#44)은 **받지 않는다**: 두 검색
페이지 모두 robots.txt가 ``Disallow: /``이고 네이버는 RAG 목적 수집을 명시적으로
금지한다. 대신 검색 없이도 얻을 수 있는 데이터 주소를 쓴다.
"""

from __future__ import annotations

import json  # noqa: F401 - 시험이 _get_json을 갈아 끼울 때 쓴다
import logging
import re
import urllib.parse  # noqa: F401 - 같은 이유로 남긴다
import urllib.request  # noqa: F401

from .fetch import get_json as _get_json
from .market import (
    fx_line,
    fx_sentence,
    is_fx_question,
    is_stock_question,
    stock_line,
    stock_sentence,
)
from .news import headlines, is_news_question, news_lines, news_sentence

# fetch.py와 같은 이름이다 — 한 곳에서 로그를 걸어 두면 전부 잡힌다.
log = logging.getLogger("voicetotext.websearch")

__all__ = [
    "lookup",
    "direct_answer",
    "is_weather_question",
    "is_fact_question",
    "is_fx_question",
    "is_stock_question",
    "is_news_question",
    "extract_place",
    "weather_line",
    "wiki_summary",
    "format_block",
]

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
WIKI_URL = "https://ko.wikipedia.org/w/api.php"

SOURCE_WEATHER = "Open-Meteo"
SOURCE_WIKI = "한국어 위키백과"

# WMO 날씨 코드 → 한국어(Open-Meteo 문서 기준).
_WEATHER_CODES = {
    0: "맑음",
    1: "대체로 맑음",
    2: "구름 조금",
    3: "흐림",
    45: "안개",
    48: "서리 안개",
    51: "약한 이슬비",
    53: "이슬비",
    55: "강한 이슬비",
    56: "언 이슬비",
    57: "강한 언 이슬비",
    61: "약한 비",
    63: "비",
    65: "강한 비",
    66: "언 비",
    67: "강한 언 비",
    71: "약한 눈",
    73: "눈",
    75: "강한 눈",
    77: "싸락눈",
    80: "약한 소나기",
    81: "소나기",
    82: "강한 소나기",
    85: "약한 눈 소나기",
    86: "강한 눈 소나기",
    95: "천둥번개",
    96: "천둥번개와 우박",
    99: "강한 천둥번개와 우박",
}

# 날씨를 묻는 말 — 이 낱말이 없으면 날씨 조회를 하지 않는다.
_WEATHER_WORDS = (
    "날씨",
    "기온",
    "온도",
    "더워",
    "더운",
    "추워",
    "추운",
    "비 와",
    "비와",
    "비 오",
    "비오",
    "눈 와",
    "눈와",
    "눈 오",
    "눈오",
    "우산",
    "습도",
    "바람",
)

# 지명을 뽑을 때 잘라 낼 조사·어미(긴 것부터).
_PLACE_TAIL = (
    "에서는",
    "에서",
    "에는",
    "에",
    "은",
    "는",
    "이",
    "가",
    "의",
    "도",
    "쪽",
    "근처",
    "지역",
)

# 지명 앞에 붙는 군더더기 — 이 토큰은 지명이 아니다.
_PLACE_LEAD = (
    "오늘",
    "내일",
    "모레",
    "지금",
    "현재",
    "이번",
    "우리",
    "요즘",
    "밤에",
    "아침에",
    "저녁에",
    "낮에",
    "여기",
    "거기",
)


# 우리 일정·상황을 묻는 말 — 위키백과를 뒤져도 답이 없다(오히려 엉뚱한 문서가 온다).
_OUR_WORDS = (
    "회의",
    "일정",
    "우리",
    "내일 우리",
    "이번 주",
    "몇 시",
    "점심",
    "저녁",
    "배고",
    "피곤",
    "기분",
)


def is_weather_question(question: str) -> bool:
    """날씨를 묻는 질문인가."""
    text = (question or "").strip()
    return any(word in text for word in _WEATHER_WORDS)


def is_fact_question(question: str) -> bool:
    """위키백과를 찾아볼 만한 **사실** 질문인가.

    "오늘 기분이 어때?" 같은 대화·감정 질문에 위키 요약을 붙이면 엉뚱한 문서가
    답에 섞인다(실측: 기분 질문 → '복면가왕', 회의 시간 질문 → '가요무대').
    정의·설명을 묻는 말이 있고, **우리 상황을 묻는 말이 없을 때만** 찾는다.
    """
    text = (question or "").strip()
    if not text:
        return False
    # 우리 일정·상황을 묻는 말 — 위키백과에 답이 있을 수 없다.
    if any(word in text for word in _OUR_WORDS):
        return False
    return any(
        marker in text
        for marker in (
            "뭐야",
            "뭐지",
            "뭐예요",
            "무엇",
            "누구",
            "언제",
            "어디",
            "얼마",
            "몇 ",
            "왜 ",
            "어떻게",
            "알려",
            "설명",
            "뜻",
            "의미",
            "차이",
            "역사",
            "유래",
            "정의",
            "원리",
        )
    )


def extract_place(question: str) -> str:
    """질문에서 지명을 뽑는다. 못 뽑으면 빈 문자열.

    형태소 분석기 없이 '날씨' 낱말 앞의 토큰을 지명 후보로 본다 —
    ``"서울 날씨 어때?"`` → ``"서울"``, ``"부산은 지금 비 와?"`` → ``"부산"``.
    조사·군더더기(오늘·지금)·날씨 낱말은 후보에서 건너뛴다.
    """
    text = (question or "").strip().rstrip("?.!。？！ ")
    if not text:
        return ""
    # '날씨'·'기온'·'비' 같은 낱말 앞부분만 후보로 본다.
    head = re.split(r"(날씨|기온|온도|비|눈|우산|습도|바람)", text, maxsplit=1)[0]
    head = head.strip(" ,.?!~")
    tokens = [t for t in re.split(r"[\s,]+", head) if t]
    # 뒤에서부터 진짜 지명처럼 보이는 토큰을 찾는다.
    for token in reversed(tokens):
        candidate = token
        changed = True
        while changed:
            changed = False
            for tail in _PLACE_TAIL:
                if candidate.endswith(tail) and len(candidate) > len(tail):
                    candidate = candidate[: -len(tail)]
                    changed = True
                    break
        if candidate in _PLACE_LEAD or candidate in _WEATHER_WORDS:
            continue
        if len(candidate) < 2 or not re.fullmatch(r"[가-힣]+", candidate):
            continue
        return candidate
    return ""


def _geocode(place: str, timeout: float) -> dict | None:
    """지명 → 위경도. '서울'은 광역명으로 다시 시도한다(실측: '서울' 단독은 0건)."""
    candidates = [place]
    if not place.endswith(("시", "도", "군", "구")):
        candidates.append(f"{place}특별시")
        candidates.append(f"{place}광역시")
    for name in candidates:
        data = _get_json(
            GEOCODE_URL, {"name": name, "count": 1, "language": "ko", "format": "json"}, timeout
        )
        results = (data or {}).get("results") or []
        if results:
            first = results[0]
            if first.get("latitude") is None:
                continue
            return first
    return None


def weather_line(place: str, timeout: float = 3.0) -> str | None:
    """현재 날씨 한 줄. 실패하면 ``None``.

    숫자는 API 응답 그대로 쓴다 — 모델이 옮겨 적지 않는다(#37).
    """
    place = (place or "").strip()
    if not place:
        return None
    spot = _geocode(place, timeout)
    if not spot:
        return None
    data = _get_json(
        FORECAST_URL,
        {
            "latitude": spot["latitude"],
            "longitude": spot["longitude"],
            "current": "temperature_2m,weather_code,relative_humidity_2m",
            "timezone": "auto",
        },
        timeout,
    )
    current = (data or {}).get("current") or {}
    temp = current.get("temperature_2m")
    if temp is None:
        return None
    code = current.get("weather_code")
    desc = _WEATHER_CODES.get(code, "알 수 없음")
    name = spot.get("name") or place
    humidity = current.get("relative_humidity_2m")
    parts = [f"{name} 현재 {temp:g}도, {desc}"]
    if humidity is not None:
        parts.append(f"습도 {humidity:g}%")
    return ", ".join(parts)


def wiki_summary(question: str, timeout: float = 3.0, limit: int = 2) -> str | None:
    """한국어 위키백과 요약. 실패·결과 없음이면 ``None``.

    검색어는 **질문에서 군더더기를 뺀 말**이다(질문 문장 전체를 보내지 않는다).
    """
    query = _wiki_query(question)
    if not query:
        return None
    data = _get_json(
        WIKI_URL,
        {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": limit,
            "format": "json",
            "utf8": 1,
        },
        timeout,
    )
    hits = ((data or {}).get("query") or {}).get("search") or []
    for hit in hits:
        title = (hit or {}).get("title")
        if not title:
            continue
        extract = _wiki_extract(title, timeout)
        if extract:
            return f"{title}: {extract}"
    return None


def _wiki_extract(title: str, timeout: float) -> str | None:
    data = _get_json(
        WIKI_URL,
        {
            "action": "query",
            "prop": "extracts",
            "exintro": 1,
            "explaintext": 1,
            "titles": title,
            "format": "json",
            "utf8": 1,
            "redirects": 1,
        },
        timeout,
    )
    pages = ((data or {}).get("query") or {}).get("pages") or {}
    for page in pages.values():
        text = str((page or {}).get("extract") or "").strip()
        if text:
            return _first_sentences(text, 2)
    return None


def _first_sentences(text: str, count: int) -> str:
    parts = re.split(r"(?<=[.!?。])\s+", text.strip())
    return " ".join(p.strip() for p in parts[:count] if p.strip())[:400]


def _wiki_query(question: str) -> str:
    """질문 → 검색어. 의문형 어미·군더더기만 걷어 낸다."""
    text = (question or "").strip().rstrip("?.!。？！ ")
    text = re.sub(
        r"(이 뭐야|뭐야|가 뭐야|은 뭐야|는 뭐야|누구야|누구인가요|뭐지|무엇인가요|인가요|"
        r"알려 줘|알려줘|궁금해|설명해 줘|설명해줘|"
        r"대해서|에 대해|좀)",
        " ",
        text,
    )
    return " ".join(text.split()).strip()


def format_block(lines: list[str], *, header: str | None = None) -> str:
    """모델에게 줄 외부 정보 블록. 빈 목록이면 빈 문자열."""
    items = [line.strip() for line in lines if (line or "").strip()]
    if not items:
        return ""
    body = "\n".join(f"- {item}" for item in items)
    title = header or "웹에서 방금 확인한 정보(이 정보만 사실로 쓴다):"
    return f"{title}\n{body}"


# 종류마다 모델에게 다른 지시를 준다. 뉴스는 **요약하지 말고 전하게** 해야
# 7b가 해설을 지어내지 않는다(실측: 그냥 주면 "이는 …을 보여주는 것 같습니다").
NEWS_HEADER = (
    "방금 확인한 뉴스 헤드라인이다. 이 중 두 개만 골라 제목에 적힌 사실만으로 "
    "전한다. 요약·해설·추측을 덧붙이지 않고, 헤드라인에 없는 내용은 말하지 않는다:"
)


def direct_answer(question: str, *, timeout: float = 3.0) -> tuple[str, list[str]] | None:
    """모델을 거치지 않고 **바로 답할 수 있는** 질문인가(Issue #44).

    환율·주가·뉴스는 값이 문장 하나짜리이고 정답이 이미 숫자·제목으로 정해져
    있다. 모델에 넘기면 7b가 숫자를 그럴듯하게 다듬거나 제목을 이어 붙여
    문장을 깨트렸다(실측: "...검거오세훈 시장, 적십자사...", "경제 뉴스"는
    한자(與특위)가 섞였다는 이유로 실패). 그래서 이 셋은 **데이터에서 바로**
    문장을 만든다.

    날씨·위키는 모델을 거친다 — 숫자를 섞어 자연스럽게 풀어야 하고, 위키는
    요약이 문단이라 문장 하나로 끝나지 않는다.
    """
    question = (question or "").strip()
    if not question:
        return None
    if is_fx_question(question):
        got = fx_sentence(question, timeout)
        return (got[0], [got[1]]) if got else None
    if is_stock_question(question):
        got = stock_sentence(question, timeout)
        return (got[0], [got[1]]) if got else None
    if is_news_question(question):
        got = news_sentence(question, timeout=timeout)
        return (got[0], [item.strip() for item in got[1].split(",") if item.strip()]) if got else None
    return None


def lookup(question: str, *, default_place: str = "서울", timeout: float = 3.0) -> tuple[str, list[str]]:
    """질문 하나로 외부 정보를 모은다.

    돌려주는 것: ``(블록, 출처 목록)``. 블록이 빈 문자열이면 쓸 정보가 없었다.

    순서에 이유가 있다. 날씨(가장 구체적) → 시세 → 뉴스 → 일반 지식. 앞에서
    정보를 얻었으면 뒤는 부르지 않는다 — 바깥으로 나가는 요청을 줄이고, 엉뚱한
    문서가 답에 섞이는 것을 막는다.
    """
    if is_weather_question(question):
        place = extract_place(question) or default_place
        line = weather_line(place, timeout)
        if line:
            return format_block([line]), [SOURCE_WEATHER]
        log.info("날씨를 가져오지 못했다 — 모델 단독 답으로 간다")
        return "", []
    for check, fetch in ((is_fx_question, fx_line), (is_stock_question, stock_line)):
        if check(question):
            got = fetch(question, timeout)
            if got:
                line, source = got
                return format_block([line]), [source]
            log.info("시세를 가져오지 못했다 — 모델 단독 답으로 간다")
            return "", []
    if is_news_question(question):
        block, source_text = news_lines(question, timeout=timeout)
        if block:
            sources = [item.strip() for item in source_text.split(",") if item.strip()]
            return format_block([block], header=NEWS_HEADER), sources
        log.info("헤드라인을 가져오지 못했다 — 모델 단독 답으로 간다")
        return "", []
    if is_fact_question(question):
        summary = wiki_summary(question, timeout)
        if summary:
            return format_block([summary]), [SOURCE_WIKI]
        log.info("위키백과 요약이 없다 — 모델 단독 답으로 간다")
    return "", []
