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


# 근거 인용 번호 — 모델이 근거 블록의 "[1] (00:00) ..."을 흉내 내 답에 붙인다.
# 화면에는 남기되 TTS가 "일 번"으로 읽으면 안 되고, 사실 확인에도 방해가 된다.
_CITATION = re.compile(r"\[\s*\d{1,2}\s*\]|\(\s*\d{1,2}:\d{2}\s*\)")


def strip_citations(text: str) -> str:
    """답변에서 근거 인용 번호·시각을 걷어낸다(Issue #37 AC-2).

    ``"[1] 회의는 10시에 시작합니다."`` → ``"회의는 10시에 시작합니다."``
    줄 앞의 번호만 지우고, 문장 속 숫자(``100만 원``)는 건드리지 않는다.
    """
    cleaned = _CITATION.sub("", text or "")
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return "\n".join(line.strip() for line in cleaned.splitlines()).strip()


# 다른 문자권 글자 — 한자·일본어 가나 등. 작은 모델은 한국어 지시에도 중국어
# 어휘(``召开``)를 섞는다. 한국어·라틴·숫자·보통 문장부호·공백만 남기고
# 나머지를 걷어 내, 걷어낸 자리가 문장을 끊지 않게 붙인다(Issue #39 AC-1).
_FOREIGN_SCRIPT = re.compile(
    r"[^\uac00-\ud7a3\u1100-\u11ff\u3131-\u31630-9A-Za-z .,!?()~\-:;/&%$#@+=\[\]<>/^*_|`\"']"
)


def clean_korean(text: str) -> str:
    """답변에서 한자·가나 등 다른 문자권 글자를 걷어낸다(Issue #39 AC-1).

    ``"다음 주 월요일에 召开합니다."`` → ``"다음 주 월요일에 합니다."``
    한국어(가야·거침)·라틴·숫자·보통 문장부호·공백은 그대로 둔다.
    """
    cleaned = _FOREIGN_SCRIPT.sub("", text or "")
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


# 답을 문장으로 나눈다. 마침표·물음표·느낌표는 **뒤에 공백이 있을 때만** 자른다
# (``1.2억``의 소수점에서 자르지 않게). 한중일 문장부호(。！？)는 공백 없이 붙는
# 것이 정상이라 그 자리에서 바로 자른다 — 안 그러면 ``谢谢！내일 봐요.``가 한
# 문장으로 남아 멀쩡한 뒷문장까지 함께 버려진다(Issue #39).
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])")


# 다른 문자권 글자(한자·가나 등) — 문장 안에 섞이면 그 문장을 통째로 뺀다(Issue #39).
_FOREIGN_SCRIPT_ANY = re.compile(
    r"[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\uf900-\ufaff]"
)


def has_foreign_script(text: str) -> bool:
    """한자·가나 등 한국어·라틴이 아닌 문자권 글자가 섞여 있는가."""
    return bool(_FOREIGN_SCRIPT_ANY.search(text or ""))


def drop_unsupported_sentences(answer: str, source: str) -> tuple[str, list[str]]:
    """근거에 없는 수치·이름이 든 **문장을 통째로** 뺀다(Issue #37).

    작은 로컬 모델은 "예산은 얼마로 정했죠?"에 ``100만 원`` 같은 값을 지어
    넣는다. 경고만 붙여 보여 주면 사용자는 그 숫자를 그대로 읽고, 음성으로도
    들린다 — 지어낸 값을 **소리로 말하지 않고 화면에도 남기지 않는** 쪽을 택했다.

    전부 걸러 빈 답이 되면 빈 답과 뺀 말을 돌려준다(답을 지어내지 않는다).
    """
    text = (answer or "").strip()
    if not text:
        return text, []
    # 정제 **이전**의 원문 문장 단위로 나눈다 — 다른 문자권 글자가 섞인 문장은
    # 정제해도 뚫린 문장이 되므로, 그 문장은 통째로 뺀다(Issue #39 AC-1·AC-2).
    sentences = [part.strip() for part in _SENTENCE_SPLIT.split(text) if part.strip()]
    if not sentences:
        sentences = [text]
    kept: list[str] = []
    missing: list[str] = []
    for sentence in sentences:
        if has_foreign_script(sentence):
            mixed = _FOREIGN_SCRIPT_ANY.findall(sentence)
            missing.extend(w for w in mixed if w not in missing)
            continue  # 다른 문자권 글자가 섞인 문장은 정제해도 뚫린다
        cleaned = clean_korean(sentence)
        if not cleaned:
            continue
        offenders = unsupported_terms(cleaned, source)
        if offenders:
            for term in offenders:
                if term not in missing:
                    missing.append(term)
        else:
            kept.append(cleaned)
    if not kept:
        # 모든 문장이 지어낸 값이었다 — 남길 문장이 없으니 답을 비우고, 뺀 말을
        # 돌려준다. 호출자가 "확인되지 않은 말만 있었다"고 표시한다.
        return "", missing
    return " ".join(kept), missing


