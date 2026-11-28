"""단어 타임스탬프 — 자료 구조와 검사.

전사 결과의 각 단어는 ``word·start·end``를 갖는다(AC-1). 시각은 초 단위이고
시간순이며 겹치지 않아야 한다(AC-2).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SPAN_TOLERANCE = 0.001  # 부동소수 오차 허용


@dataclass
class Word:
    word: str
    start: float
    end: float
    confidence: float | None = None

    def as_dict(self) -> dict:
        data = {"word": self.word, "start": round(self.start, 3), "end": round(self.end, 3)}
        if self.confidence is not None:
            # 엔진이 numpy 스칼라를 준다 — 그대로 두면 JSON 직렬화가 깨진다.
            data["confidence"] = round(float(self.confidence), 4)
        return data


class WordTimelineError(ValueError):
    """단어 시각이 규칙(시간순·비중복·양수)을 어겼다."""


def validate_words(words: list[Word]) -> list[Word]:
    """AC-1·AC-2 검사. 위반이 있으면 ``WordTimelineError`` 를 낸다."""
    previous_end = -1.0
    for index, word in enumerate(words):
        if not word.word.strip():
            raise WordTimelineError(f"{index}번 단어가 비어 있다")
        if word.start < 0 or word.end < 0:
            raise WordTimelineError(f"{index}번 단어 시각이 음수다: {word.start}~{word.end}")
        if word.end < word.start:
            raise WordTimelineError(f"{index}번 단어의 끝이 시작보다 이르다: {word.start}~{word.end}")
        if word.start < previous_end - SPAN_TOLERANCE:
            raise WordTimelineError(
                f"{index}번 단어가 앞 단어와 겹친다: 앞 끝 {previous_end:.3f}, 이번 시작 {word.start:.3f}"
            )
        previous_end = word.end
    return words


def shift(words: list[Word], offset: float) -> list[Word]:
    """구간을 잘라 전사했을 때 원본 파일 기준 시각으로 옮긴다."""
    return [Word(w.word, w.start + offset, w.end + offset, w.confidence) for w in words]


def to_text(words: list[Word]) -> str:
    return " ".join(w.word for w in words if w.word.strip()).strip()


def violations(words: list) -> dict:
    """검사 스크립트가 쓰는 요약: 위반 건수를 센다(AC-2 '위반 0건').

    ``Word`` 객체와 dict 표현을 모두 받는다.
    """
    def field(item, name):
        return item.get(name) if isinstance(item, dict) else getattr(item, name)

    out_of_order = 0
    previous_end = -1.0
    for word in words:
        start, end = float(field(word, "start")), float(field(word, "end"))
        if start < previous_end - SPAN_TOLERANCE:
            out_of_order += 1
        previous_end = max(previous_end, end)
    missing = sum(1 for w in words if not str(field(w, "word") or "").strip())
    return {"words": len(words), "out_of_order": out_of_order, "missing": missing}


def as_dicts(words: list[Word]) -> list[dict]:
    return [w.as_dict() for w in words]


def from_dicts(items: list[dict]) -> list[Word]:
    return [
        Word(
            word=str(item.get("word", "")),
            start=float(item.get("start", 0.0)),
            end=float(item.get("end", 0.0)),
            confidence=item.get("confidence"),
        )
        for item in items
    ]


def transcribe_words(engine, wav_path, language: str | None = None, hint: str | None = None):
    """엔진이 단어 시각을 주면 ``(words, 결과)`` 를, 아니면 ``(None, 결과)`` 를 준다.

    ``None``과 "단어가 하나도 없음"을 구분해야 호출 쪽이 텍스트만 받는 경로로
    내려갈 수 있다. 언어 정보는 같은 호출에서 받아 엔진을 두 번 돌리지 않는다.
    """
    method = getattr(engine, "transcribe_chunk", None)
    if method is None:
        return _legacy_transcribe(engine, wav_path)
    try:
        result = method(wav_path, language, hint)
    except TypeError:
        # hint를 모르는 엔진(시험용 가짜 엔진 등) — 두 인자로 다시 부른다.
        result = method(wav_path, language)
    words = [w.as_dict() if isinstance(w, Word) else dict(w) for w in (result.words or [])]
    return (words if result.words_supported else None), result


def _legacy_transcribe(engine, wav_path):
    """``transcribe_chunk``가 없는 엔진(시험용 가짜 엔진 등)을 위한 경로."""
    from .language import ChunkResult

    words_method = getattr(engine, "transcribe_words", None)
    if words_method is not None:
        words = [w.as_dict() if isinstance(w, Word) else dict(w) for w in words_method(wav_path)]
        text = " ".join(w["word"] for w in words)
        return words, ChunkResult(text=text, words=words)
    return None, ChunkResult(text=engine.transcribe(wav_path), words_supported=False)


def refine_words(wav_path, items: list[dict], sample_rate: int = 16_000, prefer: str = "silero") -> list[dict]:
    """단어 시각을 VAD 발화 경계에 맞춘다(경계 보정). 순환 import를 피해 늦게 가져온다."""
    from .alignment import refine_words as _refine

    return _refine(Path(wav_path), items, sample_rate=sample_rate, prefer=prefer)


def shift_words(items: list[dict], offset: float) -> list[dict]:
    return [
        {**item, "start": round(float(item["start"]) + offset, 3), "end": round(float(item["end"]) + offset, 3)}
        for item in items
    ]


def clamp_words(items: list[dict], duration: float) -> list[dict]:
    """파일 길이를 넘는 시각을 자르고, 겹침을 앞 단어 끝에 맞춰 정리한다(AC-2)."""
    limit = max(duration, 0.0)
    out: list[dict] = []
    previous_end = 0.0
    for item in items:
        word = str(item.get("word", "")).strip()
        if not word:
            continue
        start = round(float(item.get("start", 0.0)), 3)
        end = round(float(item.get("end", start)), 3)
        start = max(0.0, min(start, limit)) if limit else max(0.0, start)
        end = max(start, min(end, limit)) if limit else max(start, end)
        if start < previous_end:
            start = previous_end
            end = max(start, end)
        previous_end = end
        entry = {"word": word, "start": start, "end": end}
        if item.get("confidence") is not None:
            entry["confidence"] = round(float(item["confidence"]), 4)
        out.append(entry)
    return out
