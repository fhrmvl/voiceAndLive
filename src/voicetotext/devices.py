"""실행 장치 감지와 선택 — CPU·CUDA·Metal(mps)·Vulkan.

auto를 고르면 이 환경에서 실제로 쓸 수 있는 장치를 고르고, 무엇을 골랐는지 남긴다.
외부 서비스는 쓰지 않는다(로컬 장치만 본다).
"""

from __future__ import annotations

import logging
import platform
from dataclasses import dataclass

log = logging.getLogger("voicetotext.device")

DEVICE_CPU = "cpu"
DEVICE_CUDA = "cuda"
DEVICE_METAL = "metal"
DEVICE_VULKAN = "vulkan"

ALL_DEVICES = (DEVICE_CPU, DEVICE_CUDA, DEVICE_METAL, DEVICE_VULKAN)


@dataclass(frozen=True)
class Device:
    name: str
    available: bool
    reason: str
    # 엔진마다 장치 이름을 다르게 부른다. faster-whisper/openai-whisper는 torch 이름을 쓴다.
    engine_name: str


def _torch():
    try:
        import torch
    except ImportError:
        return None
    return torch


def detect_devices() -> list[Device]:
    """지금 이 기계에서 쓸 수 있는 장치를 돌려준다(설치·드라이버 상태 포함)."""
    torch = _torch()
    devices: list[Device] = [
        Device(DEVICE_CPU, True, "항상 사용 가능", "cpu"),
    ]

    cuda_ok = bool(torch is not None and torch.cuda.is_available())
    cuda_reason = (
        f"{torch.cuda.get_device_name(0)}"
        if cuda_ok
        else ("torch 없음" if torch is None else "CUDA 장치 없음")
    )
    devices.append(Device(DEVICE_CUDA, cuda_ok, cuda_reason, "cuda"))

    mps_ok = bool(
        torch is not None
        and getattr(torch.backends, "mps", None) is not None
        and torch.backends.mps.is_available()
    )
    if mps_ok:
        metal_reason = f"Apple {platform.machine()} (torch mps)"
    elif platform.system() == "Darwin":
        metal_reason = "Apple 실리콘 아님 또는 torch mps 미지원"
    else:
        metal_reason = "macOS가 아님"
    devices.append(Device(DEVICE_METAL, mps_ok, metal_reason, "mps"))

    vulkan_ok = False
    vulkan_reason = "Vulkan은 whisper.cpp 빌드에서만 쓴다"
    devices.append(Device(DEVICE_VULKAN, vulkan_ok, vulkan_reason, "vulkan"))
    return devices


def resolve_device(prefer: str, engine: str) -> tuple[str, str]:
    """선호 장치를 이 환경에서 실제로 쓰는 장치로 바꾼다.

    돌려주는 값: (장치 이름, 이유). ``prefer``가 ``auto``면 사용 가능한 것 중
    가장 빠른 것(CUDA → Metal → CPU)을 고른다.
    """
    prefer = (prefer or "auto").strip().lower()
    if prefer not in ("auto", *ALL_DEVICES):
        raise ValueError(f"알 수 없는 장치: {prefer}")

    devices = {d.name: d for d in detect_devices()}

    if prefer != "auto":
        chosen = devices[prefer]
        if not chosen.available:
            raise ValueError(f"{prefer} 장치를 쓸 수 없습니다: {chosen.reason}")
        reason = f"요청한 장치 {prefer} ({chosen.reason})"
    else:
        for candidate in (DEVICE_CUDA, DEVICE_METAL, DEVICE_CPU):
            if devices[candidate].available:
                chosen = devices[candidate]
                reason = f"auto 감지 → {candidate} ({chosen.reason})"
                break
        else:  # pragma: no cover - cpu는 항상 가능
            raise RuntimeError("사용 가능한 장치가 없습니다")

    if engine == "whisper.cpp":
        # whisper.cpp는 GPU 백엔드를 실행 파일이 정한다. 이름만 남기고 CPU로 표기한다.
        mapped = "gpu" if chosen.name in (DEVICE_CUDA, DEVICE_METAL, DEVICE_VULKAN) else "cpu"
    elif engine == "openai-whisper" and chosen.name == DEVICE_METAL:
        mapped = "mps"
    else:
        mapped = chosen.engine_name

    log.info(
        "device resolved",
        extra={"event": "device_resolved", "engine": engine, "device": chosen.name, "mapped": mapped},
    )
    return mapped, reason
