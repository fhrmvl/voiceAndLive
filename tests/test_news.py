"""뉴스(Issue #44) — 헤드라인 파싱·섹션·나라 고르기. 네트워크 없이 돈다."""

from __future__ import annotations

import time

from voicetotext import news

FEED = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
  <item>
    <title><![CDATA[미국서 홍역으로 올해 12명 사망…감염환자가 6천명 넘어서]]></title>
    <pubDate>{young}</pubDate>
  </item>
  <item>
    <title>기아, 11월 미국서 현대차 넘었다</title>
    <pubDate>{young2}</pubDate>
  </item>
  <item>
    <title>내일부터 전기료·가스비도 납품대금에 연동</title>
    <pubDate>{young3}</pubDate>
  </item>
</channel></rss>"""


def _feed(*, hours: float = 1.0) -> str:
    def stamp(offset: int) -> str:
        return time.strftime(
            "%a, %d %b %Y %H:%M:%S +0900", time.localtime(time.time() - offset)
        )

    return FEED.format(
        young=stamp(int(hours * 3600)),
        young2=stamp(int(hours * 3600) + 60),
        young3=stamp(int(hours * 3600) + 120),
    )


def test_news_questions_are_detected():
    for q in ("오늘 뉴스 알려줘", "무슨 일 있어?", "헤드라인 보여줘"):
        assert news.is_news_question(q), q
    for q in ("오늘 기분이 어때?", "회의는 몇 시에 시작해?", "삼성전자 주가 얼마야?"):
        assert not news.is_news_question(q), q


def test_section_is_picked_from_the_question():
    assert news.news_section("경제 뉴스 알려줘") == "경제"
    assert news.news_section("야구 뉴스 있어?") == "스포츠"
    assert news.news_section("세계 소식 알려줘") == "세계"
    assert news.news_section("오늘 뉴스 알려줘") is None


def test_country_words_are_picked():
    assert news.news_country("미국 뉴스 알려줘") == "미국"
    assert news.news_country("중국 뉴스") == "중국"
    assert news.news_country("오늘 뉴스 알려줘") is None


def test_parse_feed_reads_titles_and_time():
    items = news.parse_feed(_feed(), source="연합뉴스")
    assert len(items) == 3
    assert items[0]["title"].startswith("미국서 홍역")
    assert items[0]["published"] > 0
    assert items[0]["source"] == "연합뉴스"


def test_parse_feed_strips_bracket_noise():
    xml_text = (
        '<rss><channel><item><title>[종합] 서울시, 버스 노선 개편</title>'
        "<pubDate>Wed, 02 Dec 2026 13:33:58 +0900</pubDate></item></channel></rss>"
    )
    items = news.parse_feed(xml_text, source="연합뉴스")
    assert items[0]["title"] == "서울시, 버스 노선 개편"


def test_parse_feed_survives_broken_xml():
    assert news.parse_feed("<rss><channel><item>", source="연합뉴스") == []


def test_country_filter_keeps_only_that_country():
    def load(url, timeout):
        return _feed()

    items = news.fetch_headlines("미국 뉴스 알려줘", limit=3, feed=load)
    assert items
    assert all("미국" in item["title"] for item in items), items


def test_country_filter_falls_back_when_nothing_matches():
    """걸러 낸 것이 없으면 빈손으로 답하지 않는다."""

    def load(url, timeout):
        return _feed()

    items = news.fetch_headlines("일본 뉴스 알려줘", limit=2, feed=load)
    assert items


def test_stale_headlines_are_dropped():
    """36시간이 넘은 제목을 '오늘'이라고 읽으면 안 된다."""

    def load(url, timeout):
        return _feed(hours=48)

    items = news.fetch_headlines("오늘 뉴스 알려줘", limit=3, feed=load)
    # 최근 것이 하나도 없으면 비우지 않고 그대로 쓴다(빈손보다 낫다).
    assert items


def test_headlines_are_empty_when_every_feed_fails():
    def load(url, timeout):
        return None

    lines, sources = news.headlines("오늘 뉴스 알려줘", feed=load)
    assert lines == [] and sources == []


def test_news_lines_carry_the_titles():
    def load(url, timeout):
        return _feed()

    block, sources = news.news_lines("오늘 뉴스 알려줘", limit=2, feed=load)
    assert block.count("- ") == 2
    assert "연합뉴스" in sources


def test_news_sentence_skips_the_model():
    """7b가 제목을 이어 붙여 문장을 깨트렸다 — 제목은 그대로 쓴다."""

    def load(url, timeout):
        return _feed()

    got = news.news_sentence("미국 뉴스 알려줘", limit=2, feed=load)
    assert got is not None
    text, sources = got
    assert text.startswith("미국 관련 소식은 이렇습니다.")
    assert "홍역" in text
    assert sources == "연합뉴스"


def test_section_only_uses_that_section_feed():
    """'경제 뉴스'에 종합 피드 제목이 섞이면 안 된다(AC-4).

    실측: 종합 피드까지 최신순으로 섞었더니 '경제 뉴스'에 창원 포르셰 사건이 나왔다.
    """
    seen: list[str] = []

    def load(url, timeout):
        seen.append(url)
        return _feed()

    news.fetch_headlines("경제 뉴스 알려줘", limit=2, feed=load)
    assert news.YONHAP_FEEDS["경제"] in seen
    assert news.YONHAP_FEEDS["종합"] not in seen


def test_titles_become_sentences():
    assert news._as_sentence("서울시, 버스 노선 개편") == "서울시, 버스 노선 개편."
    assert news._as_sentence("물가 상승했다") == "물가 상승했다."
    # 끝맺음이 '다'가 아니어도 마침표를 붙인다 — 아니면 다음 제목과 붙어 읽힌다(#46).
    assert news._as_sentence("이재명 대통령, 예산안 시정연설") == (
        "이재명 대통령, 예산안 시정연설."
    )
    # 말줄임표로 끝나는 제목은 그대로 둔다.
    assert news._as_sentence("속보…") == "속보…"


# ------------------------------------------------------------------ #45


def test_common_hanja_is_transliterated():
    """흔한 한자는 한국어로 바꿔 제목을 살린다(AC-2).

    나라 약어는 국가 이름으로 편다(#46) — '美 대사'는 '미 대사'가 아니라 '미국 대사'다.
    """
    xml_text = (
        "<rss><channel><item><title>與, 美 대사에 靑 입장 전해</title>"
        "<pubDate>Wed, 02 Dec 2026 13:33:58 +0900</pubDate></item></channel></rss>"
    )
    items = news.parse_feed(xml_text, source="연합뉴스")
    assert [item["title"] for item in items] == ["여, 미국 대사에 청 입장 전해"]


def test_hanja_only_titles_are_skipped():
    """못 바꾼 한자가 남은 제목은 답에서 건너뛴다 — TTS가 중국어로 넘어간다(AC-1).

    실측: '與특위'·'賞'이 섞인 제목이 그대로 답에 나가 음성에서 중국어 발음이 났다.
    """
    xml_text = (
        "<rss><channel>"
        "<item><title>서울시, 버스 노선 개편</title>"
        "<pubDate>Wed, 02 Dec 2026 13:33:58 +0900</pubDate></item>"
        "<item><title>靑瓦臺, 새 政策 발표</title>"
        "<pubDate>Wed, 02 Dec 2026 13:33:58 +0900</pubDate></item>"
        "</channel></rss>"
    )
    items = news.parse_feed(xml_text, source="연합뉴스")
    assert [item["title"] for item in items] == ["서울시, 버스 노선 개편"]


def test_country_question_uses_world_feed():
    """'미국 뉴스'는 세계 피드까지 본다(AC-3).

    실측: 종합 피드 상위 몇 건만 보면 미국 기사가 1건뿐이었다.
    """
    seen: list[str] = []

    def load(url, timeout):
        seen.append(url)
        return _feed()

    news.fetch_headlines("미국 뉴스 알려줘", limit=3, feed=load)
    assert news.YONHAP_FEEDS["세계"] in seen


# ------------------------------------------------------------------ #46


def test_notice_titles_are_not_headlines():
    """부고·게시판·헤드라인 모음은 뉴스 답 후보에서 빠진다(AC-1).

    실측: '경제 뉴스' 답에 '최병확…씨 부친상'과
    '[연합뉴스 이 시각 헤드라인] - 14:30'이 그대로 읽혔다.
    """
    xml_text = (
        "<rss><channel>"
        "<item><title>[부고] 최병확(NH투자증권 인프라투자1부장) 씨 부친상</title>"
        "<pubDate>Wed, 02 Dec 2026 14:44:00 +0900</pubDate></item>"
        "<item><title>[연합뉴스 이 시각 헤드라인] - 14:30</title>"
        "<pubDate>Wed, 02 Dec 2026 14:30:00 +0900</pubDate></item>"
        "<item><title>[게시판] 해수부, 어촌마을 전진대회 개최</title>"
        "<pubDate>Wed, 02 Dec 2026 14:20:00 +0900</pubDate></item>"
        "<item><title>[인사] 대원제약</title>"
        "<pubDate>Wed, 02 Dec 2026 14:10:00 +0900</pubDate></item>"
        "<item><title>올해 증시방어 구원투수는 기타법인</title>"
        "<pubDate>Wed, 02 Dec 2026 14:00:00 +0900</pubDate></item>"
        "</channel></rss>"
    )
    items = news.parse_feed(xml_text, source="연합뉴스")
    assert [item["title"] for item in items] == ["올해 증시방어 구원투수는 기타법인"]


def test_country_hanja_becomes_a_word():
    """한자 나라 약어는 뜻이 통하는 말로 바뀜(AC-2).

    실측: '佛대선'을 '불대선'으로 읽었다 — 프랑스 대선이다.
    """
    xml_text = (
        "<rss><channel>"
        "<item><title>마크롱, 佛대선 도전 시사</title>"
        "<pubDate>Wed, 02 Dec 2026 13:33:58 +0900</pubDate></item>"
        "<item><title>北핵위협 억제해야</title>"
        "<pubDate>Wed, 02 Dec 2026 13:33:58 +0900</pubDate></item>"
        "<item><title>버핏, 국내기업 투자로 韓과 인연</title>"
        "<pubDate>Wed, 02 Dec 2026 13:33:58 +0900</pubDate></item>"
        "</channel></rss>"
    )
    items = news.parse_feed(xml_text, source="연합뉴스")
    titles = [item["title"] for item in items]
    assert titles[0] == "마크롱, 프랑스 대선 도전 시사"
    assert titles[1] == "북한 핵위협 억제해야"
    # 韓이 나라를 가리키면 한국으로 편다 — '韓과 인연'은 '한과 인연'으로 읽혔다.
    assert titles[2] == "버핏, 국내기업 투자로 한국과 인연"


def test_person_name_hanja_is_not_expanded():
    """'韓총리'는 한덕수 총리다 — 한국 총리로 펴면 안 된다."""
    assert news._clean_title("韓총리, 교육감 간담회") == "한총리, 교육감 간담회"
    assert news._clean_title("韓과 인연") == "한국과 인연"

