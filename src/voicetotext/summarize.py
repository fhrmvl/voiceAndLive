"""전사문 요약과 메타정보 — 로컬 소형 언어모델만 쓴다(Issue #13).

유료 API를 부르지 않는다(무료 제약). 두 경로 모두 **내 컴퓨터 안에서** 돈다.

- ``ollama``(기본): ``ollama serve``가 띄운 로컬 서버(127.0.0.1:11434)에 HTTP로 묻는다.
  오픈 가중치 모델(qwen2.5 등)을 쓰고 키가 필요 없다.
- ``llamacpp``: 직접 띄운 llama.cpp 서버의 OpenAI 호환 ``/v1/chat/completions``.

**응답은 JSON으로 받는다.** 처음에는 ``요약: ...`` 같은 접두어 형식을 썼는데,
작은 모델이 프롬프트의 괄호 설명(``(전체를 5문장 이내로)``)을 값으로 그대로 베꼈다.
JSON 스키마를 주면 형식 준수율이 확실히 올라가고, 값에 설명문이 섞이지 않는다.

**요약이 원문에 없는 것을 만들지 않게 하는 장치**는 모델에게 부탁하는 데 그치지 않는다.

1. 인용 검사 — 요약문에 나온 고유명사(숫자·영문 대문자 낱말·인용부호 안의 말·직함이
   붙은 이름)가 원문에 없으면 그 **문장을 요약에서 뺀다**(AC-1).
2. 근거 붙이기 — 할 일의 근거 문장은 모델에게 받지 않고 **원문 세그먼트에서 골라**
   붙인다. 모델에게 "근거를 인용하라"고 하면 지어내기 쉽다(프로토타입에서 실제로
   ``근거: 전사문의 문장을 그대로 인용`` 같은 지시문을 그대로 베꼈다).

긴 전사문은 나눠 요약한 뒤 합친다(map-reduce). 60분 분량도 한 번에 넣지 않는다(AC-3).
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

# 요약문 문장 수 상한(AC-1) — 30분 회의도 5문장 안에 들어와야 한다.
MAX_SENTENCES = 5
# 한 번에 모델에 넣는 전사문 길이(글자). 넘으면 나눠 요약한다.
#
# 6000자로 줘 봤더니 1.5B 모델이 스키마를 잃고 ``{"meeting": {...}}`` 같은 딴 JSON을
# 내놓았다(검증에서 실제 발생). 2500자에서 안정적으로 형식을 지킨다.
DEFAULT_CHUNK_CHARS = 2500
# 모델이 한 응답에서 쓸 토큰 상한. 너무 크면 작은 모델이 형식을 놓친다.
DEFAULT_MAX_TOKENS = 700

# 로컬 주소만 허용한다 — 이 검사가 오프라인 보장(AC-4)의 마지막 그물이다.
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

class SummaryError(RuntimeError):
    """요약을 만들 수 없을 때(모델·서버 없음, 응답 형식 오류)."""


def check_local_url(url: str) -> str:
    """요약 서버 주소가 이 컴퓨터를 가리키는지 확인한다(AC-4).

    원격 주소를 그대로 두면 전사문이 밖으로 나가고, 그 순간 무료·로컬 제약이 깨진다.
    """
    raw = (url or "").strip()
    if not raw:
        raise SummaryError("요약 서버 주소가 비어 있습니다(VT_SUMMARIZE_URL)")
    host = (urlparse(raw).hostname or "").strip().lower()
    if host not in _LOCAL_HOSTS:
        raise SummaryError(
            f"요약 서버는 이 컴퓨터 주소여야 합니다: {raw} — 전사문을 외부로 보내지 않습니다"
        )
    return raw.rstrip("/")


# --- 프롬프트 -------------------------------------------------------------

SYSTEM = (
    "당신은 회의록 요약기다. 전사문에 적힌 내용만 쓴다. "
    "다른 말 없이 JSON 하나만 출력한다."
)

_FIELDS = """summary(회의 전체를 5문장 이내 문단), topics(핵심 낱말 배열),
decisions(확정된 결정 배열), todos(하기로 한 일 배열), sentiment(분위기 한 낱말)"""

# 모든 값을 한국어로 쓰라고 하지 않으면 영어로 답한다(프로토타입에서 확인).
_KOREAN = "모든 값은 한국어로 쓴다."
_NO_FABRICATION = "전사문에 없는 내용은 넣지 않는다."

SINGLE_PROMPT = f"""전사문을 요약해 다음 키를 가진 JSON으로 답한다. 키는 정확하게 summary, topics, decisions, todos, sentiment 다섯 개다.
{_FIELDS}.
{_KOREAN} {_NO_FABRICATION} 결정이나 할 일이 없으면 빈 배열로 둔다.

전사문:
{{text}}"""

MAP_PROMPT = f"""전사문의 일부를 요약해 다음 키를 가진 JSON으로 답한다. 키는 정확하게 summary, topics, decisions, todos 네 개다.
summary(이 구간의 핵심을 2문장 이내로), topics(핵심 낱말 배열),
decisions(확정된 결정 배열), todos(하기로 한 일 배열).
{_KOREAN} {_NO_FABRICATION} 없으면 빈 배열로 둔다.

