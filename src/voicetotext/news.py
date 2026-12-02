"""뉴스 — 방금 나온 헤드라인을 붙인다(Issue #44).

키 없이 열려 있는 RSS만 쓴다.

* **연합뉴스** 섹션 피드(종합·정치·경제·산업·사회·세계·문화·스포츠·건강·지역).
* **BBC 코리아** — 세계 소식이 한국어로 올라온다. 연합뉴스와 함께 본다.

영어 피드(BBC World·NPR·NYT·알자지라)는 **일부러 넣지 않았다**. 접속은 되지만
영어 헤드라인을 7b에 주면 답이 중국어로 나왔다(실측: "오늘的世界新闻来了…").
세계 소식은 BBC 코리아가 한국어로 준다. "미국 뉴스"처럼 나라를 대면 제목에
그 나라 낱말이 든 것만 고른다 — 연합뉴스 '세계' 120건 중 26건이 미국 건이었다.

헤드라인은 **모델을 거치지 않고** 답 문장으로 만든다. 7b에 제목을 주면
"...검거오세훈 시장, 적십자사..."처럼 제목을 그대로 이어 붙여 문장이 깨졌다.
"""

from __future__ import annotations

import email.utils
import re
import time
import xml.etree.ElementTree as ET

from .fetch import get_text

SOURCE_YONHAP = "연합뉴스"
SOURCE_BBC = "BBC 코리아"

YONHAP_FEEDS = {
    "종합": "https://www.yna.co.kr/rss/news.xml",
    "정치": "https://www.yna.co.kr/rss/politics.xml",
    "경제": "https://www.yna.co.kr/rss/economy.xml",
    "산업": "https://www.yna.co.kr/rss/industry.xml",
    "사회": "https://www.yna.co.kr/rss/society.xml",
    "세계": "https://www.yna.co.kr/rss/international.xml",
    "문화": "https://www.yna.co.kr/rss/culture.xml",
    "스포츠": "https://www.yna.co.kr/rss/sports.xml",
    "건강": "https://www.yna.co.kr/rss/health.xml",
    "지역": "https://www.yna.co.kr/rss/local.xml",
}
BBC_FEED = "https://feeds.bbci.co.uk/korean/rss.xml"

_SECTION_WORDS = {
    "경제": ("경제", "증시", "코스피", "환율", "물가", "금리"),
    "정치": ("정치", "국회", "여당", "야당", "대통령"),
    "사회": ("사회", "사건", "사고", "경찰", "검찰"),
    "세계": ("세계", "국제", "해외", "외신"),
    "산업": ("산업", "반도체", "자동차", "기업"),
    "스포츠": ("스포츠", "야구", "축구", "경기"),
    "문화": ("문화", "연예", "영화", "드라마"),
    "건강": ("건강", "병원", "질환", "의료"),
    "지역": ("지역", "지방", "시청", "도청"),
}

# 나라 — 질문에 이 낱말이 있으면 제목에 같은 낱말이 든 것만 고른다.
_COUNTRIES = {
    "미국": ("미국", "美", "트럼프", "백악관", "연준", "워싱턴", "바이든"),
    "중국": ("중국", "中", "시진핑", "베이징"),
    "일본": ("일본", "日", "도쿄", "엔화"),
    "북한": ("북한", "北", "평양"),
    "영국": ("영국", "英", "런던"),
    "유럽": ("유럽", "EU", "독일", "프랑스"),
}

_NEWS_MARKERS = ("뉴스", "소식", "헤드라인", "무슨 일", "속보")

# 제목 앞에 붙는 곳 이름·꼬리표를 걷어 낸다 — "연합뉴스" 같은 말이 문장에 남으면
# 들을 때 어색하다.
_TITLE_NOISE = re.compile(
    r"^\[[^\]]{1,12}\]\s*|\((?:종합|속보|1보|2보)\)\s*|\[(?:종합|속보)\]\s*"
)

