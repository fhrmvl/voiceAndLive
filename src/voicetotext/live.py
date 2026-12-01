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

from dataclasses import dataclass, field

from .ask import SentenceGate, clean_korean, evidence_block, rank_segments, strip_citations
from .config import Settings
from .summarize import SummaryError, build_summarizer

# 스트리밍이므로 JSON 형식을 요구하지 않는다 — 답을 바로 쓰게 하면 토큰이
# 나왔을 때 그 자리에서 보여 줄 수 있다.
LIVE_SYSTEM = (
    "당신은 회의 내용을 들으며 질문에 답하는 도우미다. 주어진 근거 문장에 적힌 "
    "내용만 쓰고, 모르면 모른다고 쓴다. JSON 없이 답만 바로 쓴다."
)

LIVE_PROMPT = """아래는 지금 진행 중인 회의에서 말해진 문장들(근거)이다.
근거에 있는 말만으로 한두 문장으로 답한다. 질문이 회의 중에 나온 것이면 그것을
알려 주고, 근거에 답이 없으면 "아직 회의에서 정해지지 않았습니다"라고 답한다.
근거에 없는 숫자·이름은 지어내지 않는다.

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
    "당신은 사용자와 음성으로 대화하는 상대다. 자연스러운 구어로 한두 문장만 "
    "답한다. 모르면 모른다고 말하고, 없는 사실을 지어내지 않는다. "
    "JSON 없이 말하듯이 바로 쓴다."
)

CHAT_PROMPT = """아래는 지금까지 나눈 대화다.
{history}

사용자가 방금 한 말: {question}

말하듯이 한두 문장으로 답한다."""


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
        }


def check_answer(answer: str, evidence: list[dict]) -> list[str]:
    """답에 근거에 없는 고유 명사가 섞였는지 검사한다(#17의 인용 검사 재사용)."""
    from .summarize import unsupported_terms

    source = "\n".join(str(item.get("text", "")) for item in evidence)
    return unsupported_terms(answer, source)


class LiveAnswerer:
    """확정 세그먼트로 근거를 고르고, 모델을 **스트리밍**으로 받는다."""

    def __init__(self, backend, *, evidence_limit: int = 5) -> None:
        self.backend = backend
        self.evidence_limit = max(1, int(evidence_limit))

    def pick_evidence(self, question: str, segments: list[dict]) -> list[dict]:
        """세션의 확정 세그먼트에서 질문과 겹치는 것을 골라 근거로 만든다."""
        return rank_segments(question, segments, limit=self.evidence_limit)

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
        past = []
        for turn in (history or [])[-8:]:  # 최근 몇 마디만 준다 — 작은 모델의 한계
            who = "사용자" if turn.get("role") == "user" else "나"
            text = str(turn.get("text", "") or "").strip()
            if text:
                past.append(f"{who}: {text}")
        prompt = CHAT_PROMPT.format(
            history="\n".join(past) if past else "(아직 없음)", question=question
        )
        parts: list[str] = []
        stream = getattr(self.backend, "stream_generate", None)
        try:
            if callable(stream):
                for token in stream(CHAT_SYSTEM, prompt):
                    parts.append(token)
                    yield "delta", token
            else:
                parts.append(self.backend.generate(CHAT_SYSTEM, prompt))
        except SummaryError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AskRejected(f"답변 모델 오류: {exc}") from exc
        answer = clean_korean(strip_citations("".join(parts)))
        if not answer.strip():
            raise AskRejected("모델이 빈 응답을 주었습니다")
        yield "done", LiveAnswer(
            question=question,
            answer=answer,
            status="answered",
            evidence=[],
            model_called=True,
            model=getattr(self.backend, "model", "") or "",
            backend=getattr(self.backend, "name", "") or "",
        )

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