class SentenceGate:
    """모델 토큰을 받아 **검사한 문장만** 내보낸다(Issue #37).

    토큰을 그대로 화면에 흘리면 지어낸 수치가 이미 보이고 TTS도 그 문장을
    읽는다. 그래서 문장이 끝날 때까지 모은 뒤, 근거에 없는 수치·이름이
    없을 때만 그 문장을 내보낸다. TTS는 어차피 답이 끝난 뒤 문장 단위로
    합성하므로(#32) 첫 소리가 늦어지지 않는다.
    """

    def __init__(self, source: str, *, check_numbers: bool = True) -> None:
        self.source = source or ""
        # 자유 대화 모드는 지어낸 수치 검사를 하지 않는다(Issue #38 AC-5).
        # 그래도 **다른 문자권 글자**가 섞인 문장은 버려야 한다(Issue #39) —
        # 화면에 谢谢！가 그대로 뜨고 TTS가 그것을 읽는 일을 막는다.
        self.check_numbers = bool(check_numbers and source)
        self.buffer = ""
        self.kept: list[str] = []       # 내보낸 문장
        self.dropped: list[str] = []    # 지워진 문장에 든 근거 밖 말

    def feed(self, token: str) -> list[str]:
        """토큰을 넣고, 이번에 내보낼 문장들을 돌려준다."""
        if not token:
            return []
        self.buffer += token
        return self._drain(final=False)

    def flush(self) -> list[str]:
        """남은 조각을 문장 하나로 본다."""
        return self._drain(final=True)

    def _drain(self, *, final: bool) -> list[str]:
        parts = [p for p in _SENTENCE_SPLIT.split(self.buffer)] if self.buffer else []
        if not parts:
            return []
        if final:
            ready, rest = parts, ""
        else:
            ready, rest = parts[:-1], parts[-1]
        emitted: list[str] = []
        for part in ready:
            raw_sentence = part.strip()
            if not raw_sentence:
                continue
            if has_foreign_script(raw_sentence):
                # 다른 문자권 글자가 섞인 문장은 정제해도 뚫린다 — 문장째 뺀다(#39).
                if raw_sentence not in self.dropped:
                    self.dropped.append(raw_sentence)
                continue
            sentence = clean_korean(strip_citations(raw_sentence)).strip()
            if not sentence:
                continue
            offenders = unsupported_terms(sentence, self.source) if self.check_numbers else []
            if offenders:
                for term in offenders:
                    if term not in self.dropped:
                        self.dropped.append(term)
                continue  # 지어낸 값이 든 문장은 화면·음성에 남기지 않는다
            self.kept.append(sentence)
            emitted.append(sentence)
        self.buffer = rest
        return emitted

    def finish(self) -> tuple[str, list[str], list[str]]:
        """최종 답과 (뺀 말, 마지막에 내보낼 문장)을 준다.

        모든 문장이 걸렸으면 답은 빈 문자열이다 — 지어낸 값을 남기지 않는다.
        호출자가 "확인되지 않은 말만 있었다"고 표시하고 음성은 만들지 않는다.
        """
        tail = self.flush() if self.buffer.strip() else []
        return " ".join(self.kept).strip(), list(self.dropped), tail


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


def evidence_block(evidence: list[dict], *, stamps: bool = True) -> str:
    """모델에 넣을 근거 본문 — 번호와 시각을 붙여 인용하기 쉽게 만든다.

    ``stamps=False``면 시각을 붙이지 않는다. 작은 모델은 그 시각 숫자를 답변
    숫자로 베껴 "14시에 시작합니다" 같은 답을 만든다(Issue #37 실측).
    답할 때 시각이 필요 없는 경로(라이브 질문)는 시각을 빼고 부른다.
    """
    lines: list[str] = []
    for number, item in enumerate(evidence, start=1):
        speaker = item.get("speaker_name") or item.get("speaker") or ""
        stamp = f"({_stamp(float(item.get('start') or 0.0))}) " if stamps else ""
        prefix = f"{speaker}: " if speaker else ""
        lines.append(f"[{number}] {stamp}{prefix}{item.get('text', '')}")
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
    answer = strip_citations(_answer_from(raw))
    source = "\n".join(str(item.get("text", "")) for item in evidence)
    # 근거에 없는 수치·이름이 든 문장은 통째로 뺀다 — 지어낸 값을 화면에도
    # 음성에도 남기지 않는다(Issue #37).
    answer, missing = drop_unsupported_sentences(answer, source)
    notes: list[str] = []
    if missing:
        notes.append("근거에서 확인되지 않는 말이 있습니다: " + ", ".join(missing[:5]))
    # 모델이 스스로 "못 찾았다"고 한 답은 답으로 세지 않는다 — 화면이 답과 구분해
    # 보여 줄 수 있도록 상태로 알린다. 근거가 있었으므로 model_called는 참이다.
    could_not = _says_not_found(answer)
    if could_not:
        notes.append("모델이 근거에서 답을 찾지 못했다고 했습니다")
    if not answer.strip():
        status = "unverified"  # 전부 지어낸 값이었다(문장을 모두 뺐다)
    elif could_not:
        status = "not_found"
    else:
        status = "answered"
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
    "drop_unsupported_sentences",
    "clean_korean",
    "has_foreign_script",
    "strip_citations",
]