전사문:
{{text}}"""

# 구간을 합치는 일은 모델에게 맡기지 않는다(아래 _merge_partials).
# 1.5B급 모델은 합치기 단계에서 형식을 놓쳐 주제 낱말만 늘어놓거나 중국어를 섞었다
# (검증에서 실제로 발생). 구간 요약을 코드로 합치면 그런 이탈이 생길 수 없다.


# --- 응답 해석 ------------------------------------------------------------


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip(" -·,。")


# ``예산을 늘리고, 보고서를 쓴다``처럼 쉼표가 **절**을 잇는 경우(목록 구분이 아니다).
_CLAUSE_COMMA = re.compile(r"(?:고|며|서|나|지만|이며|하고),\s")


def _as_list(value) -> list[str]:
    """모델이 배열 대신 문자열·쉼표 목록을 줘도 받아 준다.

    쉼표로 나누는 것은 **문장이 아닌** 조각만이다 — 결정·할 일 문장 안의 쉼표
    (``예산을 늘리고, 보고서를 쓴다``)를 갈라 버리면 뜻이 끊긴다.
    """
    if value is None:
        return []
    if isinstance(value, str):
        items: list[str] = []
        for piece in re.split(r"[\n;]", value):
            piece = piece.strip()
            if not piece:
                continue
            # 문장부호로 끝나는 문장이나 긴 서술은 쉼표로 가르지 않는다.
            if _looks_like_sentence(piece) or len(piece) > 60 or _CLAUSE_COMMA.search(piece):
                items.append(_clean(piece))
                continue
            items.extend(_clean(part) for part in re.split(r"[,、·]", piece))
        return [item for item in items if item]
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            if isinstance(item, dict):
                # {"text": ...} 형태로 감싸 오는 경우.
                item = item.get("text") or item.get("t") or item.get("task") or ""
            text = _clean(str(item))
            if text:
                out.append(text)
        return out
    return [_clean(str(value))] if str(value).strip() else []


def parse_json_response(raw: str) -> dict:
    """모델 응답에서 JSON을 꺼낸다(앞뒤 설명·코드펜스가 붙어도 찾아낸다)."""
    text = (raw or "").strip()
    if not text:
        raise SummaryError("요약 모델이 빈 응답을 주었습니다")
    fenced = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    raise SummaryError(f"요약 모델 응답을 JSON으로 읽지 못했습니다: {text[:120]}")


def has_expected_schema(data: dict) -> bool:
    """우리가 부탁한 키가 있는 응답인지(스키마 이탈 감지).

    작은 모델은 입력이 길면 ``{"meeting": {"1": {"topic": ...}}}`` 처럼 **다른 구조**를
    만들어 낸다. JSON이라는 것만으로 맞다고 보면 그 응답을 요약으로 채택하게 된다.
    """
    return any(key in data for key in ("summary", "topics", "decisions", "todos"))


def normalize_summary(data: dict) -> dict:
    """JSON 응답을 우리 필드로 정리한다. 빠진 키는 빈 값으로 둔다.

    작은 모델은 ``summary`` 자리에 주제 낱말 목록(``집행률, 장비 구매, 보안 교육``)을
    넣기도 한다. 문장부호가 없는 짧은 목록은 요약이 아니므로 topics로 옮기고
    summary를 비운다 — 부르는 쪽이 원문에서 발췌 요약을 만들 수 있게.
    """
    summary = _clean(str(data.get("summary") or ""))
    topics = _as_list(data.get("topics"))[:5]
    decisions = _as_list(data.get("decisions"))
    todos = _as_list(data.get("todos"))
    sentiment = _clean(str(data.get("sentiment") or ""))[:40]
    if summary and not _looks_like_sentence(summary):
        moved = [item for item in _as_list(summary) if item not in topics]
        topics = (topics + moved)[:5]
        summary = ""
    return {
        "summary": summary,
        "topics": topics,
        "decisions": decisions,
        "todos": todos,
        "sentiment": sentiment,
    }


def _looks_like_sentence(text: str) -> bool:
    """요약문인지(문장인지) 판단한다 — 낱말 목록과 문단을 가른다."""
    body = (text or "").strip()
    if not body:
        return False
    if re.search(r"[.!?。？！]", body):
        return True
    # 문장부호가 없어도 서술어가 붙은 긴 문단은 요약문으로 본다.
    return len(body) >= 80 and len(body.split()) >= 12


# --- 문장 다루기 ----------------------------------------------------------


def split_sentences(text: str) -> list[str]:
    """문장으로 나눈다(한국어·영어 마침표·물음표·느낌표)."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?。？！])\s+", cleaned)
    merged: list[str] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        # 마침표 뒤에 공백이 없어 붙은 조각을 문장으로 오해하지 않게, 너무 짧으면 잇는다.
        if merged and len(part) < 8 and not part.endswith((".", "!", "?", "。", "！", "？")):
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