# 한국 신문 제목은 한자를 섞어 쓴다(與특위·美 대사·靑·賞). TTS가 그 글자를 중국어로
# 읽거나 건너뛰므로, 제목에 흔한 것만 한국어로 바꿔 둔다.
_HANJA = {
    "與": "여",
    "野": "야",
    "美": "미",
    "中": "중",
    "日": "일",
    "北": "북",
    "南": "남",
    "靑": "청",
    "英": "영",
    "韓": "한",
    "佛": "불",
    "獨": "독",
    "露": "러",
    "亞": "아",
    "歐": "구",
    "政": "정",
    "經": "경",
    "社": "사",
    "醫": "의",
    "券": "권",
    "會": "회",
    "國": "국",
    "軍": "군",
    "李": "이",
    "李": "이",
    "企": "기",
    "張": "장",
    "曺": "조",
    "賞": "상",
    "車": "차",
    "文": "문",
    "尹": "윤",
    "朴": "박",
    "金": "김",
    "崔": "최",
    "鄭": "정",
    "黃": "황",
    "檢": "검",
    "警": "경",
    "對": "대",
    "産": "산",
    "業": "업",
    "選": "선",
    "總": "총",
    "統": "통",
    "發": "발",
    "表": "표",
    "開": "개",
}

# 이 글자가 남아 있으면 한국어 TTS가 잘못 읽는다 — 그 제목은 답에서 건넌다.
# (한자 제목은 120건 중 몇 건뿐이라 건너도 손해가 없다.)
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u2e80-\u2fdf]")


def is_news_question(question: str) -> bool:
    """뉴스를 묻는가."""
    text = (question or "").lower()
    if not text:
        return False
    if any(marker in text for marker in _NEWS_MARKERS):
        return True
    return bool(re.search(r"(오늘|요즘|최근).{0,6}(뉴스|소식|일어난)", text))


def news_section(question: str) -> str | None:
    """질문이 가리키는 섹션. 없으면 ``None``(전체)."""
    text = (question or "").lower()
    for section, words in _SECTION_WORDS.items():
        if any(word in text for word in words):
            return section
    return None


def news_country(question: str) -> str | None:
    """질문이 가리키는 나라. 없으면 ``None``."""
    text = (question or "").lower()
    for country, words in _COUNTRIES.items():
        if country in text:
            return country
        # 한 글자 약어(美·中)는 오탐이 많아 앞뒤를 본다.
        for word in words:
            if len(word) == 1:
                if re.search(rf"[\s(（]{word}[\s)）]|{word}[가-힣]", text):
                    return country
            elif word in text:
                return country
    return None


def _clean_title(title: str) -> str:
    text = _TITLE_NOISE.sub("", str(title or "")).strip()
    text = "".join(_HANJA.get(char, char) for char in text)
    return re.sub(r"\s+", " ", text)


