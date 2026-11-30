"""발화 약한 고유명사 구제(Issue #26).

사전 낱말이 발화에서 약하면 small이 여전히 엉뚱한 표기로 쓴다(#21 실측:
21분 통화에서 3명 모두 미출현). 후보를 **단어 단위**에서 찾아 그 짧은 창만
힌트로 재전사하고, 원 표기가 나오면 그 창만 붙여 넣는다. 전체를 재전사하지
않으므로 전사 시간 대가는 창 수만큼이다.

탐지 기준:
- 편집거리가 긴 쪽 길이의 ``RESCUE_MAX_RATIO`` 배 이하인 단어.
- 표기가 이미 (어떤) 등록 낱말이면 후보가 아니다 — "김수윤"이 등록돼
  있으면 "김수윤"은 정답이지 "김경민"의 오인식이 아니다(조사형 포함).
- 창 안에서 원 표기가 나오면 붙이고, 안 나오면 기존 출력을 유지한다.
  그래서 수위가 느슨해도 결과는 깨지지 않는다(착오 = 재전사 1회만 손실).
"""

from __future__ import annotations

# 창을 만들지 않는 편집거리 비율 상한(긴 쪽 기준).
# 0.75 — 실측 오인식 "경민터트"↔"김경민"(d=3, 3/4=0.75)까지 잡는다.
# 오인식인지 불확실하면 창을 만들어 재전사로 확인하는 쪽(착오 비용은
# 재전사 1회, 원 표기가 안 나오면 붙이지 않으므로 결과에 해가 없다).
RESCUE_MAX_RATIO = 0.75
# 한 창에 담을 단어 수(후보 포함 앞뒤 1개) — 재전사 대가를 한정한다.
WINDOW_WORDS = 3


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def is_candidate(word: str, hotword: str) -> bool:
    """단어가 등록 낱말의 오인식 후보인가(수위 판정).

    편집거리가 긴 쪽 길이의 ``RESCUE_MAX_RATIO`` 배 이하여야 한다.
    "경민터트"↔"김경민": d=3, 3/4=0.75 → 후보.
    "수윤의"↔"김수윤": d=1, 1/3=0.33 → 후보.
    "점심"↔"김경민": d=3, 3/3=1.0 → 아님.

    "김수윤"↔"김경민"(같은 길이의 다른 이름, d=2, 0.67)도 수위로는 후보인데
    — 그 분리는 ``find_rescue_windows``에서 "등록 낱말 자체는 후보가 아니다"
    로 처리한다(그 표기는 이미 정답이므로).
    """
    word = word.strip()
    if not word or word == hotword or hotword in word:
        return False
    distance = _edit_distance(word, hotword)
    return distance / max(len(word), len(hotword)) <= RESCUE_MAX_RATIO


def find_rescue_windows(words: list[dict], hotwords: list[str], max_windows: int = 6) -> list[dict]:
    """오인식 후보가 있는 짧은 창(앞뒤 1개 단어 포함)을 찾는다.

    창은 후보를 포함하는 3개 단어(시각순 인덱스)이고, 겹치는 창은 첫 번째만
    남긴다. 이미 원 표기로 나온 창은 만들지 않는다. ``max_windows`` 개로 한정
    해서 재전사 대가를 고정한다.
    """
    if not words or not hotwords:
        return []
    # 이 표기가 이미 (어떤) 등록 낱말이면 정답이다 — 오인식이 아니다.
    # 조사형("김수윤이")도 포함으로 판정한다.
    def is_registered_form(word: str) -> bool:
        return any(hw in word for hw in hotwords)

    found: list[dict] = []
    count = len(words)
    for index, item in enumerate(words):
        text = item.get("word") or ""
        if is_registered_form(text):
            continue
        for hotword in hotwords:
            if not is_candidate(text, hotword):
                continue
            start = max(0, index - 1)
            end = min(count - 1, index + 1)
            window_text = " ".join(w.get("word", "") for w in words[start : end + 1])
            if hotword in window_text:
                # 창 안에 이미 원 표기가 있다 — 구제할 것이 없다.
                continue
            found.append(
                {
                    "start": start,
                    "end": end,
                    "hotword": hotword,
                    "start_time": words[start]["start"],
                    "end_time": words[end]["end"],
                }
            )
            break
    merged: list[dict] = []
    for window in sorted(found, key=lambda w: w["start"]):
        if merged and window["start"] <= merged[-1]["end"]:
            continue
        merged.append(window)
        if len(merged) >= max_windows:
            break
    return merged