# ``할 일``로 볼 수 있는 말 — 앞으로 해야 하는 일을 가리키는 꼬리표.
# 모델은 회의를 여는 말(``예산 심의 회의 시작``)까지 할 일로 올리기도 한다.
_ACTION = re.compile(
    r"(?:하기|하기로|하도록|해야|해\s*주|제출|작성|확인|마무리|전달|공유|정리|처리|"
    r"진행|신청|점검|준비|검토|보고|수정|보완|반영|배포|테스트|교육|이수|백업|"
    r"받기|보내|올리|남기|챙기|챙겨|완료|시작하기)"
)


def is_actionable(item: str) -> bool:
    """``할 일`` 자리에 어울리는 문구인가(AC-2: 할 일은 배열로, 결정과 섮이지 않게)."""
    return bool(_ACTION.search(item or ""))


# ``결정``은 "~하기로 했다"처럼 판단·합의를 드러내는 말이 있어야 한다.
# 주제 낱말만 늘어놓은 항목(``지평률``·``예산 결정``)은 결정이 아니다.
_DECISION = re.compile(
    r"(?:결정|합의|승인|확정|하기로|하도록|채택|보류|거부|반려|지시|요청|권고|제안|"
    r"로\s*한다|로\s*했습니다|기로\s*(?:했|한|함))"
)


def is_decision(item: str) -> bool:
    """``결정`` 자리에 어울리는 문구인가.

    낱말 두어 개짜리 짧은 구(``예산 결정``·``증액 결정``)는 내용이 없어 결정으로 보지
    않는다 — 주제 목록과 구분되지 않는다.
    """
    text = item or ""
    if len(re.sub(r"[\s.,!?\u00b7]", "", text)) <= 4:
        return False
    return bool(_DECISION.search(text))


def limit_sentences(text: str, limit: int = MAX_SENTENCES) -> str:
    """요약문을 ``limit`` 문장 이내로 줄인다(AC-1)."""
    sentences = split_sentences(text)
    if len(sentences) <= limit:
        return " ".join(sentences)
    return " ".join(sentences[:limit])


# 모델이 **지시문을 그대로 옮긴** 문장. 1.5B 모델에서 실제로 나왔다:
# "전사문은 회의록의 요약을 위해 5문장 이내로 요약했습니다."
_ECHO = re.compile(
    r"(?:요약(?:을|해|해서|하|된|한)?\s*(?:위해|위한|하라는|해\s*달라는)|"
    r"\d+\s*문장\s*(?:이내|이하)로|문장으로\s*요약|JSON\s*(?:형식|으로|키)|"
    r"전사문은\s*(?:다음|아래)|주어진\s*전사문)"
)


def clean_summary(text: str) -> str:
    """요약문에서 지시문 메아리·같은 문장 반복을 덜어 낸다.

    지시문을 그대로 옮긴 문장은 요약이 아니라 소음이고, 같은 문장이 두 번 들어가면
    남은 다섯 문장 중 하나를 의미 없이 잡아먹는다. 둘 다 빈 결과를 만들지는 않는다.
    """
    kept: list[str] = []
    seen: set[str] = set()
    for sentence in split_sentences(text):
        key = re.sub(r"[\s.,!?。？！]", "", sentence)
        if not key or key in seen:
            continue
        if _ECHO.search(sentence):
            continue
        seen.add(key)
        kept.append(sentence)
    if kept:
        return " ".join(kept)
    # 전부 걸렸다면 원문을 그대로 둔다(요약이 사라지는 것이 더 나쁘다).
    return " ".join(split_sentences(text))


# --- 인용 검사 ------------------------------------------------------------

# 직함이 붙은 이름은 고유명사로 본다(한국어는 대소문자가 없어 이 표지가 필요하다).
# ``님``은 직함에 붙는 꼬리표라 따로 두지 않는다 — 넣으면 ``부장님``의 ``부장``을 이름으로 잡는다.
_TITLE = re.compile(
    r"([가-힣]{1,3}\s*(?:대리|과장|차장|부장|팀장|실장|사장|이사|박사|교수|선생|주무관))"
)
_LATIN_NAME = re.compile(r"\b[A-Z][A-Za-z0-9]{1,}\b")
_NUMBER = re.compile(
    r"\d+(?:[.,]\d+)*\s*(?:%|퍼센트|개월|시간|분|개|건|명|원|일|주|년|월|배|초)?"
)
_QUOTED = re.compile(r"[\"'“”‘’「」『』]([^\"'“”‘’「」『』]{2,30})[\"'“”‘’「」『』]")
# 흔한 영어 기능어·모델이 습관적으로 쓰는 낱말은 고유명사가 아니다.
_STOPWORDS = {"the", "a", "an", "i", "json", "ok", "none", "n/a"}


def proper_nouns(text: str) -> list[str]:
    """요약문에서 검사할 고유명사 후보를 뽑는다.

    숫자·영문 대문자 낱말·인용부호 안의 말·직함이 붙은 이름만 본다. 모든 명사를
    검사하면 요약이 원문 단어를 바꿔 쓴 것(정상적인 요약)까지 문제로 잡는다.
    """
    found: list[str] = []
    for regex in (_NUMBER, _LATIN_NAME):
        for match in regex.finditer(text or ""):
            token = match.group().strip()
            if token and token not in found:
                found.append(token)
    for match in _QUOTED.finditer(text or ""):
        token = match.group(1).strip()
        if token and token not in found:
            found.append(token)
    for match in _TITLE.finditer(text or ""):
        token = match.group(1).strip()
        if token and token not in found:
            found.append(token)
    return [token for token in found if token.lower() not in _STOPWORDS]