def parse_feed(xml_text: str, *, source: str) -> list[dict]:
    """RSS 2.0 → ``[{title, link, published}]``. 깨진 XML은 빈 목록."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    items: list[dict] = []
    for node in root.iter("item"):
        title = _clean_title(node.findtext("title") or "")
        # 한자가 남은 제목은 버린다 — TTS가 그 글자에서 중국어로 넘어간다(#39).
        if not title or _CJK.search(title):
            continue
        link = (node.findtext("link") or "").strip()
        raw_date = (node.findtext("pubDate") or "").strip()
        items.append(
            {
                "title": title,
                "link": link,
                "published": _epoch(raw_date),
                "source": source,
            }
        )
    return items


def _epoch(raw: str) -> float:
    try:
        stamp = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return 0.0
    if stamp is None:
        return 0.0
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=None).timestamp()
    return stamp.timestamp()


def fetch_headlines(
    question: str = "",
    *,
    timeout: float = 3.0,
    limit: int = 3,
    feed=None,
) -> list[dict]:
    """질문에 맞는 헤드라인 — 최신 순, ``limit``개.

    ``feed``는 시험에서 네트워크를 갈아 끼우는 자리다.
    """
    load = feed or (lambda url, timeout: get_text(url, timeout=timeout))
    section = news_section(question)
    country = news_country(question)
    # 섹션을 물었으면 그 섹션 피드만 본다. 종합 피드를 함께 보면 **최신순으로
    # 섞이면서** 종합 쪽 제목이 이긴다(실측: '경제 뉴스' → 창원 포르쉐 사건).
    # 나라를 물었으면 세계 피드도 본다 — 종합 피드 상위 몇 건에는 그 나라
    # 기사가 한 건뿐이었다(실측: '미국 뉴스' → 1건).
    feeds: list[tuple[str, str]] = []
    if section and section in YONHAP_FEEDS:
        feeds.append((SOURCE_YONHAP, YONHAP_FEEDS[section]))
    elif country:
        feeds.append((SOURCE_YONHAP, YONHAP_FEEDS["세계"]))
        feeds.append((SOURCE_YONHAP, YONHAP_FEEDS["종합"]))
    else:
        feeds.append((SOURCE_YONHAP, YONHAP_FEEDS["종합"]))
    feeds.append((SOURCE_BBC, BBC_FEED))
    # 나라를 물었으면 거를 후보가 넉넉히 필요하다.
    want = limit * 4 if not country else max(limit * 8, 40)
    items: list[dict] = []
    seen: set[str] = set()
    for source, url in feeds:
        payload = load(url, timeout)
        if not payload:
            continue
        before = len(items)
        for item in parse_feed(payload, source=source):
            key = item["title"]
            if key in seen:
                continue
            seen.add(key)
            items.append(item)
        # 이 피드에서 충분히 얻었으면 다음 피드까지 가지 않는다 — 섞이면
        # 섹션·출처가 뒤섞인다.
        if len(items) - before >= want:
            break
    fresh = [item for item in items if _recent(item["published"])]
    pool = fresh or items
    if country:
        words = _COUNTRIES[country]
        matching = [
            item
            for item in pool
            if any(word.lower() in item["title"].lower() for word in words)
        ]
        pool = matching or pool
    pool.sort(key=lambda item: item["published"], reverse=True)
    return pool[:limit]


def _recent(stamp: float, hours: float = 36.0) -> bool:
    """최근 것만 — 낡은 헤드라인을 '오늘'이라고 읽으면 안 된다."""
    return bool(stamp) and (time.time() - stamp) <= hours * 3600


def _as_sentence(title: str) -> str:
    """제목을 듣기 좋은 문장으로 — 꼬리표를 걷고 마침표를 붙인다."""
    text = title.strip().rstrip(".")
    return text if text.endswith(("다", "요", "음", "함")) else text + "."


def headlines(question: str, *, timeout: float = 3.0, limit: int = 3, feed=None):
    """``(문장 목록, 출처 목록)``. 실패·0건이면 빈 값."""
    items = fetch_headlines(question, timeout=timeout, limit=limit, feed=feed)
    if not items:
        return [], []
    lines = [_as_sentence(item["title"]) for item in items]
    sources = sorted({item["source"] for item in items})
    return lines, sources


def news_lines(question: str, *, timeout: float = 3.0, limit: int = 3, feed=None):
    """모델 프롬프트용 헤드라인 줄 — ``(줄, 출처)``."""
    lines, sources = headlines(question, timeout=timeout, limit=limit, feed=feed)
    if not lines:
        return "", []
    return "\n".join(f"- {line}" for line in lines), ", ".join(sources)


def news_sentence(question: str, *, timeout: float = 3.0, limit: int = 3, feed=None):
    """뉴스를 **답 문장으로** 만든다(모델을 부르지 않는다)."""
    lines, sources = headlines(question, timeout=timeout, limit=limit, feed=feed)
    if not lines:
        return None
    section = news_section(question)
    country = news_country(question)
    if country:
        lead = f"{country} 관련 소식은"
    elif section:
        lead = f"{section} 소식은"
    else:
        lead = "지금 주요 소식은"
    body = " ".join(lines)
    return f"{lead} 이렇습니다. {body}", ", ".join(sources)


__all__ = [
    "BBC_FEED",
    "SOURCE_BBC",
    "SOURCE_YONHAP",
    "YONHAP_FEEDS",
    "fetch_headlines",
    "headlines",
    "is_news_question",
    "news_country",
    "news_lines",
    "news_section",
    "news_sentence",
    "parse_feed",
]
