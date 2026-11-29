"""테스트 공용 — ffmpeg로 합성 오디오를 만들고 가짜 엔진을 제공한다."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


# 테스트는 **실제 보관함**에 쓰지 않는다.
#
# ``Settings()``의 기본 ``data_dir``은 ``/tmp/voicetotext-data``인데, 이 폴더는 앱이
# 실제로 쓰는 곳이다. 예전에는 테스트가 여기 그대로 써서 사용자의 보관함에
# ``clip.wav`` 같은 가짜 기록이 수십 건 쌓였고, 진짜 기록이 목록 첫 화면에서
# 밀려나 "전사했는데 아무것도 없다"처럼 보였다(2026-11-29 실제 발생).
#
# 이 픽스처는 모든 테스트에 자동으로 붙어 위 세 경로를 테스트별 임시 폴더로
# 돌린다. 환경변수를 보는 시점은 ``Settings()``를 만드는 순간이므로(설정은
# 환경변수를 인스턴스 생성 시 읽는다) 여기서 export 하면 테스트 안의
# ``Settings()``·``create_app(Settings())``에 모두 적용된다.
@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    """data_dir·work_dir을 테스트별 임시 폴더로 돌린다.

    ``VT_NOTE_DIR``는 건드리지 않는다 — 비우면 노트는 ``data_dir/notes``로
    떨어지므로, data_dir만 돌리면 노트 폴더도 함께 격리된다. 여기서 따로
    잡으면 테스트가 보는 ``<tmp>/data/notes``와 실제 쓰는 곳이 어긋난다.
    """
    data_dir = tmp_path / "data"
    work_dir = tmp_path / "work"
    for path in (data_dir, work_dir):
        path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("VT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("VT_WORK_DIR", str(work_dir))
    return {"data_dir": data_dir, "work_dir": work_dir}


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
