"""언어 코드 — 지원 목록, 정규화, 자동 검출 결과.

Whisper의 다국어 모델은 언어를 스스로 검출한다. 여기서는 그 결과를 다루는
규칙만 둔다: 지원 언어 4개(ko·en·ja·zh), ``ko-KR`` 같은 지역 표기 정규화,
검출 신뢰도 임계값.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 지원 언어: 코드 → (한국어 이름, 원어 이름)
SUPPORTED_LANGUAGES: dict[str, tuple[str, str]] = {
    "ko": ("한국어", "한국어"),
    "en": ("영어", "English"),
    "ja": ("일본어", "日本語"),
    "zh": ("중국어", "中文"),
}

# 흔한 별칭·지역 표기를 코드로 모은다.
_ALIASES: dict[str, str] = {
    "kor": "ko", "korean": "ko", "한국어": "ko", "ko-kr": "ko", "ko_kr": "ko",
    "eng": "en", "english": "en", "영어": "en", "en-us": "en", "en_us": "en", "en-gb": "en",
    "jpn": "ja", "japanese": "ja", "日本語": "ja", "ja-jp": "ja", "ja_jp": "ja",
    "zho": "zh", "chi": "zh", "chinese": "zh", "中文": "zh", "중국어": "zh",
    "zh-cn": "zh", "zh_cn": "zh", "zh-tw": "zh", "zh_tw": "zh",
}


class UnsupportedLanguage(ValueError):
    """지원하지 않는 언어를 요청했다."""


def normalize_language(value: str | None) -> str | None:
    """``ko-KR``·``Korean``·``한국어``를 ``ko``로 맞춘다. 빈 값은 ``None``(자동).

    지원하지 않는 언어는 조용히 바꾸지 않고 거절한다 — 엉뚱한 언어로 전사해
    결과를 망치는 것보다 낫다.
    """
    if value is None:
        return None
    text = value.strip().lower()
    if not text or text in {"auto", "detect", "자동"}:
        return None
    code = _ALIASES.get(text, text)
    if code not in SUPPORTED_LANGUAGES:
        supported = ", ".join(SUPPORTED_LANGUAGES)
        raise UnsupportedLanguage(f"지원하지 않는 언어입니다: {value} (지원: {supported})")
    return code


def language_name(code: str | None) -> str | None:
    if not code:
        return None
    entry = SUPPORTED_LANGUAGES.get(code)
    return entry[0] if entry else code


def supported_languages() -> list[dict]:
    return [
        {"code": code, "name": name, "native_name": native}
        for code, (name, native) in SUPPORTED_LANGUAGES.items()
    ]


@dataclass
class LanguageInfo:
    """한 번의 전사에서 언어에 대해 알게 된 것.

    code: 전사에 실제로 쓴 언어.
    detected: 엔진이 검출한 언어(사용자가 지정했으면 ``None``).
    probability: 검출 신뢰도(0~1, 지정했으면 ``None``).
    """

    code: str | None
    detected: str | None = None
    probability: float | None = None
    skipped_detection: bool = False
    threshold: float = 0.5
    fallback: str | None = None

    def __post_init__(self) -> None:
        # 엔진이 준 값이 지원 밖이면(예: whisper가 ``jw``를 주는 일) 코드만 남긴다.
        if self.code is not None:
            self.code = str(self.code).lower()
        if self.detected is not None:
            self.detected = str(self.detected).lower()

    @property
    def confident(self) -> bool:
        """검출을 건너뛰었거나 확률이 임계값 이상이면 참."""
        if self.skipped_detection or self.probability is None:
            return True
        return self.probability >= self.threshold

    def as_dict(self) -> dict:
        return {
            "language": self.code,
            "language_name": language_name(self.code),
            "detected_language": self.detected,
            "language_probability": (
                round(self.probability, 4) if self.probability is not None else None
            ),
            "detection_skipped": self.skipped_detection,
            "language_confident": self.confident,
            "language_fallback": self.fallback,
        }

def language_info(
    requested: str | None,
    detected: str | None,
    probability: float | None,
    threshold: float = 0.5,
) -> LanguageInfo:
    """요청 언어와 검출 결과로 응답용 언어 정보를 만든다.

    사용자가 언어를 지정했으면 검출은 건너뛴 것으로 기록한다(AC-2).
    """
    if requested:
        return LanguageInfo(
            code=requested,
            detected=None,
            probability=None,
            skipped_detection=True,
            threshold=threshold,
        )
    return LanguageInfo(
        code=detected,
        detected=detected,
        probability=probability,
        threshold=threshold,
    )


@dataclass
class ChunkResult:
    """구간 하나를 전사한 결과 — 텍스트·단어 시각·언어를 한 번에 담는다.

    언어 정보를 단어 시각과 같은 호출에서 받아야 엔진을 두 번 돌리지 않는다.
    """

    text: str = ""
    words: list = field(default_factory=list)  # Word 또는 dict
    language: str | None = None
    language_probability: float | None = None
    detected: bool = False
    # 엔진이 단어 시각을 아예 못 주는 경우(whisper.cpp) — 빈 목록과 구분한다
    words_supported: bool = True
