"""전사 기록에 자연어로 질문하고 근거 문장과 함께 답한다(Issue #17).

요약(#13)은 회의 전체를 5문장으로 줄이므로 "예산은 얼마로 정했지?" 같은 개별 질문에
답하지 못한다. 검색(#12)은 문장을 찾아 주지만, 그 문장을 읽고 답을 판단하는 일은
사람 몫이었다. 이 모듈은 그 둘을 잇는다.

**모델보다 검색이 먼저다.** 전사문 전체를 모델에 넣지 않는다(긴 회의는 컨텍스트를
넘고, 무료 로컬 모델은 길수록 형식을 잃는다). 질문에서 핵심 낱말을 뽑아 보관함
색인(FTS5)으로 관련 세그먼트를 고르고, **그 근거만** 모델에 준다.

**근거가 없으면 모델을 부르지 않는다**(AC-5). 부르면 그럴듯한 추측이 나오고,
사용자는 그것이 회의에 없던 말인지 알 수 없다. 답을 만들 수 없으면 그렇게 말한다.

**답이 근거에 없는지도 코드가 검사한다**(AC-3). #13의 인용 검사를 그대로 쓴다 —
답에 나온 숫자·영문 이름·인용부호 안의 말이 근거 문장에 없으면 `unsupported`로
표시해, 사용자가 모델의 추측과 회의에서 확인된 사실을 구분할 수 있게 한다.

외부로는 아무것도 보내지 않는다. 모델 주소가 이 컴퓨터가 아니면 요청 전에 거절한다
(#13의 ``check_local_url`` 재사용, AC-4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .summarize import (
    SummaryError,
    build_summarizer,
    parse_json_response,
    unsupported_terms,
)

# 한 번에 모델에 주는 근거 문장 수 상한. 늘리면 작은 모델이 근거를 섞어 쓴다.
DEFAULT_EVIDENCE_LIMIT = 5

SYSTEM = (
    "당신은 전사 기록에 답하는 도우미다. 주어진 근거 문장에 적힌 내용만 쓴다. "
    "근거에 없는 내용은 넣지 않고, 모르면 모른다고 쓴다. 다른 말 없이 JSON 하나만 출력한다."
)

ASK_PROMPT = """다음 근거만 보고 질문에 답한다. 키는 정확하게 answer 하나다.
answer(질문에 대한 답. 근거에 없으면 "근거에서 찾지 못했습니다"라고 쓴다)
모든 값은 한국어로 쓴다. 근거에 없는 숫자·이름·날짜는 넣지 않는다.

근거:
{evidence}

