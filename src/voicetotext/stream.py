"""실시간 전사 세션 — WebSocket으로 받은 오디오를 발화 단위로 잘라 전사한다.

세션은 클라이언트가 보낸 ``session_id``로 이어진다. 확정 전사문은 서버에 남으므로
연결이 끊겼다 다시 붙어도 같은 ``session_id``로 이어 받을 수 있다(AC-3).
"""

from __future__ import annotations

import tempfile
import threading
import time
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from .config import Settings
from .vad import SAMPLE_RATE, Utterance, Vad, build_vad

if TYPE_CHECKING:
    from .engine import Engine


@dataclass
class Segment:
    """확정된 발화 한 덩어리."""

    segment_id: str
    start: float
    end: float
    text: str
    language: str | None = None

    def as_dict(self) -> dict:
        data = {
            "segment_id": self.segment_id,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
        }
        if self.language:
            data["language"] = self.language
        return data


@dataclass
class StreamSession:
    session_id: str
    created_at: float = field(default_factory=time.time)
    segments: list[Segment] = field(default_factory=list)
    offset: float = 0.0
    interim: str = ""
    # 세션에서 정한 언어 — 첫 발화에서 검출하고 이후 고정한다(Issue #8)
    language: str | None = None
    language_probability: float | None = None
    requested_language: str | None = None
    detection_skipped: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add_segment(self, start: float, end: float, text: str, language: str | None = None) -> Segment:
        seg = Segment(
            segment_id=uuid.uuid4().hex[:12],
            start=self.offset + start,
            end=self.offset + end,
            text=text.strip(),
            language=language,
        )
        with self.lock:
            self.segments.append(seg)
        return seg

    def transcript(self) -> str:
        with self.lock:
            return " ".join(s.text for s in self.segments if s.text).strip()

    def as_dict(self) -> dict:
        from .language import language_info

        info = language_info(
            self.requested_language if self.detection_skipped else None,
            None if self.detection_skipped else self.language,
            self.language_probability,
        )
        if self.detection_skipped:
            info.code = self.requested_language
        info_dict = info.as_dict()
        info_dict["language"] = self.language or self.requested_language
        info_dict["language_name"] = info_dict["language_name"] or None
        with self.lock:
            return {
                "session_id": self.session_id,
                "segments": [s.as_dict() for s in self.segments],
                "text": " ".join(s.text for s in self.segments if s.text).strip(),
                **info_dict,
            }


class SessionStore:
    """세션 저장소 — 프로세스 안에서 session_id로 이어진다."""

    def __init__(self) -> None:
        self._sessions: dict[str, StreamSession] = {}
        self._lock = threading.Lock()

    def get_or_create(self, session_id: str | None, language: str | None = None) -> StreamSession:
        with self._lock:
            if session_id and session_id in self._sessions:
                return self._sessions[session_id]
            sid = session_id or uuid.uuid4().hex
            session = StreamSession(session_id=sid, requested_language=language)
            session.detection_skipped = language is not None
            session.language = language
            self._sessions[sid] = session
            return session

    def get(self, session_id: str) -> StreamSession | None:
        with self._lock:
            return self._sessions.get(session_id)

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()


def _write_wav(pcm: bytes, path: Path, sample_rate: int = SAMPLE_RATE) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm)
    return path


