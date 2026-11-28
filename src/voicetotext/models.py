"""모델 등급과 디스크 사용량.

등급마다 대략의 크기를 알고 있고, 이미 받아 둔 모델이 있으면 캐시에서 실제 크기를 잰다.
숫자만 보여 주는 것이 목적이므로 정확한 바이트가 없으면 알려진 값을 쓴다.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# faster-whisper(CT2, float16) 기준 대략의 크기(MB).
MODEL_TIERS: dict[str, int] = {
    "tiny": 75,
    "base": 145,
    "small": 484,
    "medium": 1530,
    "large-v3": 3090,
}

# openai/whisper 원본 크기(MB) — 같은 등급이라도 조금 더 크다.
OPENAI_WHISPER_MB: dict[str, int] = {
    "tiny": 151,
    "base": 290,
    "small": 967,
    "medium": 3059,
    "large-v3": 6179,
}


@dataclass(frozen=True)
class ModelTier:
    name: str
    size_mb: int
    cached: bool
    cached_mb: int | None

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "size_mb": self.size_mb,
            "size": human_size(self.size_mb * 1024 * 1024),
            "cached": self.cached,
            "cached_size": human_size(self.cached_mb * 1024 * 1024) if self.cached_mb else None,
        }


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit in ("B", "KB") else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


def _dir_size_mb(path: Path) -> int | None:
    if not path.exists():
        return None
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return round(total / (1024 * 1024))


def cached_size_mb(model: str, engine: str) -> int | None:
    """로컬 캐시에 이미 받아 둔 모델의 크기(MB). 없으면 None."""
    home = Path.home()
    if engine == "faster-whisper":
        base = Path(
            os.environ.get(
                "HUGGINGFACE_HUB_CACHE",
                home / ".cache" / "huggingface" / "hub",
            )
        )
        # Systran/faster-whisper-<등급> 형태
        for candidate in base.glob(f"models--Systran--faster-whisper-{model}*"):
            size = _dir_size_mb(candidate)
            if size:
                return size
        return None
    if engine == "openai-whisper":
        base = Path(os.environ.get("XDG_CACHE_HOME", home / ".cache")) / "whisper"
        for suffix in (".pt", ".npz"):
            candidate = base / f"{model}{suffix}"
            if candidate.exists():
                return round(candidate.stat().st_size / (1024 * 1024))
        return None
    if engine == "whisper.cpp":
        raw = os.environ.get("VT_WHISPER_CPP_MODEL", "")
        path = Path(raw) if raw else None
        if path and path.exists():
            return round(path.stat().st_size / (1024 * 1024))
        return None
    return None


def model_tiers(engine: str = "faster-whisper") -> list[ModelTier]:
    table = OPENAI_WHISPER_MB if engine == "openai-whisper" else MODEL_TIERS
    tiers: list[ModelTier] = []
    for name, size in table.items():
        cached_mb = cached_size_mb(name, engine)
        tiers.append(
            ModelTier(name=name, size_mb=size, cached=cached_mb is not None, cached_mb=cached_mb)
        )
    return tiers