질문: {question}"""

# 답이 근거에서 찾지 못했다고 말할 때 쓰는 표식 — 이런 답은 사실로 세지 않는다.
# 공백을 지운 답과 비교하므로 표식에도 공백을 넣지 않는다(``_says_not_found``).
_NOT_FOUND_MARKERS = ("찾지못했", "찾을수없", "모르겠", "언급이없", "확인할수없")

_WORD = re.compile(r"[0-9A-Za-z]+|[가-힣]+")

# 질문 자체를 이루는 말·어미 — 근거를 고르는 낱말이 아니다.
_QUESTION_WORDS = {
    "the", "a", "an", "is", "are", "was", "were", "what", "who", "when", "where",
    "how", "why", "which", "did", "does", "do", "we", "our", "i", "you",
    "use", "used", "using", "say", "said", "tell", "happen", "happened", "there",
    "얼마", "몇", "무엇", "뭐", "누가", "누구", "언제", "어디", "어떻게", "어떤", "왜",
    "알려줘", "알려", "말해줘", "말해", "정리해줘", "정리", "요약", "내용", "관련",
    "대해", "대한", "대해서", "해줘", "했지", "했어", "인가", "일까", "있어", "있나",
}

# 한국어 어미 — 조사와 함께 떼어 낸다("정했지" → "정했", "하기로" → "하기").
_ENDING = re.compile(r"(?:었|았|였|겠|했|된|됐|할|던|게|지|까|죠|요|음|다|기|어|아|야)$")

# 용언 어간 — 색인은 명사 어미를 많이 쓰고 이런 말은 근거를 고르는 데 도움이 안 된다.
_VERB_ENDING = re.compile(r"(?:했|됐|었|았|겠|였|땠|하|되)$")


def _stem(word: str) -> str:
    """조사·어미를 두어 번 떼어 낸 어간("언제까지야" → "언제", "예산은" → "예산")."""
    stem = word
    for _ in range(3):
        stripped = _ENDING.sub("", _SUFFIX.sub("", stem))
        if stripped == stem or len(stripped) < 2:
            break
        stem = stripped
    return stem

# 한국어 조사·어미 — 낱말 끝에서 떼어 검색어를 만든다("예산은" → "예산").
_SUFFIX = re.compile(
    r"(?:은|는|이|가|을|를|의|에|에서|에게|한테|으로|로|와|과|도|만|까지|부터|보다|처럼|"
    r"라고|이라고|이나|나|에는|에서는|에도|라도|이라도)+$"
)


class AskError(RuntimeError):
    """질문에 답할 수 없을 때(모델 없음·응답 형식 오류·근거 없음)."""


def keywords(question: str) -> list[str]:
    """질문에서 근거를 고를 낱말을 뽑는다.

    한국어는 조사를 떼고 **첫 음절 두 개**(bigram)를 검색어로 쓴다. 색인도 음절
    bigram이므로(``search.tokenize``) ``예산``은 ``예산은``·``예산을``을 모두 찾는다.
    조사를 떼지 않고 ``예산은``으로 찾으면 bigram AND가 ``예산``·``산은``이 되어
    ``예산을``(``예산``·``산을``)을 놓친다.
    """
    found: list[str] = []
    for word in _WORD.findall(question or ""):
        lowered = word.lower()
        if lowered in _QUESTION_WORDS:
            continue
        if lowered.isdigit():
            continue
        if all("\uac00" <= ch <= "\ud7a3" for ch in word):
            stem = _stem(word)
            if _VERB_ENDING.search(stem):
                continue  # "정했", "하기", "어땠" — 용언은 근거를 고르는 낱말이 아니다
            if len(stem) < 2:
                if len(word) >= 2:
                    stem = word  # 조사를 떼면 한 글자만 남는 낱말(``회의``)은 그대로 쓴다
                else:
                    continue
            if stem in _QUESTION_WORDS or stem.lower() in _QUESTION_WORDS:
                continue
            search = stem[:2]
        else:
            if len(lowered) < 2:
                continue
            search = lowered
        if search not in found:
            found.append(search)
    return found


# 질문이 값(숫자·시각)을 묻는가 — 그런 질문에는 숫자가 든 문장을 앞에 둔다.
_VALUE_QUESTION = re.compile(r"얼마|몇|언제|날짜|시각|비용|금액|가격|주기|분간|총액")


def _wants_value(question: str) -> bool:
    return bool(_VALUE_QUESTION.search(question or ""))


def _score(text: str, terms: list[str], wants_value: bool) -> tuple[int, int]:
    """근거 점수 ``(겹친 낱말 수, 값이 든 문장인가)``. 둘 다 클수록 좋다."""
    flat = re.sub(r"\s", "", text).lower()
    hits = sum(1 for term in terms if term in flat)
    has_value = 1 if (wants_value and re.search(r"\d", flat)) else 0
    return hits, has_value


def _speaker_name(segment: dict, labels: dict[str, str] | None) -> str:
    speaker = segment.get("speaker") or ""
    if not speaker:
        return ""
    return (labels or {}).get(speaker, speaker)


def rank_segments(
    question: str,
    segments: list[dict],
    *,
    limit: int = DEFAULT_EVIDENCE_LIMIT,
    recording_id: str = "",
    filename: str = "",
    labels: dict[str, str] | None = None,
) -> list[dict]:
    """한 기록의 세그먼트 중 질문과 겹치는 것을 골라 근거로 만든다(AC-2).

    세그먼트를 이미 알고 있을 때(기록 하나를 지정한 질문) 색인을 거치지 않고
    직접 점수를 매긴다 — 편집본(#10)도 그대로 반영된다.
    """
    terms = keywords(question)
    if not terms:
        return []
    wants_value = _wants_value(question)
    scored: list[tuple[int, int, int, dict]] = []
    for position, segment in enumerate(segments):
        text = str(segment.get("text", "") or "")
        if not text.strip():
            continue
        hits, has_value = _score(text, terms, wants_value)
        if not hits:
            continue
        # 낱말이 많이 겹칠수록, 값 질문이면 숫자가 든 문장을 앞에 둔다.
        scored.append((-hits, -has_value, position, segment))
    scored.sort(key=lambda item: item[:3])
    picked = []
    for _hits, _has_value, position, segment in scored[:limit]:
        picked.append(
            {
                "recording_id": recording_id,
                "filename": filename,
                "index": position,
                "start": float(segment.get("start") or 0.0),
                "end": float(segment.get("end") or 0.0),
                "speaker": segment.get("speaker") or "",
                "speaker_name": _speaker_name(segment, labels),
                "text": str(segment.get("text", "") or ""),
            }
        )
    return picked


def find_evidence(
    index,
    question: str,
    *,
    recording_id: str | None = None,
    limit: int = DEFAULT_EVIDENCE_LIMIT,
) -> list[dict]:
    """보관함 색인에서 질문에 답할 근거 세그먼트를 고른다(AC-2).

    낱말마다 FTS5로 찾아 합친다 — 질문 전체를 한 번에 넣으면 모든 bigram이 AND로
    묶여 자연스러운 문장형 질문에서는 아무것도 찾지 못한다.
    """
    terms = keywords(question)
    if not terms:
        return []
    wants_value = _wants_value(question)
    merged: dict[tuple[str, int], dict] = {}
    counts: dict[tuple[str, int], int] = {}
    values: dict[tuple[str, int], int] = {}
    for term in terms:
        for hit in index.search(term, limit=max(limit * 4, 12), recording_id=recording_id):
            key = (hit.recording_id, hit.seg_index)
            counts[key] = counts.get(key, 0) + 1
            if key not in merged:
                merged[key] = hit.as_dict()
                values[key] = _score(hit.text, terms, wants_value)[1]
    if not merged:
        return []
    ordered = sorted(
        merged.items(),
        key=lambda item: (-counts[item[0]], -values[item[0]], item[0][1]),
    )
    evidence = []
    for (recording, seg_index), hit in ordered[:limit]:
        evidence.append(
            {
                "recording_id": recording,
                "filename": hit.get("filename") or "",
                "index": seg_index,
                "start": float(hit.get("start") or 0.0),
                "end": float(hit.get("end") or 0.0),
                "speaker": hit.get("speaker") or "",
                "speaker_name": hit.get("speaker") or "",
                "text": hit.get("text") or "",
                "highlights": hit.get("highlights") or [],
            }
        )
    return evidence


def evidence_block(evidence: list[dict]) -> str:
    """모델에 넣을 근거 본문 — 번호와 시각을 붙여 인용하기 쉽게 만든다."""
    lines: list[str] = []
    for number, item in enumerate(evidence, start=1):
        speaker = item.get("speaker_name") or item.get("speaker") or ""
        stamp = _stamp(float(item.get("start") or 0.0))
        prefix = f"{speaker}: " if speaker else ""
        lines.append(f"[{number}] ({stamp}) {prefix}{item.get('text', '')}")
    return "\n".join(lines)


def _stamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60:02d}:{total % 60:02d}"


@dataclass
class Answer:
    """질문 하나의 답과 근거."""

    question: str
    answer: str = ""
    status: str = "answered"
    evidence: list[dict] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    model: str = ""
    backend: str = ""
    model_called: bool = False
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "question": self.question,
            "answer": self.answer,
            "status": self.status,
            "evidence": [dict(item) for item in self.evidence],
            "unsupported": list(self.unsupported),
            "model": self.model,
            "backend": self.backend,
            "model_called": self.model_called,
            "notes": list(self.notes),
        }


def build_asker(settings, *, asker=None):
    """설정으로 답변 모델을 고른다. 요약기와 같은 로컬 경로를 쓴다(#13).

    ``VT_ASK_MODEL``이 있으면 그것을, 없으면 요약 모델을 쓴다.
    """
    if asker is not None:
        return asker
    name = (getattr(settings, "summarizer", "") or "").strip().lower()
    if name in {"", "none", "off"}:
        raise AskError("답변 모델이 꺼져 있습니다(VT_SUMMARIZER)")
    model = (getattr(settings, "ask_model", "") or "").strip()
    try:
        if not model:
            return build_summarizer(settings)
        # 모델 이름만 바꾼 사본으로 만든다 — 주소·백엔드 검사는 그대로다.
        from dataclasses import replace

        return build_summarizer(replace(settings, summarize_model=model))
    except SummaryError as exc:
        # 주소가 로컬이 아니면 여기서 멈춘다 — 요청을 보내기 전이다(AC-4).
        raise AskError(str(exc)) from exc


def ask_question(
    question: str,
    evidence: list[dict],
    *,
    asker,
    limit: int = DEFAULT_EVIDENCE_LIMIT,
) -> Answer:
    """근거만 보고 답한다. 근거가 없으면 **모델을 부르지 않는다**(AC-5)."""
    question = (question or "").strip()
    if not question:
        raise AskError("질문이 비어 있습니다")
    evidence = evidence[: max(1, int(limit))]
    if not evidence:
        return Answer(
            question=question,
            answer="근거에서 찾지 못했습니다.",
            status="not_found",
            model_called=False,
            notes=["질문한 낱말이 기록에 없어 모델을 부르지 않았습니다"],
        )

    prompt = ASK_PROMPT.format(evidence=evidence_block(evidence), question=question)
    raw = asker.generate(SYSTEM, prompt)
    answer = _answer_from(raw)
    source = "\n".join(str(item.get("text", "")) for item in evidence)
    missing = unsupported_terms(answer, source)
    notes: list[str] = []
    if missing:
        notes.append("근거에서 확인되지 않는 말이 있습니다: " + ", ".join(missing[:5]))
    could_not = _says_not_found(answer)
    if could_not:
        notes.append("모델이 근거에서 답을 찾지 못했다고 했습니다")
    # 모델이 스스로 "못 찾았다"고 한 답은 답으로 세지 않는다 — 화면이 답과 구분해
    # 보여 줄 수 있도록 상태로 알린다. 근거가 있었으므로 model_called는 참이다.
    status = "not_found" if (could_not or not answer.strip()) else "answered"
    return Answer(
        question=question,
        answer=answer,
        status=status,
        evidence=evidence,
        unsupported=missing,
        model=getattr(asker, "model", ""),
        backend=getattr(asker, "name", ""),
        model_called=True,
        notes=notes,
    )


def _answer_from(raw: str) -> str:
    """모델 응답에서 답을 꺼낸다. JSON이면 ``answer``를, 아니면 글 그대로를 쓴다.

    작은 모델은 형식을 잃고 답만 쏟아 내기도 한다. 그 답을 버리고 오류를 내면
    사용자는 쓸 만한 답을 잃는다 — 형식 이탈은 답의 내용을 망치지 않는다.
    """
    text = (raw or "").strip()
    if not text:
        raise AskError("모델이 빈 응답을 주었습니다")
    try:
        data = parse_json_response(text)
    except SummaryError:
        return text
    for key in ("answer", "답변", "답", "text"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return text


def _says_not_found(answer: str) -> bool:
    flat = re.sub(r"\s", "", answer or "")
    return any(marker in flat for marker in _NOT_FOUND_MARKERS)


__all__ = [
    "Answer",
    "AskError",
    "DEFAULT_EVIDENCE_LIMIT",
    "ask_question",
    "build_asker",
    "evidence_block",
    "find_evidence",
    "keywords",
    "rank_segments",
]
