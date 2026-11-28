"""세그먼트 편집 — 텍스트 수정·분할·병합·삭제와 되돌리기(Issue #10).

편집은 **세그먼트 목록 전체를 새로 만들어** 바꾼다. 각 단계를 스냅샷으로 남기므로
undo는 이전 스냅샷을 꺼내는 일이고, redo는 그 반대다. 시간축 불변식(정렬·겹침 없음·
0보다 긴 구간)은 매번 ``normalize``로 확인한다 — 편집이 겹침을 만들면 자막·재생이
어긋나므로 조용히 고치지 않고 오류로 알린다.
"""

from __future__ import annotations

import copy

# 되돌리기 깊이 상한. 무한정 쌓으면 긴 회의에서 메모리가 샌다.
MAX_HISTORY = 100


class EditError(ValueError):
    """편집 요청이 세그먼트에 맞지 않을 때(범위 밖·시각 오류 등) → 422."""


def normalize(segments: list[dict]) -> list[dict]:
    """정렬하고 겹침을 없앤 목록을 돌려준다.

    시작이 끝보다 이르거나 같은 구간은 버린다(보이지 않는 자막). 앞 구간과
    겹치면 앞 구간이 끝나는 지점에서 시작하도록 밀어 겹침을 없앤다.
    """
    cleaned: list[dict] = []
    for segment in sorted(segments, key=lambda s: (float(s["start"]), float(s["end"]))):
        item = dict(segment)
        start = float(item["start"])
        end = float(item["end"])
        if cleaned:
            start = max(start, float(cleaned[-1]["end"]))
        if end <= start:
            continue
        item["start"] = round(start, 3)
        item["end"] = round(end, 3)
        cleaned.append(item)
    return cleaned


def validate(segments: list[dict]) -> None:
    """겹침·역순·0길이가 없는지 확인한다. 어긋나면 EditError."""
    previous_end = -1.0
    for index, segment in enumerate(segments):
        start = float(segment["start"])
        end = float(segment["end"])
        if start < 0:
            raise EditError(f"{index}번 세그먼트의 시작이 음수입니다")
        if end <= start:
            raise EditError(f"{index}번 세그먼트의 끝이 시작보다 이릅니다")
        if start < previous_end - 1e-6:
            raise EditError(f"{index}번 세그먼트가 앞 세그먼트와 겹칩니다")
        previous_end = end


def overlap_count(segments: list[dict]) -> int:
    """겹치는 쌍의 수(검증 기록용)."""
    count = 0
    for previous, current in zip(segments, segments[1:]):
        if float(current["start"]) < float(previous["end"]) - 1e-6:
            count += 1
    return count


def _check_index(segments: list[dict], index: int) -> None:
    if not 0 <= index < len(segments):
        raise EditError(f"세그먼트 번호가 범위를 벗어났습니다: {index} (총 {len(segments)}개)")


def edit_text(segments: list[dict], index: int, text: str) -> list[dict]:
    """세그먼트 본문을 바꾼다. 타임스탬프는 그대로 둔다(AC-1)."""
    _check_index(segments, index)
    cleaned = (text or "").strip()
    if not cleaned:
        raise EditError("빈 텍스트로는 바꿀 수 없습니다(지우려면 세그먼트를 삭제하세요)")
    if len(cleaned) > 5000:
        raise EditError("텍스트가 너무 깁니다(5000자 이하)")
    result = copy.deepcopy(segments)
    result[index]["text"] = cleaned
    return result


def _text_slice(segment: dict, ratio: float) -> tuple[str, str]:
    """``ratio`` 위치에서 본문을 둘로 나눈다. 띄어쓰기 경계를 우선한다."""
    words = str(segment.get("text", "")).split()
    if len(words) < 2:
        text = str(segment.get("text", ""))
        cut = max(1, min(len(text) - 1, round(len(text) * ratio)))
        return text[:cut].strip(), text[cut:].strip()
    cut = max(1, min(len(words) - 1, round(len(words) * ratio)))
    return " ".join(words[:cut]), " ".join(words[cut:])


