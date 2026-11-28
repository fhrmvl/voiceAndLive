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

    def as_dict(self) -> dict:
        return {
            "segment_id": self.segment_id,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
        }


@dataclass
class StreamSession:
    session_id: str
    created_at: float = field(default_factory=time.time)
    segments: list[Segment] = field(default_factory=list)
    offset: float = 0.0
    interim: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add_segment(self, start: float, end: float, text: str) -> Segment:
        seg = Segment(
            segment_id=uuid.uuid4().hex[:12],
            start=self.offset + start,
            end=self.offset + end,
            text=text.strip(),
        )
        with self.lock:
            self.segments.append(seg)
        return seg

    def transcript(self) -> str:
        with self.lock:
            return " ".join(s.text for s in self.segments if s.text).strip()

    def as_dict(self) -> dict:
        with self.lock:
            return {
                "session_id": self.session_id,
                "segments": [s.as_dict() for s in self.segments],
                "text": " ".join(s.text for s in self.segments if s.text).strip(),
            }


class SessionStore:
    """세션 저장소 — 프로세스 안에서 session_id로 이어진다."""

    def __init__(self) -> None:
        self._sessions: dict[str, StreamSession] = {}
        self._lock = threading.Lock()

    def get_or_create(self, session_id: str | None) -> StreamSession:
        with self._lock:
            if session_id and session_id in self._sessions:
                return self._sessions[session_id]
            sid = session_id or uuid.uuid4().hex
            session = StreamSession(session_id=sid)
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

    def feed(self, pcm: bytes) -> list[Segment]:
        """오디오 청크를 넣고 이번에 확정된 세그먼트 목록을 돌려준다."""
        finished: list[Segment] = []
        with self._lock:
            for utterance in self.vad.feed(pcm):
                finished.append(self._commit(utterance))
        return finished

    def interim(self, min_seconds: float = 0.4, interval: float = 0.5) -> str | None:
        """말하는 중이면 지금까지의 오디오를 전사해 부분 전사문을 만든다(AC-1)."""
        now = time.time()
        with self._lock:
            if now - self._last_interim_at < interval:
                return None
            pcm = self.vad.pending()
            if not pcm or len(pcm) < int(min_seconds * SAMPLE_RATE) * 2:
                return None
            self._last_interim_at = now
        text = self._transcribe(pcm)
        self.session.interim = text
        return text

    def flush(self) -> list[Segment]:
        """세션을 끝낼 때 남은 오디오를 확정한다."""
        with self._lock:
            tail = self.vad.flush()
            if tail is None:
                return []
            return [self._commit(tail)]

    def _commit(self, utterance: Utterance) -> Segment:
        text = self._transcribe(utterance.pcm)
        return self.session.add_segment(utterance.start, utterance.end, text)

    def _transcribe(self, pcm: bytes) -> str:
        if not pcm:
            return ""
        with tempfile.TemporaryDirectory() as tmp:
            wav = _write_wav(pcm, Path(tmp) / "utterance.wav")
            return self.engine.transcribe(wav)


__all__ = [
    "SAMPLE_RATE",
    "Segment",
    "SessionStore",
    "StreamSession",
    "StreamTranscriber",
]
