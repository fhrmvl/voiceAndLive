"""전사 엔진 — faster-whisper(기본)·openai/whisper·whisper.cpp. 모두 로컬·무료."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol

from .config import Settings
from .devices import resolve_device
from .language import ChunkResult
from .media import MediaError
from .words import Word

log = logging.getLogger("voicetotext.engine")

ENGINES = ("faster-whisper", "openai-whisper", "whisper.cpp")


class Engine(Protocol):
    name: str
    device: str

    def available(self) -> bool: ...

    def transcribe(self, wav_path: Path) -> str:
        """16k 모노 wav 한 파일을 전사해 텍스트를 돌려준다."""
        ...

    def transcribe_words(self, wav_path: Path) -> list:
        """단어별 시각까지 돌려준다(없으면 빈 목록)."""
        ...

    def transcribe_chunk(
        self, wav_path: Path, language: str | None = None, hint: str | None = None
    ) -> ChunkResult:
        """텍스트·단어 시각·언어를 한 번에 돌려준다(Issue #8).

        ``hint``는 이 호출에만 쓰는 어휘 힌트다. ``None``이면 생성자에 준 기본
        힌트를 쓴다(``hint=""``은 힌트 없이 전사).
        """
        ...


class FasterWhisperEngine:
    name = "faster-whisper"

    def __init__(
        self,
        model_size: str = "tiny",
        device: str = "auto",
        download_root: str = "",
        hint: str | None = None,
        beam_size: int = 5,
        condition_on_previous_text: bool = False,
        vad_filter: bool = True,
        prompt: str = "",
    ) -> None:
        self._model_size = model_size
        self._download_root = download_root
        self.hint = hint
        self.beam_size = max(1, int(beam_size))
        self.condition_on_previous_text = condition_on_previous_text
        self.vad_filter = vad_filter
        self.prompt = prompt or ""
        self.requested_device = device
        self.device, self.device_reason = resolve_device(device, self.name)
        self._model = None

    def available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            from .models import cached_size_mb

            compute = "float32" if self.device == "cpu" else "default"
            # 캐시에 이미 받아 둔 모델이면 허브를 부르지 않는다(AC-4: 처리 중 외부 호출 0건).
            cached = cached_size_mb(self._model_size, self.name) is not None
            kwargs = {
                "device": self.device,
                "compute_type": compute,
                "local_files_only": cached,
            }
            if self._download_root:
                kwargs["download_root"] = self._download_root
            self._model = WhisperModel(self._model_size, **kwargs)
            log.info(
                "engine loaded",
                extra={
                    "event": "engine_loaded",
                    "engine": self.name,
                    "model": self._model_size,
                    "device": self.device,
                },
            )
        return self._model

    def transcribe(self, wav_path: Path) -> str:
        return self.transcribe_chunk(wav_path).text

    def transcribe_words(self, wav_path: Path) -> list[Word]:
        return self.transcribe_chunk(wav_path).words

    def transcribe_chunk(
        self,
        wav_path: Path,
        language: str | None = None,
        hint: str | None = None,
        *,
        strict: bool = False,
    ) -> ChunkResult:
        """단어 시각과 언어를 한 번의 호출로 받는다(Issue #7·#8).

        ``language=None``이면 faster-whisper가 언어를 스스로 검출하고, 지정하면
        검출을 건너뛰고 그 언어로 전사한다(AC-2). ``hint``는 코드 스위칭 표기를
        살리는 어휘 힌트다(AC-3) — ``""``이면 힌트 없이 전사한다.

        ``strict=True``는 반복 혈상이 나온 구간을 다시 전사할 때 쓴다 — 어휘 힌트를
        빼고 반복·무음 감지 임계값을 엄하게 둔다(실사용에서 힌트가 반복 고리가 됐다).
        """
        model = self._load()
        options = {
            "language": language,
            # 무음 구간을 걷어낸다 — 무음에서 지어내는 출력을 막는다.
            "vad_filter": self.vad_filter,
            "beam_size": self.beam_size,
            "word_timestamps": True,
            # 앞 구간 문맥을 물려받지 않는다 — 한 번 미끄러지면 같은 말을 되풀이한다.
            "condition_on_previous_text": (False if strict else self.condition_on_previous_text),
        }
        if self.prompt and language in (None, "ko", "korean"):
            # 한국어 담화 맥락 — 구두점·문장 경계가 살아난다(내용어는 넣지 않는다).
            options["initial_prompt"] = self.prompt
        if strict:
            # 반복 출력은 압축률·무음 확률로 걸러낸다(faster-whisper 기본 임계값).
            options["compression_ratio_threshold"] = 2.2
            options["no_speech_threshold"] = 0.6
            options["temperature"] = [0.0, 0.2, 0.4, 0.6, 0.8]
        effective = "" if strict else (self.hint if hint is None else hint)
        if effective:
            # 코드 스위칭 표기 유지(Issue #8 AC-3) — 무료·로컬 어휘 힌트.
            options["hotwords"] = effective
        segments, info = model.transcribe(str(wav_path), **options)
        words: list[Word] = []
        texts: list[str] = []
        for seg in segments:
            chunk = seg.text.strip()
            if chunk:
                texts.append(chunk)
            for w in getattr(seg, "words", None) or []:
                text = str(w.word).strip()
                if text:
                    words.append(
                        Word(text, float(w.start), float(w.end), getattr(w, "probability", None))
                    )
        detected_code = getattr(info, "language", None)
        probability = getattr(info, "language_probability", None)
        return ChunkResult(
            text=" ".join(texts).strip(),
            words=words,
            language=language or detected_code,
            language_probability=None if language else probability,
            detected=language is None,
        )


class OpenAIWhisperEngine:
    name = "openai-whisper"

    def __init__(
        self,
        model_size: str = "tiny",
        device: str = "auto",
        download_root: str = "",
        hint: str | None = None,
    ) -> None:
        self._model_size = model_size
        self._download_root = download_root or None
        self.hint = hint
        self.requested_device = device
        self.device, self.device_reason = resolve_device(device, self.name)
        self._model = None

    def available(self) -> bool:
        try:
            import whisper  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self):
        if self._model is None:
            import whisper

            # whisper.load_model은 캐시 파일이 있으면 해시만 확인하고 내려받지 않는다(AC-4).
            self._model = whisper.load_model(
                self._model_size, device=self.device, download_root=self._download_root
            )
            log.info(
                "engine loaded",
                extra={
                    "event": "engine_loaded",
                    "engine": self.name,
                    "model": self._model_size,
                    "device": self.device,
                },
            )
        return self._model

    def transcribe(self, wav_path: Path) -> str:
        return self.transcribe_chunk(wav_path).text

    def transcribe_words(self, wav_path: Path) -> list[Word]:
        return self.transcribe_chunk(wav_path).words

    def transcribe_chunk(
        self, wav_path: Path, language: str | None = None, hint: str | None = None
    ) -> ChunkResult:
        """openai-whisper의 word_timestamps·language 옵션을 쓴다.

        이 엔진은 검출 신뢰도를 주지 않으므로 ``language_probability``는 ``None``이다.
        """
        model = self._load()
        options = {
            "fp16": self.device != "cpu",
            "verbose": False,
            "word_timestamps": True,
        }
        if language:
            options["language"] = language
        effective = self.hint if hint is None else hint
        if effective:
            options["initial_prompt"] = effective
        result = model.transcribe(str(wav_path), **options)
        words: list[Word] = []
        for seg in result.get("segments", []):
            for w in seg.get("words", []) or []:
                text = str(w.get("word", "")).strip()
                if text:
                    words.append(
                        Word(text, float(w["start"]), float(w["end"]), w.get("probability"))
                    )
        detected_code = result.get("language")
        return ChunkResult(
            text=str(result.get("text", "")).strip(),
            words=words,
            language=language or detected_code,
            language_probability=None,
            detected=language is None,
        )


class WhisperCppEngine:
    name = "whisper.cpp"

    def __init__(self, binary: str, model_path: str, device: str = "auto") -> None:
        self._binary = binary
        self._model_path = model_path
        self.requested_device = device
        self.device, self.device_reason = resolve_device(device, self.name)

    def available(self) -> bool:
        return (
            shutil.which(self._binary) is not None
            and bool(self._model_path)
            and Path(self._model_path).exists()
        )

    def transcribe(self, wav_path: Path) -> str:
        return self.transcribe_chunk(wav_path).text

    def transcribe_chunk(
        self, wav_path: Path, language: str | None = None, hint: str | None = None
    ) -> ChunkResult:
        """whisper.cpp CLI를 돌려 텍스트와 검출 언어를 받는다.

        ``-l``을 주지 않으면 whisper.cpp가 언어를 스스로 검출하고 그 결과를
        stderr에 ``auto-detected language: ko`` 꼴로 남긴다(AC-1).
        """
        if not self.available():
            raise MediaError("whisper.cpp 실행 파일이나 모델 파일이 없습니다.")
        with tempfile.TemporaryDirectory() as tmp:
            out_prefix = Path(tmp) / "out"
            command = [
                self._binary,
                "-m", self._model_path,
                "-f", str(wav_path),
                "-nt",              # 타임스탬프 없이
                "-otxt",
                "-of", str(out_prefix),
            ]
            if language:
                command.extend(["-l", language])
            proc = subprocess.run(command, capture_output=True, text=True)
            if proc.returncode != 0:
                raise MediaError(f"whisper.cpp 실패: {proc.stderr.strip()[:200]}")
            text = ""
            txt = out_prefix.with_suffix(".txt")
            if txt.exists():
                text = txt.read_text(encoding="utf-8", errors="replace").strip()
            else:
                text = proc.stdout.strip()
        detected = language or _parse_cpp_language(proc.stderr)
        return ChunkResult(
            text=text,
            words=[],           # 이 엔진은 단어 시각을 주지 않는다
            language=detected,
            language_probability=None,
            detected=language is None,
            words_supported=False,
        )


_CPP_LANGUAGE = re.compile(r"auto-detected language:\s*([a-z]{2,3})", re.IGNORECASE)


def _parse_cpp_language(stderr: str) -> str | None:
    """whisper.cpp stderr에서 검출 언어를 꺼낸다. 없으면 ``None``."""
    match = _CPP_LANGUAGE.search(stderr or "")
    return match.group(1).lower() if match else None


def _hint(settings: Settings) -> str | None:
    """설정에서 어휘 힌트 문자열을 만든다(Issue #8 AC-3)."""
    from .hints import build_hint, parse_hints

    return build_hint(parse_hints(settings.language_hints))


def build_engine(settings: Settings, factories: dict | None = None) -> Engine:
    """설정에 맞는 엔진을 고르고, 못 쓰면 대체 엔진으로 넘어간다.

    ``factories``는 시험용 주입점이다. 넘기지 않으면 실제 엔진 생성기를 쓴다.
    """
    factories = factories or {
        "faster-whisper": lambda: FasterWhisperEngine(
            settings.model_size,
            settings.device,
            settings.download_root,
            _hint(settings),
            beam_size=settings.whisper_beam_size,
            condition_on_previous_text=settings.whisper_condition_on_previous_text,
            vad_filter=settings.whisper_vad_filter,
            prompt=settings.whisper_prompt,
        ),
        "openai-whisper": lambda: OpenAIWhisperEngine(
            settings.model_size, settings.device, settings.download_root, _hint(settings)
        ),
        "whisper.cpp": lambda: WhisperCppEngine(
            settings.whisper_cpp_bin, settings.whisper_cpp_model, settings.device
        ),
    }
    order = [settings.engine] + [name for name in ENGINES if name != settings.engine]
    errors: list[str] = []
    for name in order:
        factory = factories.get(name)
        if factory is None:
            errors.append(f"{name}: 알 수 없는 엔진")
            continue
        try:
            engine = factory()
        except ValueError as exc:  # 장치를 쓸 수 없음
            errors.append(f"{name}: {exc}")
            continue
        if engine.available():
            if name != settings.engine:
                log.warning(
                    "engine fallback",
                    extra={"event": "engine_fallback", "requested": settings.engine, "used": name},
                )
            log.info(
                "engine selected",
                extra={"event": "engine_selected", "engine": name, "device": engine.device},
            )
            return engine
        errors.append(f"{name}: 설치되지 않음")
    raise MediaError(
        "사용할 수 있는 전사 엔진이 없습니다. faster-whisper 또는 openai-whisper를 설치하거나 "
        "whisper.cpp 실행 파일과 모델(VT_WHISPER_CPP_BIN·VT_WHISPER_CPP_MODEL)을 지정하세요. "
        f"시도: {'; '.join(errors)}"
    )
