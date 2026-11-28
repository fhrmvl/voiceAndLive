"""전사 엔진 — faster-whisper(기본)·openai/whisper·whisper.cpp. 모두 로컬·무료."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol

from .config import Settings
from .devices import resolve_device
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


class FasterWhisperEngine:
    name = "faster-whisper"

    def __init__(self, model_size: str = "tiny", device: str = "auto", download_root: str = "") -> None:
        self._model_size = model_size
        self._download_root = download_root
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
        model = self._load()
        segments, _info = model.transcribe(str(wav_path), vad_filter=False, beam_size=1)
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()

    def transcribe_words(self, wav_path: Path) -> list[Word]:
        """faster-whisper의 word_timestamps로 단어별 시각을 받는다."""
        model = self._load()
        segments, _info = model.transcribe(
            str(wav_path), vad_filter=False, beam_size=1, word_timestamps=True
        )
        words: list[Word] = []
        for seg in segments:
            for w in getattr(seg, "words", None) or []:
                text = str(w.word).strip()
                if text:
                    words.append(
                        Word(text, float(w.start), float(w.end), getattr(w, "probability", None))
                    )
        return words


class OpenAIWhisperEngine:
    name = "openai-whisper"

    def __init__(self, model_size: str = "tiny", device: str = "auto", download_root: str = "") -> None:
        self._model_size = model_size
        self._download_root = download_root or None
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
        model = self._load()
        result = model.transcribe(str(wav_path), fp16=self.device != "cpu", verbose=False)
        return str(result.get("text", "")).strip()

    def transcribe_words(self, wav_path: Path) -> list[Word]:
        """openai-whisper의 word_timestamps 옵션을 쓴다."""
        model = self._load()
        result = model.transcribe(
            str(wav_path),
            fp16=self.device != "cpu",
            verbose=False,
            word_timestamps=True,
        )
        words: list[Word] = []
        for seg in result.get("segments", []):
            for w in seg.get("words", []) or []:
                text = str(w.get("word", "")).strip()
                if text:
                    words.append(
                        Word(text, float(w["start"]), float(w["end"]), w.get("probability"))
                    )
        return words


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
        if not self.available():
            raise MediaError("whisper.cpp 실행 파일이나 모델 파일이 없습니다.")
        with tempfile.TemporaryDirectory() as tmp:
            out_prefix = Path(tmp) / "out"
            proc = subprocess.run(
                [
                    self._binary,
                    "-m", self._model_path,
                    "-f", str(wav_path),
                    "-nt",              # 타임스탬프 없이
                    "-otxt",
                    "-of", str(out_prefix),
                ],
                capture_output=True, text=True,
            )
            if proc.returncode != 0:
                raise MediaError(f"whisper.cpp 실패: {proc.stderr.strip()[:200]}")
            txt = out_prefix.with_suffix(".txt")
            if txt.exists():
                return txt.read_text(encoding="utf-8", errors="replace").strip()
        return proc.stdout.strip()


def build_engine(settings: Settings, factories: dict | None = None) -> Engine:
    """설정에 맞는 엔진을 고르고, 못 쓰면 대체 엔진으로 넘어간다.

    ``factories``는 시험용 주입점이다. 넘기지 않으면 실제 엔진 생성기를 쓴다.
    """
    factories = factories or {
        "faster-whisper": lambda: FasterWhisperEngine(
            settings.model_size, settings.device, settings.download_root
        ),
        "openai-whisper": lambda: OpenAIWhisperEngine(
            settings.model_size, settings.device, settings.download_root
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
