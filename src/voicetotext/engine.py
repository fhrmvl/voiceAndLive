"""전사 엔진 — faster-whisper(기본)와 whisper.cpp(대체). 둘 다 로컬·무료."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol

from .config import Settings
from .media import MediaError


class Engine(Protocol):
    name: str

    def available(self) -> bool: ...

    def transcribe(self, wav_path: Path) -> str:
        """16k 모노 wav 한 파일을 전사해 텍스트를 돌려준다."""
        ...


class FasterWhisperEngine:
    name = "faster-whisper"

    def __init__(self, model_size: str = "tiny") -> None:
        self._model_size = model_size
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

            # device="auto": CUDA/Metal 없으면 CPU로 떨어진다. compute_type도 알아서 고른다.
            self._model = WhisperModel(self._model_size, device="auto", compute_type="default")
        return self._model

    def transcribe(self, wav_path: Path) -> str:
        model = self._load()
        segments, _info = model.transcribe(str(wav_path), vad_filter=False, beam_size=1)
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()


class WhisperCppEngine:
    name = "whisper.cpp"

    def __init__(self, binary: str, model_path: str) -> None:
        self._binary = binary
        self._model_path = model_path

    def available(self) -> bool:
        return shutil.which(self._binary) is not None and bool(self._model_path) and Path(
            self._model_path
        ).exists()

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


def build_engine(settings: Settings) -> Engine:
    """설정에 맞는 엔진을 고르고, 못 쓰면 대체 엔진으로 넘어간다."""
    primary: Engine
    if settings.engine == "whisper.cpp":
        primary = WhisperCppEngine(settings.whisper_cpp_bin, settings.whisper_cpp_model)
        fallback: Engine = FasterWhisperEngine(settings.model_size)
    else:
        primary = FasterWhisperEngine(settings.model_size)
        fallback = WhisperCppEngine(settings.whisper_cpp_bin, settings.whisper_cpp_model)

    if primary.available():
        return primary
    if fallback.available():
        return fallback
    raise MediaError(
        "사용할 수 있는 전사 엔진이 없습니다. faster-whisper를 설치하거나 "
        "whisper.cpp 실행 파일과 모델(VT_WHISPER_CPP_BIN·VT_WHISPER_CPP_MODEL)을 지정하세요."
    )
