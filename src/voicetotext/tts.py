"""로컬 TTS — 회의 중 질문에 음성으로 답하기(Issue #27).

음성은 **이 컴퓨터에서** 합성된다. 기본 엔진은 macOS ``say``(한국어 음성
포함)이고, ``VT_TTS_URL``로 이 컴퓨터의 TTS 서버(POST text → WAV)를 지정할
수 있다. 원격 주소를 지정하면 합성을 보내기 **전에** 거절한다(AC-3) —
답변 텍스트가 밖으로 나가지 않는다.

합성 실패는 호출자에게 예외로 전달되고, 호출하는 쪽이 텍스트 답변을 유지
한다(AC-2) — TTS는 강화이지 필수 경로가 아니다.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlparse

# 합성할 텍스트 상한(답변은 문단 길다). 넘으면 합성을 하지 않는다.
DEFAULT_MAX_CHARS = 2_000
# say·afconvert에 주는 시간 상한(초) — 걸리면 실패로 보고 텍스트를 유지한다.
_COMMAND_TIMEOUT_S = 30.0


class TTSError(RuntimeError):
    """음성 합성을 할 수 없을 때(엔진 없음, 실패, 비로컬 주소)."""


def check_tts_url(url: str) -> str:
    """TTS 서버 주소가 이 컴퓨터를 가리키는지 확인한다(AC-3)."""
    raw = (url or "").strip()
    host = (urlparse(raw).hostname or "").strip().lower()
    if host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}:
        raise TTSError(
            f"TTS 서버는 이 컴퓨터 주소여야 합니다: {raw} — 답변을 외부로 보내지 않습니다"
        )
    return raw.rstrip("/")


def tts_available(settings) -> bool:
    """합성할 수 있는 로컬 경로가 있는가.

    ``VT_TTS_URL``이 있으면 그 주소(로컬 확인은 ``build_tts``에서), 아니면
    macOS ``say``(darwin)를 쓴다. 둘 다 아니면 꺼진 것이다.
    """
    if (getattr(settings, "tts_url", "") or "").strip():
        return True
    return _say_binary() is not None


def _say_binary() -> str | None:
    return shutil.which("say")


def synthesize_say(text: str, *, voice: str | None = None) -> bytes:
    """macOS ``say`` + ``afconvert``로 WAV(16kHz 모노 PCM16)를 만든다.

    22.05kHz AIFF를 16kHz WAV로 바꾼다 — 플레이어는 무엇이든 되지만 16kHz
    WAV로 통일하면 브라우저 재생이 단순하다.
    """
    say = _say_binary()
    if say is None:
        raise TTSError("say(로컬 TTS)가 이 컴퓨터에 없습니다")
    afconvert = shutil.which("afconvert")
    if afconvert is None:
        raise TTSError("afconvert(WAV 변환)가 이 컴퓨터에 없습니다")
    with tempfile.TemporaryDirectory() as tmp:
        aiff = Path(tmp) / "out.aiff"
        wav = Path(tmp) / "out.wav"
        cmd = [say, "-v", voice, text, "-o", str(aiff)] if voice else [say, text, "-o", str(aiff)]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=_COMMAND_TIMEOUT_S)
            subprocess.run(
                [afconvert, "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)],
                check=True,
                capture_output=True,
                timeout=_COMMAND_TIMEOUT_S,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            raise TTSError(f"로컬 TTS 합성에 실패했습니다: {exc}") from exc
        return wav.read_bytes()


def build_tts(settings):
    """설정으로 합성 함수 ``fn(text) -> bytes(WAV)``을 만든다.

    ``VT_TTS_URL``이 있으면 그 서버의 POST에 텍스트를 보내 WAV를 받고,
    아니면 macOS ``say``를 쓴다. 비로컬 주소는 여기서(요청 전에) 거절한다.
    """
    url = (getattr(settings, "tts_url", "") or "").strip()
    if url:
        check_tts_url(url)  # AC-3: 원격이면 여기서 멈춘다 — 합성 요청 0건

        def remote(text: str) -> bytes:
            import httpx

            try:
                response = httpx.post(
                    url,
                    json={"text": text},
                    headers={"content-type": "application/json"},
                    timeout=_COMMAND_TIMEOUT_S,
                )
            except httpx.HTTPError as exc:
                raise TTSError(f"TTS 서버 요청에 실패했습니다: {exc}") from exc
            if response.status_code != 200:
                raise TTSError(f"TTS 서버가 {response.status_code}를 돌려주었습니다")
            return response.content

        return remote

    voice = (getattr(settings, "tts_voice", "") or "").strip() or None
    return lambda text: synthesize_say(text, voice=voice)


def store_audio(settings, data: bytes) -> str:
    """합성 WAV를 보관함에 두고 그 경로의 URL을 돌려준다(AC-1).

    data_dir/tts/<id>.wav — data_dir은 work_dir과 달리 지우지 않는 보관함
    (편집본·공유 파일과 같은 장소).
    """
    folder = Path(settings.data_dir) / "tts"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.wav"
    path.write_bytes(data)
    return f"/files/tts/{path.name}"
