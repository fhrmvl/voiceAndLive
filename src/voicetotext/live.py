"""회의 중 실시간 질문 — 확정 전사 내용을 근거로 로컬 LLM이 토큰 단위로 답한다(Issue #23).

#17(``ask.py``)은 **끝난 기록**에 답한다. 이 모듈은 **진행 중인 세션**에 답한다:
세션이 확정한 세그먼트를 근거로 골라(색인 없음 — 세션은 색인에 아직 안 들어감),
모델이 토큰을 뱉는 대로 ``answer_delta``로 흘린다.

규칙은 #17과 같다.

- **모델보다 검색이 먼저다.** 세션 전체를 모델에 넣지 않는다. 질문 낱말로 세그먼트를
  점수 매겨 상위 ``VT_ASK_EVIDENCE_LIMIT``개만 준다.
- **근거가 없으면 모델을 부르지 않는다**(AC-4).
- **외부 주소는 요청 전에 거절한다**(AC-5). 요약기 공용의 ``check_local_url``이
  백엔드 생성 시점에 막는다.

전사가 멈추지 않는다(AC-3). 답변을 만드는 일은 별도 태스크에서 돌아, 오디오 수신·
부분 전사가 계속 흐른다(#22의 스레드 분리가 전제다).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import partial

from .ask import SentenceGate, evidence_block, rank_segments, strip_citations
from .config import Settings
from .summarize import SummaryError, build_summarizer
from .tts import split_sentences

# 스트리밍이므로 JSON 형식을 요구하지 않는다 — 답을 바로 쓰게 하면 토큰이
# 나왔을 때 그 자리에서 보여 줄 수 있다.
LIVE_SYSTEM = (
    "당신은 회의 내용을 들으며 질문에 답하는 도우미다. 주어진 근거 문장에 적힌 "
    "내용만 쓰고, 모르면 모른다고 쓴다. JSON 없이 답만 바로 쓴다."
)

LIVE_PROMPT = """아래는 지금 진행 중인 회의에서 말해진 문장들(근거)이다.
근거에 있는 말만으로 한두 문장으로 답한다. 근거에 답이 없으면
"아직 회의에서 정해지지 않았습니다"라고 답한다. 근거에 없는 숫자·이름은
지어내지 않는다.

**질문 문장을 그대로 답으로 베끼지 않는다.** 근거가 질문과 같은 말뿐이면
그것은 질문을 되풀이하는 것이지 답이 아니다. 그때는 "아직 회의에서
정해지지 않았습니다"라고 답한다.

근거:
{evidence}

