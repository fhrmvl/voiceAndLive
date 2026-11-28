"""미디어 처리 — 형식 판별, 길이 확인, 구간 분할. 외부 도구는 ffmpeg/ffprobe만 쓴다."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

SUPPORTED_AUDIO = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".webm")
SUPPORTED_VIDEO = (".mp4", ".mkv", ".mov", ".avi", ".m4v")
SUPPORTED = SUPPORTED_AUDIO + SUPPORTED_VIDEO


class MediaError(Exception):
    """미디어를 다룰 수 없을 때(형식 미지원, 손상, 도구 없음)."""


def extension_of(filename: str) -> str:
    return Path(filename).suffix.lower()


def check_supported(filename: str) -> str:
    """확장자를 보고 지원 형식인지 확인한다. 미지원이면 MediaError."""
    ext = extension_of(filename)
    if ext not in SUPPORTED:
        raise MediaError(
            f"지원하지 않는 형식입니다: {ext or '(확장자 없음)'} — 지원: {', '.join(SUPPORTED)}"
        )
    return ext


def require_tools() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise MediaError(f"{tool}를 찾을 수 없습니다. ffmpeg을 설치해야 합니다.")


def probe_duration(path: Path) -> float:
    """미디어 길이(초). 읽을 수 없으면 MediaError."""
    require_tools()
    proc = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise MediaError(f"미디어를 읽을 수 없습니다: {proc.stderr.strip()[:200]}")
    try:
        duration = float(json.loads(proc.stdout)["format"]["duration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise MediaError("미디어 길이를 확인할 수 없습니다.") from exc
    if duration <= 0:
        raise MediaError("길이가 0인 미디어입니다.")
    return duration


def extract_audio(source: Path, target: Path, sample_rate: int = 16_000) -> Path:
    """영상이면 오디오 트랙을, 오디오면 그대로 16k 모노 wav로 다시 쓴다."""
    require_tools()
    target.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(source),
            "-vn", "-ac", "1", "-ar", str(sample_rate),
            "-f", "wav", str(target),
        ],
        capture_output=True, text=True,
    )
    if proc.returncode != 0 or not target.exists():
        raise MediaError(f"오디오 트랙을 꺼낼 수 없습니다: {proc.stderr.strip()[:200]}")
    return target


def plan_chunks(duration: float, chunk_seconds: int) -> list[tuple[float, float]]:
    """(시작, 길이) 구간 목록. 마지막 구간은 남는 길이만 쓴다."""
    if chunk_seconds <= 0:
        raise ValueError("chunk_seconds는 0보다 커야 합니다")
    if duration <= chunk_seconds:
        return [(0.0, duration)]
    count = math.ceil(duration / chunk_seconds)
    chunks: list[tuple[float, float]] = []
    for index in range(count):
        start = index * chunk_seconds
        length = min(chunk_seconds, duration - start)
        if length > 0:
            chunks.append((float(start), float(length)))
    return chunks


def cut_chunk(source: Path, target: Path, start: float, length: float, sample_rate: int = 16_000) -> Path:
    require_tools()
    proc = subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
            "-i", str(source),
            "-ac", "1", "-ar", str(sample_rate),
            "-f", "wav", str(target),
        ],
        capture_output=True, text=True,
    )
    if proc.returncode != 0 or not target.exists():
        raise MediaError(f"구간을 자를 수 없습니다: {proc.stderr.strip()[:200]}")
    return target
