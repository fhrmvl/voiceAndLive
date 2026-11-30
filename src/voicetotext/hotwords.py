"""자주 쓰는 고유명사 사전 — 전사 오인식을 줄인다(Issue #21).

회의에서 사람 이름·회사명·제품명이 자주 나오면 모델이 엉뚱한 표기로 쓴다
("경민터트", "수윤의 공유에만"). 사전은 ``data_dir/hotwords.json``에 저장하고,

1. **전사** — 기존 어휘 힌트(``VT_LANGUAGE_HINTS``)와 합쳐 어휘 힌트로 쓴다.
   합치는 쪽(``jobs._merged_hints``)이 ``hint_policy``를 확인하고, ``auto``
   정책은 힌트가 결과를 뒤덮으면 힌트 없이 다시 전사한다(기존 Issue #8 AC-3).
2. **정리** — 힌트가 전사문에 새어 나왔으면 ``clean_transcript``가
   ``strip_leaked_hint``로 걷어낸다. 새어 나온 낱말은 힌트 목록 전체가 대상이다.
3. **편집기** — 기록에서 빈출 낱말을 후보로 뽑아(``candidates_from_text``)
   추가·제거를 돕는다.

``server-data`` 같은 사용자 데이터 폴더 안의 *파일 하나만* 읽고 쓴다.
앱 밖(테스트 등)에서는 인수로 파일을 넘기면 된다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

# 한 사전에서 쓸 수 있는 낱말 수. 더 이상은 모델이 잘 못 따라온다.
MAX_HOTWORDS = 100
# 낱말 하나 길이의 상한(문장은 넣을 수 없다).
MAX_WORD_LENGTH = 50
# 어휘 힌트에 담는 총 글자 수 — ``hints.build_hint``와 같은 상한을 쓴다.
PROMPT_CHAR_BUDGET = 400
# 후보로 올릴 낱말의 최소 길이(한국어 2글자, 영어 2자).
_MIN_CANDIDATE_LEN = 2
# 기록 한 번에서 몇 번 이상 나오면 후보로 본다.
_MIN_COUNT = 2
# 편집기가 보여 주는 후보 상한.
MAX_CANDIDATES = 40


class HotwordError(ValueError):
    """사전 형식이 잘못됐을 때(낱말 길이·중복·한도 초과)."""


def default_path(settings) -> Path:
    """사전 파일 위치 — 사용자 데이터 폴더의 ``hotwords.json``."""
    return Path(settings.data_dir) / "hotwords.json"


def _normalize(raw: str) -> str:
    return " ".join(raw.split())


def _load(file: Path) -> list[str]:
    if not file.exists():
        return []
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:  # pragma: no cover - 손상된 파일
        raise HotwordError(f"고유명사 사전을 읽을 수 없습니다: {exc}") from exc
    raw_words = data.get("words", []) if isinstance(data, dict) else []
    return [_normalize(str(w)) for w in raw_words if str(w).strip()]


def _save(file: Path, words: list[str]) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"words": words}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(file)


def _dedupe(words: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for word in words:
        key = word.lower()
        if key not in seen:
            seen.add(key)
            out.append(word)
    return out


def _validate(words: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in words:
        word = _normalize(str(raw))
        if not word:
            continue
        if len(word) > MAX_WORD_LENGTH:
            raise HotwordError(f"낱말이 {MAX_WORD_LENGTH}자를 넘습니다: {word[:20]}…")
        cleaned.append(word)
    deduped = _dedupe(cleaned)
    if len(deduped) > MAX_HOTWORDS:
        raise HotwordError(f"낱말은 {MAX_HOTWORDS}개까지입니다(지금 {len(deduped)}개).")
    return deduped


def set_hotwords(file: Path, words: list[str]) -> list[str]:
    """사전을 통째로 바꾼다(편집기가 쓰는 진입점). 반환값은 저장된 목록."""
    deduped = _validate(words)
    _save(file, deduped)
    return deduped


def add_hotword(file: Path, word: str) -> list[str]:
    """낱말 하나를 추가한다(중복이면 그대로)."""
    existing = _load(file)
    if any(w.lower() == _normalize(str(word)).lower() for w in existing):
        return existing
    return set_hotwords(file, [*existing, word])


def remove_hotword(file: Path, word: str) -> list[str]:
    """낱말 하나를 뺀다(없으면 그대로)."""
    target = _normalize(str(word)).lower()
    existing = [w for w in _load(file) if w.lower() != target]
    return set_hotwords(file, existing)


def get_hotwords(file: Path) -> list[str]:
    """지금의 사전 목록."""
    return _load(file)


def build_prompt(words: list[str], max_chars: int = PROMPT_CHAR_BUDGET) -> str:
    """어휘 힌트로 쓸 문자열을 만든다.

    ``hints.build_hint``과 같은 규칙(쉼표로 나열, 글자 상한에서 잘라낸다).
    상한은 모델이 힌트를 읽을 수 있는 한계 안에 두기 위해서다 — 힌트가 길면
    전사가 느려지고 결과가 힌트로 끌린다(Issue #8 AC-3).
    """
    if not words:
        return ""
    text = ", ".join(words)
    return text[:max_chars]


_KO_STOPWORDS = {
    "다음", "위해", "통해", "있다", "없다", "했다", "있는", "것이다", "그래서",
    "하지만", "그러나", "예를", "때문에", "대해", "해야", "하면", "되면", "것을",
    "정도", "정도", "그리고", "그런데", "그러면", "아니", "맞아요", "그러니까",
}
_EN_STOPWORDS = {"the", "a", "an", "and", "or", "but", "for", "with", "that", "this"}

_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9'\-]*(?:\s[A-Za-z][A-Za-z0-9'\-]*)*|[\uac00-\ud7a3]{2,}")
# 한국어 조사가 붙으면 같은 이름도 다른 표기로 흩어지므로, 조사 없이도 센다.
_KO_PARTICLE = re.compile(r"(이|가|은|는|을|를|의|으로|로|에|에서|에게|으로|한테|한테서)$")


def candidates_from_text(text: str, limit: int = MAX_CANDIDATES) -> list[str]:
    """전사문에서 자주 나오는 고유명사 후보를 뽑는다(Issue #21).

    고유명사는 같은 표기가 여러 번 나온다. 빈출 순으로 주되, 기능어는 제외한다.
    이미 사전에 있는 낱말을 걸러내는 것은 편집기 쪽(API)이 한다.

    두 가지 표기를 함께 센다: (1) 연속으로 반복된 낱말("VOTX VOTX VOTX")은
    하나당 여러 회로, (2) 한국어 조사가 붙은 낱말("김경민이")은 조사 없이도.
    """
    counts: dict[str, int] = {}
    for token in _TOKEN.findall(text or ""):
        # "VOTX VOTX VOTX"처럼 같은 낱말이 붙으면 각각으로 센다.
        if re.match(r"^[A-Za-z]", token):
            parts = [p for p in token.split(" ") if len(p) >= _MIN_CANDIDATE_LEN]
        else:
            parts = [token]
        for part in parts:
            word = _KO_PARTICLE.sub("", part)
            if len(word) < _MIN_CANDIDATE_LEN:
                continue
            lowered = word.lower()
            if lowered in _EN_STOPWORDS or word in _KO_STOPWORDS:
                continue
            counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [word for word, count in ranked[:limit] if count >= _MIN_COUNT]