def _appears(term: str, source: str) -> bool:
    """원문에 그 말이 있는지. ``10%``와 ``10 퍼센트``는 같은 것으로 본다.

    ASR은 같은 숫자를 ``10%``·``10 %``·``10퍼센트`` 어느 꼴로도 쓴다. 글자 그대로
    비교하면 표기만 다른 사실을 "원문에 없다"고 오판해 멀상한 문장을 버리게 된다.
    """
    haystack = _squeeze(source)
    needle = _squeeze(term)
    if needle and needle in haystack:
        return True
    # 표기 차이 흡수: % ↔ 퍼센트, 쉼표(1,000 ↔ 1000).
    # 숫자를 지운 변형(``30퍼센트``→``퍼센트``)은 쓰지 않는다 — 숫자가 다르면
    # 다른 사실인데도 원문에 있다고 넘어가 버린다.
    variants = {
        needle.replace("%", "퍼센트"),
        needle.replace("퍼센트", "%"),
        needle.replace(",", ""),
    }
    return any(variant and variant in haystack for variant in variants)


def _squeeze(text: str) -> str:
    """비교용 정규화 — 공백·구두점을 없애고 ``%``를 ``퍼센트``로 맞춘다."""
    flat = re.sub(r"[\s.,\u00a0]", "", (text or "").lower())
    return flat.replace("%", "퍼센트")


def unsupported_terms(summary: str, source: str) -> list[str]:
    """요약에 있지만 원문에 없는 고유명사(AC-1)."""
    return [term for term in proper_nouns(summary) if not _appears(term, source)]


def drop_unsupported(summary: str, source: str) -> tuple[str, list[str]]:
    """원문에 없는 고유명사가 든 문장을 요약에서 뺀다.

    빈 요약을 만들지는 않는다 — 전부 걸리면 첫 문장을 남기고 사유를 돌려준다
    (요약이 사라지는 것보다 낫다).
    """
    sentences = split_sentences(summary)
    kept: list[str] = []
    missing: list[str] = []
    for sentence in sentences:
        offenders = unsupported_terms(sentence, source)
        if offenders:
            for term in offenders:
                if term not in missing:
                    missing.append(term)
        else:
            kept.append(sentence)
    if not kept and sentences:
        kept = [sentences[0]]
        missing = [term for term in missing if not _appears(term, sentences[0])]
    return " ".join(kept), missing


# --- 근거 고르기 ----------------------------------------------------------


def _overlap(text: str, query: str) -> int:
    """두 문자열이 공유하는 한국어 bigram·영문 낱말 수(0이면 무관)."""
    from .search import tokenize

    left = set(tokenize(text))
    right = set(tokenize(query))
    return len(left & right)


def pick_evidence(item: str, segments: list[dict], labels: dict[str, str] | None = None) -> dict | None:
    """할 일·결정에 붙일 근거 세그먼트를 **원문에서** 고른다(AC-2).

    모델이 준 인용문을 그대로 쓰지 않는 이유: 작은 모델은 근거를 지어내거나
    지시문을 그대로 베낀다. 원문 세그먼트 중 겹치는 말이 가장 많은 것을 고르면
    최소한 "원문에 실제로 있는 문장"임은 보장된다.
    """
    labels = labels or {}
    best: dict | None = None
    best_score = 0
    for segment in segments:
        body = str(segment.get("text", "")).strip()
        if not body:
            continue
        score = _overlap(body, item)
        if score > best_score:
            best_score = score
            best = segment
    if best is None or best_score == 0:
        return None
    speaker = best.get("speaker") or ""
    return {
        "text": str(best.get("text", "")).strip(),
        "start": float(best.get("start") or 0.0),
        "end": float(best.get("end") or 0.0),
        "speaker": speaker,
        "speaker_name": labels.get(speaker, speaker) if speaker else "",
    }


# --- 요약기 ---------------------------------------------------------------


