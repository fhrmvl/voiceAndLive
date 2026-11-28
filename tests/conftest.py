"""테스트 공용 — ffmpeg로 합성 오디오를 만들고 가짜 엔진을 제공한다."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


def make_tone(path: Path, seconds: float = 2.0, freq: int = 440, extra: list[str] | None = None) -> Path:
    """지정 길이의 사인파 오디오 파일을 만든다(형식은 확장자로 정해진다)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
    ]
    if extra:
        cmd.extend(extra)
    cmd.append(str(path))
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def make_video(path: Path, seconds: float = 2.0) -> Path:
    """오디오 트랙이 있는 작은 영상을 만든다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-f", "lavfi", "-i", f"color=c=black:s=320x240:d={seconds}",
            "-shortest", str(path),
        ],
        check=True, capture_output=True,
    )
    return path


class FakeEngine:
    """엔진 없이 API 흐름을 검증하기 위한 가짜 엔진."""

    name = "fake"

    def __init__(self, text: str = "테스트 전사문") -> None:
        self.text = text
        self.calls: list[Path] = []

    def available(self) -> bool:
        return True

    def transcribe(self, wav_path: Path) -> str:
        self.calls.append(wav_path)
        return self.text


@pytest.fixture
def fake_engine() -> FakeEngine:
    return FakeEngine()


class WordEngine(FakeEngine):
    """단어 시각을 주는 가짜 엔진(AC-1·AC-2 회귀 검사용).

    구간 파일마다 단어 두 개(0.0~0.2, 0.2~0.5)를 준다. 구간 오프셋을 더해
    파일 전체 시간축으로 옮기는 일은 실제 처리 코드(jobs.run_job)가 맡는다.
    """

    name = "fake-words"

    def transcribe_words(self, wav_path: Path) -> list:
        from voicetotext.words import Word

        self.calls.append(wav_path)
        return [Word("가", 0.0, 0.2), Word("나", 0.2, 0.5)]


@pytest.fixture
def word_engine() -> WordEngine:
    return WordEngine()
