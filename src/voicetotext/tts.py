"""로컬 TTS — 회의 중 질문에 음성으로 답하기(Issue #27).

음성은 **이 컴퓨터에서** 합성된다. 기본 엔진은 macOS ``say``(한국어 음성
포함)이고, ``VT_TTS_URL``로 이 컴퓨터의 TTS 서버(POST text → WAV)를 지정할
수 있다. 원격 주소를 지정하면 합성을 보내기 **전에** 거절한다(AC-3) —
답변 텍스트가 밖으로 나가지 않는다.

합성 실패는 호출자에게 예외로 전달되고, 호출하는 쪽이 텍스트 답변을 유지
한다(AC-2) — TTS는 강화이지 필수 경로가 아니다.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

# 합성할 텍스트 상한(답변은 문단 길다). 넘으면 합성을 하지 않는다.
DEFAULT_MAX_CHARS = 2_000
# say·afconvert에 주는 시간 상한(초) — 걸리면 실패로 보고 텍스트를 유지한다.
_COMMAND_TIMEOUT_S = 30.0
# 음성 탐지(Issue #28) — 이 크기(16kHz PCM16 WAV)보다 작은 결과는 "소리가
# 없는 침묵"으로 본다(2026-11-30 실측: 고장 난 say 한국어 음성은 4800바이트
# =약 0.15초, 정상은 수만 바이트). 8000바이트(약 0.25초)로 구분한다.
PROBE_MIN_BYTES = 8_000
# 탐지를 한 언어에서 시도할 음성 수 상한 — 다 못 하면 실패(텍스트 답변).
PROBE_MAX_VOICES = 10
# 탐지 실패를 기억해 두는 시간(초) — 모든 음성이 침묵인 기종에서 매 요청마다
# 다시 탐지(수 초)하는 것을 막는다. 성공은 무기한 기억한다.
PROBE_FAIL_TTL_S = 300.0
# 탐지에 쓰는 짧은 문장(언어에 맞게 고른다).
_PROBE_TEXT = {"ko": "안녕하세요. 음성 확인입니다.", "en": "Hello. Voice check."}


class TTSError(RuntimeError):
    """음성 합성을 할 수 없을 때(엔진 없음, 실패, 비로컬 주소)."""


def split_sentences(text: str) -> list[str]:
    """텍스트를 TTS 단위(문장)로 나눈다(Issue #32).

    마침표 계열(.!?…~。)뒤 공백·개행으로 먼저 나눈다. 그래서 안 쪼개지면
    쉼표 계열(, , ;)에서 두 번째로 자른다 — 첫 청이 빨라져야 하므로
    마침표가 없는 긴 답도 최대한 앞단으로 끊는다.
    """
    text = (text or "").strip()
    if not text:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?…~。])\s+|\n+", text) if p.strip()]
    if len(parts) < 2:
        parts = [p.strip() for p in re.split(r"(?<=,|,|;|;)\s+", text) if p.strip()]
    return parts or [text]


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


def _lang_from_text(text: str) -> str:
    """텍스트가 어느 언어인지 짧은 단서로 골라낸다.

    한글(가/힣)이 하나라도 있으면 한국어, 아니면 영어로 둔다 — 이 기종의 say
    음성 후보를 고르는 데는 이 정도면 충분하다(복합 문장도 한글 포함이면
    한국어 음성으로 합성하는 쪽이 자연스럽다).
    """
    return "ko" if re.search(r"[\uac00-\ud7a3]", text or "") else "en"


def list_say_voices(lang: str) -> list[str]:
    """``say -v ?``에서 언어에 맞는 say 음성 이름 목록을 돌려준다.

    각 줄은 ``이름 (국명)   xx_XX  # ...`` 모양이다. 언어 코드는 두 번째
    칸이므로 이름 안에 공백·괄호가 있어도 잘린다. say가 없으면 빈 목록.
    """
    say = _say_binary()
    if say is None:
        return []
    want = f"{lang}_"
    try:
        out = subprocess.run(
            [say, "-v", "?"], check=True, capture_output=True, text=True, timeout=_COMMAND_TIMEOUT_S
        ).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return []
    names = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 2 or not parts[1].startswith(want):
            continue
        names.append(parts[0])
    return names


def _probe_voice(say_fn, voice: str, lang: str) -> bool:
    """한 음성이 실제 소리를 내는지 짧은 문장으로 확인한다."""
    data = say_fn(_PROBE_TEXT.get(lang, _PROBE_TEXT["en"]), voice=voice)
    return len(data) >= PROBE_MIN_BYTES


class VoiceProbe:
    """사용할 수 있는 say 음성을 한 번만 찾아 기억한다(Issue #28).

    합성을 요청할 때 언어별 후보를 순서대로 짧은 문장으로 시도하고, 실제
    소리가(16kHz WAV로 ``PROBE_MIN_BYTES`` 이상)나는 음성을 골라 기억한다.
    성공은 무기한, 실패는 ``PROBE_FAIL_TTL_S``만 기억한다 — 모든 음성이
    침묵인 기종에서 매 요청마다 수 초씩 재탐지하지 않으려면(AC-3), 그래도
    음성 파일이 나중에 설치·수정되면 다시 시도한다.

    ``say_fn``이 주입 가능해서(인수) 테스트가 실제 say를 부르지 않고
    침묵/성패를 시뮬레이션한다.
    """

    def __init__(self, say_fn=None, list_fn=None):
        self._say = say_fn or synthesize_say
        self._list = list_fn or list_say_voices
        self._good: dict[str, str] = {}  # 언어 → 동작하는 음성
        self._failed_at: dict[str, float] = {}  # 언어 → 실패 시각(시간)

    def _expired(self, lang: str) -> bool:
        failed_at = self._failed_at.get(lang)
        if failed_at is None:
            return False
        return time.monotonic() - failed_at > PROBE_FAIL_TTL_S

    def pick(self, lang: str) -> str:
        """이 언어로 소리를 낼 say 음성을 돌려준다(없으면 TTSError).

        이미 찾은 것이 있으면 그대로 쓰고(재탐지 0), 아직 없으면 후보를
        순서대로 시도한다. 모두 침묵이면 TTSError — 호출자가 텍스트 답변을
        유지하는 기존 경로로 떨어진다.
        """
        good = self._good.get(lang)
        if good is not None:
            return good
        if not self._expired(lang) and lang in self._failed_at:
            raise TTSError(
                f"{lang} 음성으로 소리를 낼 say 음성이 이 컴퓨터에 없습니다 — 텍스트로만 답합니다"
            )
        candidates = self._list(lang)
        tried = 0
        for voice in candidates:
            if tried >= PROBE_MAX_VOICES:
                break
            tried += 1
            try:
                if _probe_voice(self._say, voice, lang):
                    self._good[lang] = voice
                    self._failed_at.pop(lang, None)
                    return voice
            except TTSError:
                continue
        self._failed_at[lang] = time.monotonic()
        raise TTSError(
            f"{lang} 음성으로 소리를 낼 say 음성이 이 컴퓨터에 없습니다 — 텍스트로만 답합니다"
        )


def _default_probe():
    """공용 say 음성 탐지기(이 모듈 하나) — 매 요청마다 새로 만들지 않는다.

    api의 합성 경로(WS ask·REST)가 다 이 함수를 쓰므로, 한 번 탐지한 음성을
    같은 프로세스 안에서 계속 쓴다(AC-3). 테스트는 ``tts._default_probe``를
    대체한다.
    """
    global _PROBE
    if _PROBE is None:
        _PROBE = VoiceProbe()
    return _PROBE


_PROBE: VoiceProbe | None = None


def _pick_voice_for(text: str) -> str:
    """합성할 say 음성을 골라준다 — 지정 음성이 없었을 때만.

    텍스트 언어(한글 포함이면 ko)로 동작하는 음성을 공용 프로브가 찾아
    준다. 없으면 TTSError — 호출하는 합성 경로는 그대로 실패(텍스트 답변
    유지)한다.
    """
    return _default_probe().pick(_lang_from_text(text))


def build_tts(settings):
    """설정으로 합성 함수 ``fn(text) -> bytes(WAV)``을 만든다.

    ``VT_TTS_URL``이 있으면 그 서버의 POST에 텍스트를 보내 WAV를 받고,
    아니면 macOS ``say``를 쓴다. 비로컬 주소는 여기서(요청 전에) 거절한다.

    say 경로에서 ``VT_TTS_VOICE``로 음성을 명시했다면 운영자 선택이므로
    그대로 쓰고(탐지 0), 명시하지 않았다면 그 언어로 소리를 내는 say 음성을
    자동으로 찾아 쓴다(Issue #28) — 이 기종처럼 일부 한국어 음성이 침묵을
    내는 경우에 대비한 것이다.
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
    if voice:
        return lambda text: synthesize_say(text, voice=voice)

    def local_auto(text: str) -> bytes:
        return synthesize_say(text, voice=_pick_voice_for(text))

    return local_auto


def store_audio(settings, data: bytes) -> str:
    """합성 WAV를 보관함에 두고 그 경로의 URL을 돌려준다(#27 AC-1).

    data_dir/tts/<id>.wav — data_dir은 work_dir과 달리 지우지 않는 보관함
    (편집본·공유 파일과 같은 장소). #29에서 그 반대의 관리가 들어왔다:
    보관함 안 TTS 파일만 파일 수(``tts_max_files``)·용량(``tts_max_mb``)
    상한 안에서 오래된 것부터 정리한다.

    방금 저장한 파일은 정리 대상에서 뺀다(AC-2) — URL을 돌려주면 그 파일을
    지워두는 일은 없어야 한다. 삭제 실패는 합성을 막지 않는다(AC-3): TTS는
    보조 경로다.
    """
    folder = Path(settings.data_dir) / "tts"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.wav"
    path.write_bytes(data)
    _prune(folder, keep=path, max_files=getattr(settings, "tts_max_files", 0) or 0,
           max_bytes=int((getattr(settings, "tts_max_mb", 0.0) or 0.0) * 1_048_576))
    return f"/files/tts/{path.name}"


def _prune(folder: Path, *, keep: Path | None, max_files: int, max_bytes: int) -> None:
    """TTS 보관함에서 오래된 WAV를 지워 상한 아래로 맞춘다(#29 AC-1).

    최신순으로 ``keep``(방금 쓴 파일, AC-2)과 상한 분을 남기고 나머지부터
    지운다. 어떤 파일이든 지우기 실패하면 그 파일을 **건너뛰고** 계속한다
    (AC-3): 보관함 정리가 합성을 멈추게 해선 안 된다.
    """
    if max_files <= 0 and max_bytes <= 0:
        return
    try:
        files = [
            p
            for p in folder.glob("*.wav")
            if p.is_file() and p != keep
        ]
        files.sort(key=lambda p: (p.stat().st_mtime if p.exists() else 0.0), reverse=True)
    except OSError:
        return
    if not files:
        return

    def _sizes(paths):
        total = 0
        for p in paths:
            try:
                total += p.stat().st_size
            except OSError:
                continue
        return total

    def _would_exceed(p):
        if max_files and len(kept) + 1 > max_files:
            return True
        if max_bytes:
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            return _sizes(kept) + size > max_bytes
        return False

    try:
        kept: list[Path] = [keep] if keep is not None and keep.exists() else []
        for p in files:
            if _would_exceed(p):
                try:
                    p.unlink()
                except OSError:
                    continue  # AC-3: 지울 수 없으면 남겨 둔다 — 합성은 이미 성공
            else:
                kept.append(p)
    except OSError:
        # AC-3: 정리 과정 어디에서든 실패해도 합성(이미 완료)은 살린다.
        pass
