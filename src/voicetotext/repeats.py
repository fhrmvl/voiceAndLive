"""반복 환각 걷어내기 — Whisper가 같은 말을 수백 번 되풀이한 출력을 되살린다.

실제로 겪은 일(2026-11-29): 21분짜리 한국어 통화 녹음을 ``tiny`` 모델로 전사했더니
186개 세그먼트 가운데 42개(22%)가 이런 꼴이었다.

    "Cloud Cloud Cloud Cloud Cloud Cloud ..."          ← 445회
    "Microsoft Teams, Microsoft Teams, Microsoft Teams ..."  ← 299회

원인은 셋이 겹친 것이다.

1) ``beam_size=1``(greedy) — 탐색 폭이 좁아 막힌 상태에서 빠져나오지 못한다.
2) ``condition_on_previous_text`` 기본값(True) — 앞 구간이 이상하면 그 이상한
   문맥을 다음 구간이 물려받아 같은 말을 반복한다.
3) 구간마다 붙는 ``hotwords`` — "Microsoft Teams" 같은 힌트가 반복 고리가 되면
   전사문 전체를 그 낱말로 채운다.

**엔진 쪽 설정으로 1·2를 막고**(``engine.py``), 이 모듈은 **이미 만들어진
전사문**에서 반복을 걷어낸다. 색인에 이미 들어간 기록·엔진을 바꿀 수 없는
사용자에게도 도움이 되고, 엔진을 고쳐도 남는 반복의 마지막 그물이 된다.

문장을 "지어내지" 않는다 — 지우거나 한 번으로 줄일 뿐이다.
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("voicetotext.repeats")

# 같은 토큰이 이만큼 연달아 나오면 반복 환각으로 본다. 정상 발화에서 같은 단어를
# 다섯 번 잇달아 말하는 일은 드물고(강조·군말), 여섯 번부터는 기계적 반복이다.
MIN_REPEAT_RUN = 6

# 같은 구(句)가 이만큼 이어지면 반복으로 본다("예 예 예 예"보다 긴 고리).
MIN_PHRASE_RUN = 4

# 문장 하나가 이보다 길면 반복 검사에서 제외한다(정상적인 긴 발화를 지우지 않는다).
# 반복 혈상은 문장 하나를 수천 자로 부풔리므로 위를 넉넉히 둔다.
MAX_SENTENCE_CHARS = 200_000

_TOKEN = re.compile(r"[\w가-힣'’-]+", re.UNICODE)
_SENTENCE_END = re.compile(r"(?<=[.!?。？！])\s+")


def _norm(token: str) -> str:
    """비교용 정규화 — 대소문자·문장부호·끝의 조사부호 차이를 무시한다."""
    return token.strip(".,!?;:·ㆍ…\"'()[]{}").lower()


def collapse_repeats(text: str, *, min_run: int = MIN_REPEAT_RUN) -> tuple[str, int]:
    """같은 토큰이 연달아 나온 고리를 하나로 줄인다.

    토큰 사이에 문장부호(``. ,``)가 있어도 같은 토큰이면 한 고리로 본다 —
    Whisper의 반복은 ``"Cloud. Cloud. Cloud."``처럼 부호를 붙여 나오기 때문이다.

    돌려주는 값은 ``(정리된 글, 지운 토큰 수)``.

    >>> collapse_repeats("회의는 Zoom. Zoom. Zoom. Zoom. Zoom. Zoom. 끝")
    ('회의는 Zoom. 끝', 5)
    """
    if not text or len(text) > MAX_SENTENCE_CHARS:
        return text, 0
    tokens = list(_TOKEN.finditer(text))
    if len(tokens) < min_run:
        return text, 0

    drop: set[int] = set()
    index = 0
    while index < len(tokens):
        key = _norm(tokens[index].group())
        if not key:
            index += 1
            continue
        run_end = index + 1
        while run_end < len(tokens) and _norm(tokens[run_end].group()) == key:
            run_end += 1
        if run_end - index >= min_run:
            # 첫 하나만 남기고 나머지를 지운다.
            drop.update(range(index + 1, run_end))
        index = run_end

    if not drop:
        return text, 0

    pieces: list[str] = []
    cursor = 0
    for position, match in enumerate(tokens):
        if position not in drop:
            continue
        pieces.append(text[cursor : match.start()])
        cursor = match.end()
    pieces.append(text[cursor:])
    cleaned = "".join(pieces)
    # 지운 자리에 문장부호만 남아 " . ." 꼴이 되면 정리한다.
    cleaned = re.sub(r"(?:\s*[.,;·]\s*){2,}", ". ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.!?])", r"\1", cleaned).strip()
    return cleaned, len(drop)


def collapse_phrase_runs(text: str, *, min_run: int = MIN_PHRASE_RUN) -> tuple[str, int]:
    """같은 구(여러 토큰)가 통째로 되풀이되는 고리를 하나로 줄인다.

    ``"감사합니다 감사합니다 감사합니다 감사합니다"`` 같은 두 토큰짜리 고리나,
    ``"그 부분은 그 부분은 그 부분은"`` 꼴을 잡는다. 토큰 하나짜리 고리는
    ``collapse_repeats``가 더 넉넉한 기준(``min_run``)으로 맡는다 — "감사합니다"를
    다섯 번 잇달아 말하는 것은 실제 발화일 수 있어 함부로 지우지 않는다.

    정리하고 보니 남은 고리는 **세 번짜리도 접는다** — 예전에 접힌 자리에서
    꼬리가 남기 때문이다(``clean_repeats``가 반복해 호출한다).
    """
    if not text or len(text) > MAX_SENTENCE_CHARS:
        return text, 0
    words = text.split()
    if len(words) < min_run * 2:
        return text, 0

    out: list[str] = []
    removed = 0
    index = 0
    while index < len(words):
        matched = False
        # 고리 길이 2부터 절반까지 — 한 토큰짜리 고리는 collapse_repeats가 맡는다.
        for span in range(2, min(8, (len(words) - index) // 2) + 1):
            block = [_norm(w) for w in words[index : index + span]]
            if not all(block):
                continue
            repeats = 1
            while (
                index + span * (repeats + 1) <= len(words)
                and [_norm(w) for w in words[index + span * repeats : index + span * (repeats + 1)]]
                == block
            ):
                repeats += 1
            if repeats >= min_run:
                out.extend(words[index : index + span])
                removed += span * (repeats - 1)
                index += span * repeats
                matched = True
                break
        if not matched:
            out.append(words[index])
            index += 1
    if not removed:
        return text, 0
    return " ".join(out), removed


def clean_repeats(text: str) -> tuple[str, dict]:
    """전사문 전체의 반복 환각을 걷어낸다.

    문장 단위로 처리한다 — 반복은 한 구간(문장) 안에서 일어나기 때문이다.
    돌려주는 값은 ``(정리된 글, 요약)``이고 요약에는 지운 토큰 수와 비율이 있다.
    """
    if not text or not text.strip():
        return text, {"removed": 0, "ratio": 0.0}

    sentences = [s for s in _SENTENCE_END.split(text) if s.strip()]
    total_tokens = len(_TOKEN.findall(text))
    removed = 0
    kept: list[str] = []
    for sentence in sentences:
        collapsed = sentence
        for _ in range(4):
            before = collapsed
            collapsed, phrase = collapse_phrase_runs(collapsed, min_run=3)
            collapsed, single = collapse_repeats(collapsed, min_run=3)
            removed += single + phrase
            if collapsed == before:
                break
        if collapsed.strip():
            kept.append(collapsed.strip())

    cleaned = " ".join(kept).strip()
    ratio = removed / total_tokens if total_tokens else 0.0
    if removed:
        log.warning(
            "repetition removed",
            extra={
                "event": "repetition_removed",
                "removed_tokens": removed,
                "total_tokens": total_tokens,
                "ratio": round(ratio, 3),
            },
        )
    return cleaned, {
        "removed": removed,
        "total_tokens": total_tokens,
        "ratio": round(ratio, 3),
    }


def looks_hallucinated(text: str, *, threshold: float = 0.5) -> bool:
    """전사문이 반복으로 뒤덮였는가 — 이 정도면 다시 전사할 값이 있다.

    두 가지 중 하나면 참이다. (1) 같은 토큰이 전체의 일부를 넘게 차지한다.
    (2) 반복 고리에 걸린 토큰이 전체의 절반을 넘는다.
    """
    tokens = [_norm(t) for t in _TOKEN.findall(text or "")]
    tokens = [t for t in tokens if t]
    if len(tokens) < MIN_REPEAT_RUN:
        return False
    counts: dict[str, int] = {}
    for token in tokens:
        counts[token] = counts.get(token, 0) + 1
    top = max(counts.values())
    if top / len(tokens) >= threshold:
        return True
    _, summary = clean_repeats(text)
    return bool(summary.get("total_tokens")) and summary["ratio"] >= threshold
