"""설정값 — 모두 환경변수로 덮을 수 있고 기본값은 유료 API를 쓰지 않는다."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


@dataclass(frozen=True)
class Settings:
    """실행 설정.

    engine: ``faster-whisper``(기본)·``openai-whisper``·``whisper.cpp``. 모두 무료·로컬 실행이다.
    device: ``auto``(기본) 또는 ``cpu``·``cuda``·``metal``·``vulkan``.
    model_size: faster-whisper 모델 크기(tiny/base/small/medium/large-v3).
    chunk_seconds: 한 번에 전사할 구간 길이(초). 긴 파일은 이 길이로 나눈다.
    max_upload_bytes: 업로드 상한(기본 2 GiB).
    work_dir: 업로드·구간 파일을 두는 임시 폴더 상위 경로.
    """

    engine: str = os.environ.get("VT_ENGINE", "faster-whisper")
    device: str = os.environ.get("VT_DEVICE", "auto")
    model_size: str = os.environ.get("VT_MODEL_SIZE", "tiny")
    download_root: str = os.environ.get("VT_MODEL_DOWNLOAD_ROOT", "")
    whisper_cpp_bin: str = os.environ.get("VT_WHISPER_CPP_BIN", "whisper-cli")
    whisper_cpp_model: str = os.environ.get("VT_WHISPER_CPP_MODEL", "")
    chunk_seconds: int = _int("VT_CHUNK_SECONDS", 300)
    max_upload_bytes: int = _int("VT_MAX_UPLOAD_BYTES", 2 * 1024 * 1024 * 1024)
    work_dir: str = os.environ.get("VT_WORK_DIR", "/tmp/voicetotext")
    # 편집 결과·재생용 오디오를 남기는 곳(Issue #10). work_dir과 달리 지우지 않는다.
    data_dir: str = os.environ.get("VT_DATA_DIR", "/tmp/voicetotext-data")
    sample_rate: int = 16_000
    vad: str = os.environ.get("VT_VAD", "silero")
    stream_silence_ms: int = _int("VT_STREAM_SILENCE_MS", 1000)
    # 언어 자동 검출 신뢰도 임계값 — 이보다 낮으면 로그로 알린다(Issue #8).
    language_threshold: float = float(os.environ.get("VT_LANGUAGE_THRESHOLD", "0.5"))
    # 코드 스위칭 표기 유지를 위한 어휘 힌트(Issue #8 AC-3).
    # 기본은 내장 목록, ``off`` 면 힌트를 쓰지 않고, 직접 목록을 줄 수도 있다.
    language_hints: str = os.environ.get("VT_LANGUAGE_HINTS", "")
    # 어휘 힌트 정책: auto(기본, 라틴 표기가 없을 때만 재시도) · always · off
    hint_policy: str = os.environ.get("VT_HINT_POLICY", "auto")
    # 화자 분리(Issue #6): embedding(기본, 토큰 불필요) · pyannote(무료 HF 토큰 필요)
    diarization: str = os.environ.get("VT_DIARIZATION", "embedding")
    hf_token: str = os.environ.get("HF_TOKEN", "")
    # 번역(Issue #9): nllb(기본, 로컬 모델) · libretranslate(자체 호스팅) · none
    translator: str = os.environ.get("VT_TRANSLATOR", "nllb")
    translate_model: str = os.environ.get("VT_TRANSLATE_MODEL", "facebook/nllb-200-distilled-600M")
    translate_url: str = os.environ.get("VT_TRANSLATE_URL", "http://127.0.0.1:5000")
    translate_timeout: float = float(os.environ.get("VT_TRANSLATE_TIMEOUT", "30"))
    # 참이면 모델을 로컬 캐시에서만 읽는다(외부 연결 0건).
    translate_offline: bool = os.environ.get("VT_TRANSLATE_OFFLINE", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    # 요약(Issue #13): ollama(기본, 로컬 서버) · llamacpp(자체 서버) · none
    summarizer: str = os.environ.get("VT_SUMMARIZER", "ollama")
    summarize_model: str = os.environ.get("VT_SUMMARIZE_MODEL", "qwen2.5:1.5b-instruct")
    summarize_url: str = os.environ.get("VT_SUMMARIZE_URL", "http://127.0.0.1:11434")
    summarize_llamacpp_url: str = os.environ.get(
        "VT_SUMMARIZE_LLAMACPP_URL", "http://127.0.0.1:8080"
    )
    summarize_timeout: float = float(os.environ.get("VT_SUMMARIZE_TIMEOUT", "300"))
    # 한 번에 모델에 넣는 글자 수 — 넘으면 나눠 요약하고 합친다.
    # 1.5B급 소형 모델은 6000자에서 JSON 형식을 잃었다(검증에서 실제 발생).
    summarize_chunk_chars: int = _int("VT_SUMMARIZE_CHUNK_CHARS", 2500)
    # 질문 답변(Issue #17): 답변 모델은 요약 모델과 같은 로컬 경로를 쓴다.
    # 비우면 요약 모델을 그대로 쓰고, 적으면 그 모델로 바꾼다.
    ask_model: str = os.environ.get("VT_ASK_MODEL", "")
    # 한 번에 모델에 주는 근거 문장 수 — 늘리면 작은 모델이 근거를 섞어 쓴다.
    ask_evidence_limit: int = _int("VT_ASK_EVIDENCE_LIMIT", 5)
    # 노트 연동(Issue #14): Obsidian·Notion이 읽는 Markdown·JSON을 두는 폴더.
    # 비우면 data_dir/notes — Obsidian vault의 하위 폴더를 지정해 바로 볼 수 있다.
    note_export_dir: str = os.environ.get("VT_NOTE_DIR", "")
    # 웹훅(무료 연동 경로): 받는 쪽은 자체 서버·무료 엔드포인트. 비우면 웹훅 연동은 꾾진다.
    webhook_url: str = os.environ.get("VT_WEBHOOK_URL", "")
    webhook_timeout: float = float(os.environ.get("VT_WEBHOOK_TIMEOUT", "5"))