class StreamTranscriber:
    """오디오 바이트를 받아 발화 단위로 전사하고 확정·부분 세그먼트를 돌려준다."""

    def __init__(
        self,
        session: StreamSession,
        engine: "Engine",
        settings: Settings,
        vad: Vad | None = None,
    ) -> None:
        self.session = session
        self.engine = engine
        self.settings = settings
        self.vad = vad or build_vad(settings.vad)
        self._lock = threading.Lock()
        self._last_interim_at = 0.0
        # 부분 전사 앞부분 캐시(Issue #22) — 발화가 길어져도 끝 구간만 다시 전사한다.
        self._interim_lock = threading.Lock()
        self._head_pieces: list[str] = []
        self._head_len = 0

    def feed(self, pcm: bytes) -> list[Segment]:
        """오디오 청크를 넣고 이번에 확정된 세그먼트 목록을 돌려준다."""
        finished: list[Segment] = []
        with self._lock:
            for utterance in self.vad.feed(pcm):
                finished.append(self._commit(utterance))
                self._reset_interim_head()
        return finished

    def _reset_interim_head(self) -> None:
        """발화가 끝났으니 부분 전사 캐시를 비린다."""
        self._head_len = 0
        self._head_pieces = []

    def interim(
        self,
        min_seconds: float = 0.4,
        interval: float = 0.5,
        window_seconds: float | None = None,
    ) -> str | None:
        """말하는 중이면 부분 전사문을 만든다(AC-1).

        발화가 길어질 때 **쌓인 오디오 전체를 다시 전사하지 않는다**(Issue #22).
        끝 ``window_seconds`` 구간만 매번 전사하고, 그보다 앞은 같은 크기 조각으로
        한 번씩만 전사해 둔다. 그래서 한 번의 비용이 발화 길이가 아니라 창 길이에
        비례한다(17초 발화에서 2.4초까지 늘던 것이 1초 안으로 들어온다).
        """
        now = time.time()
        window = int(
            (window_seconds if window_seconds is not None else self.settings.stream_interim_window_seconds)
            * SAMPLE_RATE
        ) * 2
        window = max(window, int(SAMPLE_RATE * 2))  # 최소 1초
        with self._lock:
            if now - self._last_interim_at < interval:
                return None
            pcm = self.vad.pending()
            if not pcm or len(pcm) < int(min_seconds * SAMPLE_RATE) * 2:
                return None
            # 간격은 **전사가 끝난 시각**에서 잰다. 시작 시각으로 재면 전사가
            # 간격보다 오래 걸릴 때 쉬지 않고 돌아 오디오보다 빨리 계산이 쌓인다.
            self._last_interim_at = now
        with self._interim_lock:
            head_len = max(0, len(pcm) - window)
            # 앞부분은 창 크기 조각으로 잘라 한 번씩만 전사한다.
            # 한 번의 호출에서 전사는 **한 번만** 한다 — 조각과 꼬리를 같은 호출에서
            # 둘 다 전사하면 그 호출이 두 배(실측 1.3초)로 늘어난다(Issue #22 AC-3).
            moved = False
            if self._head_len + window <= head_len:
                piece = pcm[self._head_len : self._head_len + window]
                self._head_pieces.append(self._transcribe(piece)[0])
                self._head_len += window
                moved = True
            if moved:
                text = " ".join(part for part in self._head_pieces if part).strip()
            else:
                tail_text = self._transcribe(pcm[self._head_len :])[0]
                text = " ".join(part for part in (*self._head_pieces, tail_text) if part).strip()
        self.session.interim = text
        self._last_interim_at = time.time()
        return text

    def flush(self) -> list[Segment]:
        """세션을 끝낼 때 남은 오디오를 확정한다."""
        with self._lock:
            self._reset_interim_head()
            tail = self.vad.flush()
            if tail is None:
                return []
            return [self._commit(tail)]

    def _commit(self, utterance: Utterance) -> Segment:
        text, language, probability = self._transcribe(utterance.pcm)
        self._pin_language(language, probability)
        return self.session.add_segment(
            utterance.start, utterance.end, text, self.session.language or language
        )

    def _pin_language(self, language: str | None, probability: float | None) -> None:
        """세션 첫 발화에서 정한 언어를 이후 발화에 고정한다(Issue #8).

        사용자가 언어를 지정했으면 검출하지 않으므로 아무것도 하지 않는다.
        """
        if self.session.detection_skipped or not language:
            return
        with self.session.lock:
            if self.session.language is None:
                self.session.language = language
                self.session.language_probability = probability

    def _transcribe(self, pcm: bytes) -> tuple[str, str | None, float | None]:
        if not pcm:
            return "", None, None
        with tempfile.TemporaryDirectory() as tmp:
            wav = _write_wav(pcm, Path(tmp) / "utterance.wav")
            # 세션 언어가 정해졌으면 그 언어로 전사한다(검출 생략).
            language = self.session.language
            method = getattr(self.engine, "transcribe_chunk", None)
            if method is not None:
                result = method(wav, language)
                probability = result.language_probability if result.detected else None
                return result.text, result.language or language, probability
            return self.engine.transcribe(wav), language, None


__all__ = [
    "SAMPLE_RATE",
    "Segment",
    "SessionStore",
    "StreamSession",
    "StreamTranscriber",
]
