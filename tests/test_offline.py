"""AC-4: 모델을 받아 둔 뒤에는 전사 중 외부로 나가지 않는다."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from voicetotext.config import Settings
from voicetotext.engine import build_engine
from voicetotext.models import cached_size_mb


def _tone(path: Path, seconds: float = 1.0) -> Path:
    import subprocess

    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"sine=frequency=300:duration={seconds}",
            "-ac", "1", "-ar", "16000", str(path),
        ],
        check=True,
    )
    return path


@pytest.mark.skipif(
    cached_size_mb("tiny", "faster-whisper") is None,
    reason="tiny 모델이 캐시에 없다(먼저 한 번 받아야 한다)",
)
def test_offline_transcription_makes_no_outbound_connection(tmp_path, monkeypatch):
    """AC-4: 캐시된 모델로 전사할 때 외부 연결 시도가 0건이다."""
    wav = _tone(tmp_path / "tone.wav")

    outbound: list[str] = []
    real_connect = socket.socket.connect

    def guarded(self, address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else str(address)
        if isinstance(host, str) and not (
            host.startswith("127.") or host in {"::1", "localhost"}
        ):
            outbound.append(host)
            raise OSError(f"외부 연결 차단: {host}")
        return real_connect(self, address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    engine = build_engine(Settings(engine="faster-whisper", model_size="tiny", device="cpu"))
    text = engine.transcribe(wav)
    monkeypatch.undo()

    assert outbound == [], f"외부 연결이 있었다: {outbound[:3]}"
    assert isinstance(text, str)
