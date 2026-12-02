"""웹 검색 — 날씨·일반 지식 질문에 '지금 사실'을 붙인다(Issue #43).

원칙
----
* **기본은 꺼짐**(``VT_WEB_SEARCH=1``로 켠다). 꺼져 있으면 이 모듈은
  아무 요청도 보내지 않는다.
* 키·가입·유료 API를 쓰지 않는다. 공개 API 두 곳만 쓴다:

  - **Open-Meteo** (날씨) — 위경도로 현재 기온·상태. 키 불필요.
  - **한국어 위키백과** (일반 지식) — 요약 발췌. 키 불필요.

* 밖으로 나가는 것은 **질문에서 뽑은 검색어·지명뿐**이다. 오디오, 전사문
  전문, 회의 내용은 나가지 않는다.
* 어떤 실패(시간 초과·오류·결과 없음)도 예외를 올리지 않는다 — 라이브 답이
  검색 때문에 깨지면 안 된다. 실패는 ``None``으로 돌려주고 부르는 쪽이
  모델 단독 답으로 돌아간다.

날씨 값은 모델이 아니라 **API 응답에서 직접** 문장을 만든다. 작은 모델에게
숫자를 옮겨 적게 하면 지어낼 위험이 있기 때문이다(#37).
"""

from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request

log = logging.getLogger("voicetotext.websearch")

__all__ = [
    "lookup",
    "is_weather_question",
    "is_fact_question",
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


def is_weather_question(question: str) -> bool:
    """날씨를 묻는 질문인가."""
    text = (question or "").strip()
    return any(word in text for word in _WEATHER_WORDS)


def is_fact_question(question: str) -> bool:
    """위키백과를 찾아볼 만한 **사실** 질문인가.

    "오늘 기분이 어때?" 같은 대화·감정 질문에 위키 요약을 붙이면 엉뚱한 문서가
    답에 섞인다(실측: 기분 질문 → '복면가왕'). 정의·설명을 묻는 말이 있을 때만
    찾는다.
    """
    text = (question or "").strip()
    if not text:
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


def _get_json(url: str, params: dict, timeout: float) -> dict | None:
    """GET JSON — 어떤 실패도 예외로 올리지 않는다."""
    query = urllib.parse.urlencode(params)
    request = urllib.request.Request(
        f"{url}?{query}", headers={"User-Agent": "voicetotext/0.1 (local)"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            raw = response.read(1_000_000)
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001 - 검색 실패가 답을 깨면 안 된다
        # AC-5: 실패는 답을 깨지 않고 모델 단독 답으로 돌아가되, 서버 로그에는 남긴다.
        # 주소는 남기지 않는다 — 검색어·지명이 로그 파일에 쌓이면 안 된다.
        log.info("웹검색 요청 실패(%s): %s", type(exc).__name__, exc)
        return None
    return data if isinstance(data, dict) else None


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


def format_block(lines: list[str]) -> str:
    """모델에게 줄 외부 정보 블록. 빈 목록이면 빈 문자열."""
    items = [line.strip() for line in lines if (line or "").strip()]
    if not items:
        return ""
    body = "\n".join(f"- {item}" for item in items)
    return f"웹에서 방금 확인한 정보(이 정보만 사실로 쓴다):\n{body}"


def lookup(question: str, *, default_place: str = "서울", timeout: float = 3.0) -> tuple[str, list[str]]:
    """질문 하나로 외부 정보를 모은다.

    돌려주는 것: ``(블록, 출처 목록)``. 블록이 빈 문자열이면 쓸 정보가 없었다.
    """
    lines: list[str] = []
    sources: list[str] = []
    if is_weather_question(question):
        place = extract_place(question) or default_place
        line = weather_line(place, timeout)
        if line:
            lines.append(line)
            sources.append(SOURCE_WEATHER)
        else:
            log.info("날씨를 가져오지 못했다 — 모델 단독 답으로 간다")
    elif is_fact_question(question):
        summary = wiki_summary(question, timeout)
        if summary:
            lines.append(summary)
            sources.append(SOURCE_WIKI)
        else:
            log.info("위키백과 요약이 없다 — 모델 단독 답으로 간다")
    return format_block(lines), sources
