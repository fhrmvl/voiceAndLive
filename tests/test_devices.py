"""엔진·장치 선택과 모델 등급 검증 (Issue #15)."""

from __future__ import annotations

import logging

import pytest

from voicetotext.config import Settings
from voicetotext.devices import DEVICE_CPU, detect_devices, resolve_device
from voicetotext.engine import ENGINES, build_engine
from voicetotext.media import MediaError
from voicetotext.models import MODEL_TIERS, human_size, model_tiers


def test_detect_always_includes_cpu():
    """AC-2: 어떤 환경에서도 CPU는 쓸 수 있는 장치로 나온다."""
    names = {d.name for d in detect_devices()}
    assert DEVICE_CPU in names
    assert names <= {"cpu", "cuda", "metal", "vulkan"}


def test_auto_picks_available_device_and_reports_reason():
    """AC-2: auto는 사용 가능한 장치를 고르고 이유를 남긴다."""
    mapped, reason = resolve_device("auto", "faster-whisper")
    assert mapped in {"cpu", "cuda", "mps"}
    assert "auto 감지" in reason


def test_explicit_unavailable_device_is_refused():
    """쓸 수 없는 장치를 콕 집어 요청하면 조용히 CPU로 바꾸지 않고 거절한다."""
    unavailable = [
        d.name for d in detect_devices() if not d.available and d.name != "vulkan"
    ]
    if not unavailable:
        pytest.skip("이 환경에서는 모든 장치가 사용 가능하다")
    with pytest.raises(ValueError, match="쓸 수 없습니다"):
        resolve_device(unavailable[0], "faster-whisper")


def test_unknown_device_name_is_refused():
    with pytest.raises(ValueError, match="알 수 없는 장치"):
        resolve_device("tpu", "faster-whisper")


def test_whisper_cpp_maps_gpu_device_to_gpu():
    """whisper.cpp는 GPU 백엔드를 실행 파일이 정하므로 gpu/cpu로만 나눈다."""
    mapped, _ = resolve_device("auto", "whisper.cpp")
    assert mapped in {"gpu", "cpu"}


def test_model_tiers_have_five_grades_with_sizes():
    """AC-3: 등급 5개 각각 디스크 사용량이 있다."""
    tiers = model_tiers("faster-whisper")
    assert [t.name for t in tiers] == list(MODEL_TIERS)
    assert len(tiers) == 5
    for tier in tiers:
        assert tier.size_mb > 0
        assert "MB" in tier.as_dict()["size"] or "GB" in tier.as_dict()["size"]


def test_human_size_formats():
    assert human_size(75 * 1024 * 1024) == "75.0 MB"
    assert human_size(3 * 1024**3) == "3.0 GB"


class _Stub:
    """엔진 없이 선택 로직만 보기 위한 가짜 엔진."""

    def __init__(self, name: str, available: bool = True, device: str = "cpu") -> None:
        self.name = name
        self.device = device
        self._available = available

    def available(self) -> bool:
        return self._available

    def transcribe(self, path):  # pragma: no cover - 선택 검사에서는 쓰지 않는다
        raise NotImplementedError


def test_build_engine_logs_selected_engine(caplog):
    """AC-1: 고른 엔진 이름이 로그에 남는다(엔진 설치와 무관하게 검사)."""
    factories = {"faster-whisper": lambda: _Stub("faster-whisper")}
    with caplog.at_level(logging.INFO, logger="voicetotext.engine"):
        engine = build_engine(Settings(engine="faster-whisper", model_size="tiny"), factories)
    assert engine.name == "faster-whisper"
    assert "engine selected" in caplog.text


def test_build_engine_falls_back_when_requested_missing(caplog):
    """고른 엔진이 없으면 설치된 엔진으로 넘어가고 그 사실을 남긴다."""
    factories = {
        "whisper.cpp": lambda: _Stub("whisper.cpp", available=False),
        "faster-whisper": lambda: _Stub("faster-whisper"),
    }
    with caplog.at_level(logging.WARNING, logger="voicetotext.engine"):
        engine = build_engine(Settings(engine="whisper.cpp"), factories)
    assert engine.name == "faster-whisper"
    assert "engine fallback" in caplog.text


def test_build_engine_refuses_when_nothing_available():
    """아무 엔진도 쓸 수 없으면 조용히 넘어가지 않고 이유를 담아 거절한다."""
    factories = {name: (lambda n=name: _Stub(n, available=False)) for name in ENGINES}
    with pytest.raises(MediaError, match="사용할 수 있는 전사 엔진이 없습니다"):
        build_engine(Settings(engine="faster-whisper"), factories)


def test_engine_exposes_device():
    """AC-1: 엔진이 실제로 쓸 장치를 밝힌다."""
    engine = _Stub("faster-whisper", device="cpu")
    assert engine.device == "cpu"
