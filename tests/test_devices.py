"""엔진·장치 선택과 모델 등급 검증 (Issue #15)."""

from __future__ import annotations

import logging

import pytest

from voicetotext.config import Settings
from voicetotext.devices import DEVICE_CPU, detect_devices, resolve_device
from voicetotext.engine import ENGINES, build_engine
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


def test_build_engine_logs_selected_engine(caplog):
    """AC-1: 고른 엔진 이름이 로그에 남는다."""
    with caplog.at_level(logging.INFO, logger="voicetotext.engine"):
        engine = build_engine(Settings(engine="faster-whisper", model_size="tiny"))
    assert engine.name in ENGINES
    assert "engine selected" in caplog.text


def test_build_engine_falls_back_when_requested_missing():
    """없는 엔진을 골라도 설치된 엔진으로 넘어가고 이유를 남긴다."""
    settings = Settings(engine="whisper.cpp", whisper_cpp_model="/nope/missing.bin")
    engine = build_engine(settings)
    assert engine.name != "whisper.cpp"


def test_engine_exposes_device():
    engine = build_engine(Settings(engine="faster-whisper", device="cpu"))
    assert engine.device == "cpu"
