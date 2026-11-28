"""전사 세그먼트 — 단어 시각을 발화 단위로 묶는다(Issue #6).

화자 라벨은 문장(발화) 단위로 붙여야 읽힌다. 단어 사이의 긴 침묵을 경계로 삼아
발화를 나누고, 너무 길어지면 최대 길이에서 끊는다.
"""

from __future__ import annotations

# 이보다 긴 침묵은 발화가 바뀐 것으로 본다.
PAUSE_SECONDS = 0.6
# 한 세그먼트가 이보다 길면 끊는다(자막·읽기 단위).
MAX_SEGMENT_SECONDS = 30.0


def build_segments(words: list[dict]) -> list[dict]:
    """단어 목록을 ``{"start", "end", "text", "word_ids"}`` 세그먼트로 묶는다.

    ``word_ids``는 원래 단어 목록에서의 위치다. 나중에 세그먼트를 옮기거나
    라벨을 손볼 때 원문 단어와 맞춰 볼 수 있다.
    """
    segments: list[dict] = []
    current: dict | None = None
    for index, word in enumerate(words):
        start = float(word["start"])
        end = float(word["end"])
        text = str(word["word"])
        if current is None:
            current = {"start": start, "end": end, "text": text, "word_ids": [index]}
            continue
        gap = start - current["end"]
        too_long = end - current["start"] > MAX_SEGMENT_SECONDS
        if gap > PAUSE_SECONDS or too_long:
            segments.append(current)
            current = {"start": start, "end": end, "text": text, "word_ids": [index]}
        else:
            current["end"] = end
            current["text"] = f"{current['text']} {text}"
            current["word_ids"].append(index)
    if current is not None:
        segments.append(current)
    return segments


def segments_as_text(segments: list[dict], labels: dict[str, str] | None = None) -> str:
    """``화자1: 문장`` 형태의 읽기용 텍스트. 라벨 이름이 있으면 그것을 쓴다."""
    labels = labels or {}
    lines = []
    for segment in segments:
        speaker = segment.get("speaker")
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        if speaker:
            lines.append(f"{labels.get(speaker, speaker)}: {text}")
        else:
            lines.append(text)
    return "\n".join(lines)