def _post_json(url: str, payload: dict, timeout: float) -> dict:
    """표준 라이브러리만으로 JSON을 주고받는다(의존성 추가 없이 로컬 HTTP)."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"content-type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 로컬 주소만
        return json.loads(response.read().decode("utf-8"))


class Summarizer(Protocol):
    """요약기 공통 인터페이스 — 프롬프트를 주면 글을 돌려준다."""

    name: str
    model: str

    def generate(self, system: str, prompt: str) -> str: ...


class OllamaSummarizer:
    """``ollama serve``의 로컬 API — 오픈 가중치 모델, 키 불필요(AC-4).

    ``format: json``을 주면 모델이 JSON만 뱉도록 문법을 강제한다. 작은 모델의
    형식 이탈을 막는 가장 확실한 수단이다.
    """

    name = "ollama"

    def __init__(
        self,
        model: str = "qwen2.5:7b",
        *,
        url: str = "http://127.0.0.1:11434",
        timeout: float = 300.0,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        self.model = model
        self.url = check_local_url(url)
        self.timeout = timeout
        self.max_tokens = max_tokens

    def generate(self, system: str, prompt: str) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "format": "json",
            "options": {"temperature": 0, "num_predict": self.max_tokens},
        }
        try:
            data = _post_json(f"{self.url}/api/chat", payload, self.timeout)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise SummaryError(
                f"로컬 요약 모델에 연결하지 못했습니다({self.url}, {self.model}): {exc} — "
                "`ollama serve`가 떠 있는지, `ollama pull`로 모델을 받았는지 확인하세요"
            ) from exc
        message = (data.get("message") or {}).get("content")
        if not isinstance(message, str) or not message.strip():
            raise SummaryError("요약 모델이 빈 응답을 주었습니다")
        return message

    def stream_generate(self, system: str, prompt: str, *, temperature: float = 0):
        """토큰이 나오는 대로 yield 한다(Issue #23 — 회의 중 실시간 질문).

        ``/api/chat``의 ``stream: true``은 JSON 라인(NDJSON)을 주므로,
        한 줄마다 파싱해 ``message.content``을 꺼낸다.

        ``temperature``는 재시도용이다. 기본 0(같은 입력 → 같은 답)인데, 모델이
        다른 문자권 글자만 뱉어 답이 비면 같은 요청을 다시 보내도 똑같이
        실패한다. 그때만 1 이상을 줘 다른 표본을 뽑는다(Issue #40 실측).
        """
        import json as _json

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": True,
            "options": {
                "temperature": float(temperature),
                "num_predict": self.max_tokens,
            },
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.url}/api/chat", data=data,
            headers={"content-type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310 - 로컬 주소만
                for line in response:
                    line = line.strip()
                    if not line:
                        continue
                    chunk = _json.loads(line.decode("utf-8"))
                    content = (chunk.get("message") or {}).get("content")
                    if content:
                        yield content
                    if chunk.get("done"):
                        break
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise SummaryError(
                f"로컬 답변 모델 스트리밍에 실패했습니다({self.url}, {self.model}): {exc} — "
                "`ollama serve`가 떠 있는지 확인하세요"
            ) from exc


class LlamaCppSummarizer:
    """직접 띄운 llama.cpp 서버의 OpenAI 호환 경로 — 오픈소스, 무료."""

    name = "llamacpp"

    def __init__(
        self,
        model: str = "local",
        *,
        url: str = "http://127.0.0.1:8080",
        timeout: float = 300.0,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        self.model = model
        self.url = check_local_url(url)
        self.timeout = timeout
        self.max_tokens = max_tokens

    def generate(self, system: str, prompt: str) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0,
            "max_tokens": self.max_tokens,
            "stream": False,
            "response_format": {"type": "json_object"},
        }
        try:
            data = _post_json(f"{self.url}/v1/chat/completions", payload, self.timeout)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise SummaryError(f"llama.cpp 서버에 연결하지 못했습니다({self.url}): {exc}") from exc
        choices = data.get("choices") or []
        content = ((choices[0] or {}).get("message") or {}).get("content") if choices else None
        if not isinstance(content, str) or not content.strip():
            raise SummaryError("요약 모델이 빈 응답을 주었습니다")
        return content


SUMMARY_BACKENDS = ("ollama", "llamacpp")


def build_summarizer(settings) -> Summarizer:
    """설정으로 요약기를 고른다(설정만 바꾸면 교체된다)."""
    name = (getattr(settings, "summarizer", "") or "").strip().lower()
    if name in {"", "none", "off"}:
        raise SummaryError("요약기가 꺼져 있습니다(VT_SUMMARIZER)")
    model = getattr(settings, "summarize_model", "") or "qwen2.5:7b"
    timeout = float(getattr(settings, "summarize_timeout", 300.0))
    if name == "ollama":
        return OllamaSummarizer(
            model,
            url=getattr(settings, "summarize_url", "http://127.0.0.1:11434"),
            timeout=timeout,
        )
    if name == "llamacpp":
        return LlamaCppSummarizer(
            model,
            url=getattr(settings, "summarize_llamacpp_url", "http://127.0.0.1:8080"),
            timeout=timeout,
        )
    raise SummaryError(f"모르는 요약기입니다: {name} ({', '.join(SUMMARY_BACKENDS)}, none)")


# --- 본체 -----------------------------------------------------------------


@dataclass
class Summary:
    """한 작업의 요약 결과."""

    summary: str
    topics: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    todos: list[dict] = field(default_factory=list)
    sentiment: str = ""
    model: str = ""
    backend: str = ""
    chunks: int = 1
    elapsed_seconds: float = 0.0
    budget_seconds: float | None = None
    unsupported: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # 어떤 원문에서 만들었는지 — 저장 기록에서 다시 볼 수 있다.
    source_kind: str = "job"  # job | recording
    source: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "summary": self.summary,
            "topics": list(self.topics),
            "decisions": list(self.decisions),
            "todos": [dict(item) for item in self.todos],
            "sentiment": self.sentiment,
            "model": self.model,
            "backend": self.backend,
            "chunks": self.chunks,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "budget_seconds": (
                round(self.budget_seconds, 3) if self.budget_seconds is not None else None
            ),
            "within_budget": (
                True if self.budget_seconds is None else self.elapsed_seconds <= self.budget_seconds
            ),
            "unsupported": list(self.unsupported),
            "notes": list(self.notes),
            "source_kind": self.source_kind,
            "source": dict(self.source),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Summary":
        """저장한 dict를 Summary로 되돌린다(이전 정리 재사용)."""
        return cls(
            summary=str(data.get("summary", "")),
            topics=list(data.get("topics") or []),
            decisions=list(data.get("decisions") or []),
            todos=[dict(item) for item in (data.get("todos") or [])],
            sentiment=str(data.get("sentiment") or ""),
            model=str(data.get("model") or ""),
            backend=str(data.get("backend") or ""),
            chunks=int(data.get("chunks") or 1),
            elapsed_seconds=float(data.get("elapsed_seconds") or 0.0),
            budget_seconds=data.get("budget_seconds"),
            unsupported=list(data.get("unsupported") or []),
            notes=list(data.get("notes") or []),
            source_kind=str(data.get("source_kind") or "job"),
            source=dict(data.get("source") or {}),
        )


def segments_as_lines(segments: list[dict], labels: dict[str, str] | None = None) -> list[str]:
    """모델에 넣을 ``화자: 문장`` 줄 목록. 화자가 없으면 문장만."""
    labels = labels or {}
    lines: list[str] = []
    for segment in segments:
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        speaker = segment.get("speaker")
        if speaker:
            lines.append(f"{labels.get(speaker, speaker)}: {text}")
        else:
            lines.append(text)
    return lines


def make_chunks(lines: list[str], chunk_chars: int = DEFAULT_CHUNK_CHARS) -> list[str]:
    """줄 목록을 ``chunk_chars`` 안팎의 덩어리로 나눈다(문장은 자르지 않는다)."""
    size = max(500, int(chunk_chars))
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for line in lines:
        if current and length + len(line) + 1 > size:
            chunks.append("\n".join(current))
            current = []
            length = 0
        current.append(line)
        length += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


def summarize_segments(
    segments: list[dict],
    summarizer: Summarizer,
    *,
    labels: dict[str, str] | None = None,
    chunk_chars: int = DEFAULT_CHUNK_CHARS,
    duration_seconds: float | None = None,
) -> Summary:
    """세그먼트를 요약한다. 길면 나눠 요약하고 합친다(AC-1·AC-2·AC-3).

    ``duration_seconds``를 주면 처리 시간 예산(2배)과 비교해 결과에 담는다.
    """
    labels = labels or {}
    lines = segments_as_lines(segments, labels)
    if not lines:
        raise SummaryError("요약할 전사문이 없습니다")
    source = "\n".join(lines)
    started = time.perf_counter()

    chunks = make_chunks(lines, chunk_chars)
    notes: list[str] = []
    many = len(chunks) > 1
    parts = [
        _summarize_block(chunk, summarizer, notes, soft=many) for chunk in chunks
    ]
    parsed = _merge_partials(parts)
    if many:
        notes.append(f"{len(chunks)}구간으로 나눠 요약한 뒤 합쳤습니다")
    if not parsed["summary"]:
        # 모델이 요약 자리에 낱말만 늘어놓았다 — 원문에서 실제 문장을 발췌한다.
        parsed["summary"], excerpt_note = _excerpt_summary(segments, parsed["topics"])
        if excerpt_note:
            notes.append(excerpt_note)

    summary_text, missing = drop_unsupported(parsed["summary"], source)
    if missing:
        notes.append("원문에 없는 고유명사가 든 문장을 뺐습니다: " + ", ".join(missing[:5]))
    cleaned = clean_summary(summary_text)
    if cleaned != summary_text:
        notes.append("지시문을 옮긴 문장·같은 문장 반복을 덜어 냈습니다")
    summary_text = limit_sentences(cleaned)

    decisions: list[str] = []
    dropped = 0
    not_decisions: list[str] = []
    for item in parsed["decisions"]:
        if unsupported_terms(item, source):
            dropped += 1
        elif not is_decision(item):
            # 주제 낱말(``예산``·``지평률``)을 결정으로 올린 경우 — 결정이 아니다.
            not_decisions.append(item)
        else:
            decisions.append(item)
    if dropped:
        notes.append(f"원문에 없는 고유명사가 든 결정 {dropped}건을 뺐습니다")
    if not_decisions:
        notes.append(
            "결정으로 보기 어려운 항목을 뺐습니다: " + ", ".join(i[:30] for i in not_decisions[:3])
        )

    todos: list[dict] = []
    not_actions: list[str] = []
    for item in parsed["todos"]:
        if not is_actionable(item):
            # 회의를 여는 말처럼 앞으로 할 일이 아닌 문구는 할 일에서 빼고 사유를 남긴다.
            not_actions.append(item)
            continue
        evidence = pick_evidence(item, segments, labels)
        todo: dict = {"text": item, "evidence": None}
        if evidence is not None:
            todo.update(
                evidence=evidence["text"],
                start=evidence["start"],
                speaker=evidence["speaker"],
                speaker_name=evidence["speaker_name"],
            )
        else:
            # 근거를 못 찾았으면 숨기지 않는다 — 화면이 "근거 없음"으로 보여 준다.
            notes.append(f"근거 문장을 찾지 못한 할 일: {item[:40]}")
        todos.append(todo)

    if not_actions:
        notes.append("할 일로 보기 어려운 항목을 뻤습니다: " + ", ".join(i[:30] for i in not_actions[:3]))

    elapsed = time.perf_counter() - started
    budget = None if duration_seconds is None else max(1.0, float(duration_seconds) * 2.0)
    return Summary(
        summary=summary_text,
        topics=list(parsed["topics"]),
        decisions=decisions,
        todos=todos,
        sentiment=parsed["sentiment"],
        model=summarizer.model,
        backend=summarizer.name,
        chunks=len(chunks),
        elapsed_seconds=elapsed,
        budget_seconds=budget,
        unsupported=missing,
        notes=notes,
    )


def _summarize_block(
    text: str,
    summarizer: Summarizer,
    notes: list[str],
    *,
    depth: int = 0,
    max_depth: int = 3,
    soft: bool = False,
) -> dict:
    """한 덩어리를 요약한다. 형식을 잃으면 **반으로 나눠 다시 시도**한다.

    실패를 두 가지로 나눈다.

    - JSON이 아예 아닌 응답: 모델·주소 설정이 틀렸다는 신호다. 요약을 흉내 내지 않고
      오류로 알린다(``soft``일 때만 넘어간다).
    - JSON이지만 우리 키가 없는 응답: 작은 모델이 긴 입력에서 스키마를 잃은 것이다.
      청크를 반으로 줄여 재시도하면 대부분 통과한다. 그래도 안 되면 그 구간만 비우고
      사유를 남긴다 — 60분 회의에서 한 구간 때문에 전체를 잃지 않는다.
    """
    prompt = MAP_PROMPT.format(text=text) if depth else SINGLE_PROMPT.format(text=text)
    raw = summarizer.generate(SYSTEM, prompt)  # 연결 실패는 그대로 올라간다
    try:
        data = parse_json_response(raw)
    except SummaryError:
        if not soft:
            raise
        notes.append(f"JSON이 아닌 응답을 받은 구간이 있습니다(길이 {len(text)}자)")
        return normalize_summary({})
    if has_expected_schema(data):
        return normalize_summary(data)

    lines = [line for line in text.splitlines() if line.strip()]
    if depth >= max_depth or len(lines) < 4:
        notes.append(f"모델이 정해진 형식을 지키지 않은 구간이 있습니다(길이 {len(text)}자)")
        return normalize_summary({})
    middle = max(1, len(lines) // 2)
    notes.append(f"구간을 반으로 나눠 다시 요약했습니다(길이 {len(text)}자)")
    return _merge_partials(
        [
            _summarize_block(
                "\n".join(lines[:middle]),
                summarizer,
                notes,
                depth=depth + 1,
                max_depth=max_depth,
                soft=True,
            ),
            _summarize_block(
                "\n".join(lines[middle:]),
                summarizer,
                notes,
                depth=depth + 1,
                max_depth=max_depth,
                soft=True,
            ),
        ]
    )


def _merge_partials(partials: list[dict]) -> dict:
    """구간 요약들을 코드로 합친다(모델에게 다시 맡기지 않는다).

    합치기 단계를 모델에게 맡기면 형식을 잃기 쉬웠다. 여기서는

    - 요약문: 구간 요약문을 문장 단위로 이어 붙인다(뒤에서 5문장으로 줄인다).
    - 주제·결정·할 일: 중복을 뺴고 순서를 지킨다.
    - 감정: 첫 구간에 있으면 그것을, 없으면 생략.
    """
    summaries = [part["summary"] for part in partials if part.get("summary")]
    topics: list[str] = []
    decisions: list[str] = []
    todos: list[str] = []
    for part in partials:
        for item in part.get("topics") or []:
            if item not in topics:
                topics.append(item)
        _merge_items(decisions, part.get("decisions") or [])
        _merge_items(todos, part.get("todos") or [])
    sentiment = next((part["sentiment"] for part in partials if part.get("sentiment")), "")
    return {
        "summary": " ".join(summaries),
        "topics": topics[:5],
        "decisions": decisions,
        "todos": todos,
        "sentiment": sentiment,
    }


def _merge_items(target: list[str], items: list[str]) -> None:
    """같은 항목이면 **더 긴 쪽**을 남긴다.

    짧은 쪽을 남기면 정보가 사라진다. 실제 검증에서 ``예산 결정``(주제 수준의 짧은 구)과
    ``예산을 10퍼센트 증액하기로 결정``을 같은 것으로 보고 짧은 쪽만 남겨, 결정 목록이
    비게 되었다.
    """
    for item in items:
        for index, known in enumerate(target):
            if _same(item, known):
                if len(item) > len(known):
                    target[index] = item
                break
        else:
            target.append(item)


def _same(left: str, right: str) -> bool:
    """거의 같은 항목인지(한국어 bigram 절반 이상 겹치면 같은 것으로 본다)."""
    from .search import tokenize

    left_tokens, right_tokens = set(tokenize(left)), set(tokenize(right))
    if not left_tokens or not right_tokens:
        return _clean(left) == _clean(right)
    shared = len(left_tokens & right_tokens)
    return shared / min(len(left_tokens), len(right_tokens)) >= 0.6


def _excerpt_summary(segments: list[dict], topics: list[str], limit: int = MAX_SENTENCES) -> tuple[str, str]:
    """모델이 요약문을 주지 않았을 때 **원문 문장을 골라** 발췌 요약을 만든다.

    요약이 비는 것보다 원문 문장을 이어 붙이는 편이 낫고, 원문 문장이므로
    인용 검사(AC-1)를 통과한다. 주제 낱말이 겹치는 문장을 앞쪽에서 고른다.
    """
    sentences: list[str] = []
    for segment in segments:
        for sentence in split_sentences(str(segment.get("text", ""))):
            if sentence and sentence not in sentences:
                sentences.append(sentence)
    if not sentences:
        return "", "요약문을 만들지 못했습니다"
    if topics:
        scored = sorted(
            enumerate(sentences[:40]),
            key=lambda pair: (-sum(1 for topic in topics if topic in pair[1]), pair[0]),
        )
        chosen = sorted(index for index, _ in scored[:limit])
        picked = [sentences[index] for index in chosen]
    else:
        picked = sentences[:limit]
    note = "모델이 요약문을 주지 않아 원문에서 문장을 골라 발췌 요약을 만들었습니다"
    return " ".join(picked), note


# --- 보관 ----------------------------------------------------------------


def summary_path(settings, job_id: str) -> Path:
    from .edits import job_data_dir

    return job_data_dir(settings, job_id) / "summary.json"


def save_summary(settings, job_id: str, summary: dict) -> float:
    """요약을 보관한다 — 서버가 다시 떠도 같은 요약을 다시 보여 준다."""
    path = summary_path(settings, job_id)
    temporary = path.with_suffix(".json.tmp")
    saved_at = time.time()
    payload = {"summary": summary, "saved_at": saved_at}
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    return saved_at


def load_summary(settings, job_id: str) -> dict | None:
    path = summary_path(settings, job_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    summary = data.get("summary")
    return summary if isinstance(summary, dict) else None


def summarize_job(
    job,
    settings,
    *,
    summarizer: Summarizer | None = None,
    chunk_chars: int | None = None,
) -> Summary:
    """작업의 (편집 반영) 세그먼트를 요약한다."""
    from .edits import edited_job

    source = edited_job(job, settings)
    segments = [dict(s) for s in (source.segments or [])]
    if not segments:
        text = str(getattr(source, "transcript", "") or "").strip()
        if not text:
            raise SummaryError("요약할 전사문이 없습니다")
        segments = [
            {
                "start": 0.0,
                "end": float(getattr(source, "duration_seconds", 0.0) or 0.0),
                "text": text,
            }
        ]
    active = summarizer or build_summarizer(settings)
    result = summarize_segments(
        segments,
        active,
        labels=dict(getattr(source, "speaker_labels", None) or {}),
        chunk_chars=chunk_chars
        or int(getattr(settings, "summarize_chunk_chars", DEFAULT_CHUNK_CHARS)),
        duration_seconds=float(getattr(source, "duration_seconds", 0.0) or 0.0) or None,
    )
    result.source_kind = "job"
    result.source = {"job_id": getattr(source, "id", "")}
    return result


def summarize_recording(
    settings,
    recording_id: str,
    *,
    summarizer: Summarizer | None = None,
) -> Summary:
    """보관함 기록 하나를 회의 정리로 요약한다.

    ``summarize_job``과 달리 작업 저장소가 필요 없다 — 색인의 세그먼트를
    그대로 써서 서버를 재시작해도 되살아난 기록도 정리할 수 있다.
    """
    from .search import open_index

    record = open_index(settings).get_recording(recording_id, with_segments=True)
    if record is None:
        raise SummaryError(f"보관함에 없는 기록입니다: {recording_id}")
    # 만든 정리가 있으면 다시 만들지 않는다(모델 호출 0회) —
    # load_summary는 이미 저장 파일의 summary 필드(Summary.as_dict)를 준다.
    saved = load_summary(settings, recording_id)
    if saved is not None:
        return Summary.from_dict(saved)
    segments = [dict(s) for s in (record.get("segments") or [])]
    if not segments:
        text = str(record.get("text") or "").strip()
        if not text:
            raise SummaryError("요약할 전사문이 없습니다")
        segments = [
            {"start": 0.0, "end": float(record.get("duration_seconds") or 0.0), "text": text}
        ]
    active = summarizer or build_summarizer(settings)
    result = summarize_segments(
        segments,
        active,
        chunk_chars=int(getattr(settings, "summarize_chunk_chars", DEFAULT_CHUNK_CHARS)),
        duration_seconds=float(record.get("duration_seconds") or 0.0) or None,
    )
    result.source_kind = "recording"
    result.source = {"recording_id": recording_id, "filename": record.get("filename", "")}
    return result