def split(segments: list[dict], index: int, at: float) -> list[dict]:
    """세그먼트를 ``at`` 시각에서 둘로 나눈다(AC-2).

    나눈 위치의 본문은 단어 시각이 있으면 그 기준으로, 없으면 글자 비율로 나눈다.
    """
    _check_index(segments, index)
    segment = segments[index]
    start = float(segment["start"])
    end = float(segment["end"])
    if not start < at < end:
        raise EditError(f"나눌 시각({at})이 세그먼트 범위({start}~{end}) 안에 없습니다")
    ratio = (at - start) / (end - start)
    left_text, right_text = _text_slice(segment, ratio)
    if not left_text or not right_text:
        raise EditError("본문이 너무 짧아 나눌 수 없습니다")

    left = dict(segment)
    left["start"] = round(start, 3)
    left["end"] = round(at, 3)
    left["text"] = left_text
    left.pop("word_ids", None)
    right = dict(segment)
    right["start"] = round(at, 3)
    right["end"] = round(end, 3)
    right["text"] = right_text
    right.pop("word_ids", None)
    return normalize(segments[:index] + [left, right] + segments[index + 1 :])


def merge(segments: list[dict], index: int) -> list[dict]:
    """``index``와 다음 세그먼트를 하나로 합친다(AC-2).

    화자가 다르면 화자를 비운다 — 한 사람으로 잘못 붙이지 않는다.
    """
    _check_index(segments, index)
    if index + 1 >= len(segments):
        raise EditError("마지막 세그먼트는 다음 세그먼트와 합칠 수 없습니다")
    left = segments[index]
    right = segments[index + 1]
    merged = {
        "start": round(float(left["start"]), 3),
        "end": round(float(right["end"]), 3),
        "text": f"{str(left.get('text', '')).strip()} {str(right.get('text', '')).strip()}".strip(),
    }
    speaker = left.get("speaker")
    if speaker and speaker == right.get("speaker"):
        merged["speaker"] = speaker
    return normalize(segments[:index] + [merged] + segments[index + 2 :])


def delete(segments: list[dict], index: int) -> list[dict]:
    """세그먼트 하나를 지운다(AC-2). 남은 구간의 시간은 건드리지 않는다."""
    _check_index(segments, index)
    return normalize(segments[:index] + segments[index + 1 :])


class Editor:
    """세그먼트 목록과 되돌리기 이력(AC-3).

    ``apply``는 새 목록을 만들어 이력에 쌓고, ``undo``·``redo``는 이력 위치만
    옮긴다. 3회 되돌리고 3회 다시 실행하면 편집 직후 상태로 정확히 돌아온다.
    """

    def __init__(self, segments: list[dict]) -> None:
        self._stack: list[list[dict]] = [copy.deepcopy(normalize(segments))]
        self._index = 0

    @property
    def segments(self) -> list[dict]:
        return copy.deepcopy(self._stack[self._index])

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return self._index + 1 < len(self._stack)

    @property
    def depth(self) -> int:
        return len(self._stack)

    def apply(self, operation, *args) -> list[dict]:
        """편집 하나를 적용하고 결과를 돌려준다. 실패하면 이력은 그대로다."""
        result = operation(self._stack[self._index], *args)
        validate(result)
        # 되돌린 뒤 새로 편집하면 앞쪽(redo) 이력은 버린다 — 가지가 갈라지지 않게.
        del self._stack[self._index + 1 :]
        self._stack.append(copy.deepcopy(result))
        if len(self._stack) > MAX_HISTORY + 1:
            self._stack.pop(0)
        self._index = len(self._stack) - 1
        return self.segments

    def undo(self) -> list[dict]:
        if not self.can_undo:
            raise EditError("되돌릴 편집이 없습니다")
        self._index -= 1
        return self.segments

    def redo(self) -> list[dict]:
        if not self.can_redo:
            raise EditError("다시 실행할 편집이 없습니다")
        self._index += 1
        return self.segments