질문: {question}"""

# 모드(Issue #38) — 같은 화면에서 두 가지 쓰임을 나눈다.
#
# ``evidence``: 회의 기록이 근거다. 근거에 없으면 답하지 않는다(지금까지의 동작).
# ``chat``: 그냥 대화다. 근거 없이도 모델이 답하고, 지어낸 수치 검사는 하지
#           않는다(대화에는 검사할 '근거' 자체가 없다).
MODE_EVIDENCE = "evidence"
MODE_CHAT = "chat"
MODES = (MODE_EVIDENCE, MODE_CHAT)


def normalize_mode(value) -> str:
    """클라이언트가 보낸 모드를 우리 모드 이름으로 맞춘다.

    모르는 값·빈 값은 ``evidence``다 — 모드를 안 보내는 예전 클라이언트가
    지금까지의 동작을 그대로 받게 한다(Issue #38 AC-3).
    """
    text = str(value or "").strip().lower()
    return MODE_CHAT if text == MODE_CHAT else MODE_EVIDENCE


CHAT_SYSTEM = (
    "당신은 사용자와 음성으로 대화하는 한국어 화자다. 반드시 한국어로만, "
    "자연스러운 구어로 한두 문장 답한다. 중국어·영어·일본어를 섞지 않는다. "
    "모르면 모른다고 말하고 없는 사실은 지어내지 않는다."
)

# 지시를 프롬프트 **끝에 다시 쓰지 않는다** — 7b가 그 문장을 답으로 이어
# 붙였다(실측: "…샐러드는 어떨까요? 말하듯이 한두 문장으로 답한다.").
CHAT_PROMPT = """지금까지 나눈 대화:
{history}

사용자: {question}"""


class AskRejected(RuntimeError):
    """답변 모델을 만들 수 없을 때 — 요청을 보내기 전에 멈춘다."""


def build_live_backend(settings: Settings):
    """세션 질문용 스트리밍 백엔드. 요약기와 같은 로컬 경로다(AC-5).

    주소가 로컬이 아니면 ``build_summarizer``가 생성 시점에 거절한다.
    """
    try:
        return build_summarizer(settings)
    except SummaryError as exc:
        raise AskRejected(str(exc)) from exc


@dataclass
class LiveAnswer:
    """세션 질문 하나의 결과."""

    question: str
    answer: str = ""
    status: str = "answered"
    evidence: list[dict] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    model_called: bool = False
    model: str = ""
    backend: str = ""
    # 웹 검색으로 붙인 사실의 출처(Issue #43) — 비었으면 검색을 안 썼다.
    sources: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "question": self.question,
            "answer": self.answer,
            "status": self.status,
            "evidence": [dict(item) for item in self.evidence],
            "unsupported": list(self.unsupported),
            "model_called": self.model_called,
            "model": self.model,
            "backend": self.backend,
            "sources": list(self.sources),
        }


def check_answer(answer: str, evidence: list[dict]) -> list[str]:
    """답에 근거에 없는 고유 명사가 섞였는지 검사한다(#17의 인용 검사 재사용)."""
    from .summarize import unsupported_terms

    source = "\n".join(str(item.get("text", "")) for item in evidence)
    return unsupported_terms(answer, source)


def _flat(text: str) -> str:
    """비교용 정규화 — 공백·문장부호·대소문자 차이를 없앤다."""
    return re.sub(r"[\s.,!?~·\"'“”‘’()\[\]]+", "", (text or "")).lower()


class LiveAnswerer:
    """세션 전사를 근거로 라이브 질문에 답한다(Issue #23).

    확정 세그먼트로 근거를 고르고, 모델을 **스트리밍**으로 받는다."""

    def __init__(
        self,
        backend,
        *,
        evidence_limit: int = 5,
        web_search: bool = False,
        web_place: str = "서울",
        web_timeout: float = 3.0,
        web_lookup=None,
        web_direct=None,
    ) -> None:
        self.backend = backend
        self.evidence_limit = max(1, int(evidence_limit))
        # 웹 검색(Issue #43) — **기본은 꺼짐**. 켜져 있을 때만 밖으로 나간다.
        self.web_search = bool(web_search)
        self.web_place = str(web_place or "서울")
        self.web_timeout = float(web_timeout)
        # 시험에서 진짜 네트워크를 쓰지 않게 갈아 끼울 수 있다.
        self._web_lookup = web_lookup
        self._web_direct = web_direct

    def _search(self, question: str) -> tuple[str, list[str]]:
        """외부 정보 블록·출처. 꺼져 있으면 빈 값. 실패해도 답을 깨지 않는다."""
        if not self.web_search:
            return "", []
        lookup = self._web_lookup
        if lookup is None:
            from .websearch import lookup as default_lookup

            lookup = partial(
                default_lookup,
                default_place=self.web_place,
                timeout=self.web_timeout,
            )
        try:
            return lookup(question)
        except Exception:  # noqa: BLE001 - 검색 실패로 라이브 답을 잃지 않는다
            return "", []

    def _direct(self, question: str) -> tuple[str, list[str]] | None:
        """모델 없이 데이터로 바로 답하는 질문(환율·주가·뉴스, Issue #44).

        검색이 꺼져 있으면 ``None`` — 밖으로 나가지 않는다.
        """
        if not self.web_search:
            return None
        if self._web_direct is not None:  # 시험이 갈아 끼우는 자리
            return self._web_direct(question)
        from .websearch import direct_answer

        try:
            return direct_answer(question, timeout=self.web_timeout)
        except Exception:  # noqa: BLE001
            return None

    def pick_evidence(self, question: str, segments: list[dict]) -> list[dict]:
        """세션의 확정 세그먼트에서 질문과 겹치는 것을 골라 근거로 만든다.

        질문 **자신**(라이브에서는 그 발화가 방금 확정 전사로 들어와 있다)은
        근거에서 뺀다. 넣으면 모델이 질문을 그대로 베껴 답하고, 실측에서는
        "오늘 기분이 어떠세요?"에 "오늘 기분이 어떠세요?"라고 답했다. 답할
        내용이 없으면 "회의에서 말해지지 않았다"고 답하는 쪽이 맞다.
        """
        asked = _flat(question)
        rest = [
            item
            for item in segments
            if _flat(str(item.get("text", "") or "")) != asked
        ]
        # 질문 자신을 빼고 남는 근거가 **없으면** 원래대로 쓴다 — 발화 하나뿐인
        # 세션에서 모델을 아예 안 부르면 아무 답도 못 한다.
        return rank_segments(question, rest or segments, limit=self.evidence_limit)

    def answer(
        self,
        question: str,
        segments: list[dict],
        *,
        mode: str = MODE_EVIDENCE,
        history: list[dict] | None = None,
    ):
        """모드에 따라 답한다(Issue #38).

        ``evidence``: 세션 전사가 근거다. 근거가 없으면 모델을 부르지 않는다.
        ``chat``: 그냥 대화다. 근거를 고르지 않고 지금까지의 대화를 함께 준다.

        yield 순서는 두 모드가 같다: ``evidence`` → ``delta`` 여러 번 → ``done``.
        대화 모드의 ``evidence``는 빈 목록이다(보여 줄 근거가 없다).
        """
        if normalize_mode(mode) == MODE_CHAT:
            yield from self.chat(question, history=history)
            return
        yield from self._answer_from_evidence(question, segments)

    def chat(self, question: str, *, history: list[dict] | None = None):
        """근거 없이 **대화**로 답한다(Issue #38).

        지어낸 수치 검사는 하지 않는다 — 대화에는 검사할 근거 자체가 없고,
        일상 대화의 숫자(날짜·값·셈)를 매번 걸러 내면 대화가 끊긴다.
        """
        question = (question or "").strip()
        if not question:
            raise AskRejected("질문이 비어 있습니다")
        yield "evidence", []
        # 환율·주가·뉴스는 **데이터에서 바로** 답한다(Issue #44). 7b에 맡겼더니
        # 숫자를 다듬고 헤드라인을 이어 붙여 문장을 깨뜨렸다.
        direct = self._direct(question)
        if direct is not None:
            answer, sources = direct
            for sentence in split_sentences(answer):
                yield "delta", sentence + " "
            yield "done", LiveAnswer(
                question=question,
                answer=answer,
                status="answered",
                evidence=[],
                model_called=False,
                sources=list(sources),
            )
            return
        past = []
        for turn in (history or [])[-8:]:  # 최근 몇 마디만 준다 — 작은 모델의 한계
            who = "사용자" if turn.get("role") == "user" else "나"
            text = str(turn.get("text", "") or "").strip()
            if text:
                past.append(f"{who}: {text}")
        block, sources = self._search(question)
        if block:
            # 외부 정보를 **시스템 쪽**에 붙인다 — 사용자 말처럼 보이면 모델이
            # 그것을 되풀이한다. 숫자는 이미 문장으로 와 있으므로(websearch)
            # 모델은 옮겨 적기만 한다(#43 AC-3).
            system = f"{CHAT_SYSTEM}\n\n{block}"
        else:
            system = CHAT_SYSTEM
        prompt = CHAT_PROMPT.format(
            history="\n".join(past) if past else "(아직 없음)", question=question
        )
        # 7b는 9번 중 3번꼴로 중국어만 뱉었다(실측: "점심 뭐 먹을까?" →
        # "粝米饭怎么样…"). 정제가 그것을 버리면 답이 비므로 **한 번 더** 묻는다.
        # 두 번째도 안 되면 그때는 실패로 알린다 — 같은 실패를 반복하지 않는다.
        for attempt in range(2):
            gate = SentenceGate("", check_numbers=False)
            try:
                for token in self._tokens(
                    system, prompt, temperature=0 if attempt == 0 else 1.0
                ):
                    for sentence in gate.feed(token):
                        yield "delta", sentence + " "
            except SummaryError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise AskRejected(f"답변 모델 오류: {exc}") from exc
            answer, dropped, tail = gate.finish()
            if answer.strip():
                for sentence in tail:
                    yield "delta", sentence + " "
                yield "done", LiveAnswer(
                    question=question,
                    answer=answer,
                    status="answered",
                    evidence=[],
                    unsupported=dropped,
                    model_called=True,
                    model=getattr(self.backend, "model", "") or "",
                    backend=getattr(self.backend, "name", "") or "",
                    sources=list(sources),
                )
                return
            if not dropped:
                break  # 모델이 빈 응답 — 다시 물어도 같을 가능성이 높다
        raise AskRejected("모델이 한국어로 답하지 못했습니다. 다시 말씀해 주세요.")

    def _tokens(self, system: str, prompt: str, *, temperature: float = 0):
        """백엔드 토큰 흐름 — 스트리밍이 없으면 한 번에 준 것을 나눠 준다."""
        stream = getattr(self.backend, "stream_generate", None)
        if callable(stream):
            try:
                yield from stream(system, prompt, temperature=temperature)
            except TypeError:
                # 온도를 안 받는 백엔드(가짜·llama.cpp) — 그냥 부른다.
                yield from stream(system, prompt)
            return
        yield self.backend.generate(system, prompt)

    def _answer_from_evidence(self, question: str, segments: list[dict]):
        """근거 없이 Generator로 답을 만들어 토큰을 흘린다.

        yield 순서:

        1. ``("evidence", list[dict])`` — 근거 세그먼트(AC-2).
        2. ``("delta", str)`` — 모델이 뱉은 토큰, 도착 순서(AC-1).
        3. ``("done", LiveAnswer)`` — 최종 답·상태.
        """
        question = (question or "").strip()
        if not question:
            raise AskRejected("질문이 비어 있습니다")
        evidence = self.pick_evidence(question, segments)
        yield "evidence", evidence
        if not evidence:
            # 근거가 없으면 모델을 부르지 않는다(AC-4).
            final = LiveAnswer(
                question=question,
                answer="회의에서 그 내용은 말해지지 않았으니 답할 수 없습니다.",
                status="not_found",
                model_called=False,
            )
            yield "done", final
            return
        prompt = LIVE_PROMPT.format(
            evidence=evidence_block(evidence, stamps=False), question=question
        )
        source = "\n".join(str(item.get("text", "")) for item in evidence)
        # 문장이 끝날 때까지 모아 검사한 뒤에만 내보낸다 — 지어낸 수치가 든
        # 문장은 화면에도 음성에도 남기지 않는다(Issue #37).
        gate = SentenceGate(source)
        stream = getattr(self.backend, "stream_generate", None)
        try:
            if callable(stream):
                for token in stream(LIVE_SYSTEM, prompt):
                    for sentence in gate.feed(token):
                        yield "delta", sentence + " "
            else:  # 스트리밍을 안 하는 백엔드(가짜 포함)는 한 번에 준다
                text = self.backend.generate(LIVE_SYSTEM, prompt)
                for sentence in gate.feed(text):
                    yield "delta", sentence + " "
            answer, dropped, tail = gate.finish()
            for sentence in tail:  # 마지막 문장도 화면에 바로 보낸다
                yield "delta", sentence + " "
            if not answer.strip():
                # 모든 문장이 지어낸 값이었다 — 빈 답을 내지 말고 상태로 알린다.
                if dropped:
                    yield "done", LiveAnswer(
                        question=question,
                        answer="",
                        status="unverified",
                        evidence=evidence,
                        unsupported=dropped,
                        model_called=True,
                        model=getattr(self.backend, "model", "") or "",
                        backend=getattr(self.backend, "name", "") or "",
                    )
                    return
                raise AskRejected("모델이 빈 응답을 주었습니다")
        except (SummaryError, AskRejected):
            raise
        except Exception as exc:  # noqa: BLE001 - 모델 응답 오류를 클라이언트에 알린다
            raise AskRejected(f"답변 모델 오류: {exc}") from exc
        final = LiveAnswer(
            question=question,
            # 모델이 근거 블록의 "[1] (00:00)"을 흉내 내 답에 붙인다 — 화면·TTS
            # 어디에도 숫자로 남기지 않는다(Issue #37 AC-2).
            answer=strip_citations(answer),
            status="answered",
            evidence=evidence,
            unsupported=dropped,
            model_called=True,
            model=getattr(self.backend, "model", "") or "",
            backend=getattr(self.backend, "name", "") or "",
        )
        yield "done", final


__all__ = [
    "AskRejected",
    "LiveAnswer",
    "LiveAnswerer",
    "MODE_CHAT",
    "MODE_EVIDENCE",
    "MODES",
    "build_live_backend",
    "check_answer",
    "normalize_mode",
]
