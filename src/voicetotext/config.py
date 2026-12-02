"""설정값 — 모두 환경변수로 덮을 수 있고 기본값은 유료 API를 쓰지 않는다."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import partial


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _flag_true(name: str, default: bool) -> bool:
    """기본값이 참일 수 있는 플래그 — 환경변수가 없으면 ``default``를 준다."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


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

    engine: str = field(default_factory=partial(_env, "VT_ENGINE", "faster-whisper"))
    device: str = field(default_factory=partial(_env, "VT_DEVICE", "auto"))
    # 기본 모델 — **small**.
    # 실사용(2026-11-29, 21분 한국어 통화)에서 ``tiny``는 낱말을 크게 틀렸다:
    # "점심 먹었냐?" → "잠시 먹었냐?". 같은 구간에서 ``base``는 initial_prompt가
    # 있어야 "점심"을 듣고, ``small``은 프롬프트 없이도 "점심"을 들었다.
    # 한 번 더 시간이 걸린다(60초 오디오로 tiny 1.5s · base 2.2s · small 5.7s —
    # 21분 파일이 2분 남짓). 정확도를 위해 small을 기본으로 둔다. 느리면
    # ``VT_MODEL_SIZE=base``로 낮춘다.
    model_size: str = field(default_factory=partial(_env, "VT_MODEL_SIZE", "small"))
    download_root: str = field(default_factory=partial(_env, "VT_MODEL_DOWNLOAD_ROOT", ""))
    whisper_cpp_bin: str = field(default_factory=partial(_env, "VT_WHISPER_CPP_BIN", "whisper-cli"))
    whisper_cpp_model: str = field(default_factory=partial(_env, "VT_WHISPER_CPP_MODEL", ""))
    chunk_seconds: int = field(default_factory=partial(_int, "VT_CHUNK_SECONDS", 300))
    max_upload_bytes: int = field(
        default_factory=partial(_int, "VT_MAX_UPLOAD_BYTES", 2 * 1024 * 1024 * 1024)
    )
    work_dir: str = field(default_factory=partial(_env, "VT_WORK_DIR", "/tmp/voicetotext"))
    # 편집 결과·재생용 오디오를 남기는 곳(Issue #10). work_dir과 달리 지우지 않는다.
    data_dir: str = field(
        default_factory=partial(_env, "VT_DATA_DIR", "/tmp/voicetotext-data")
    )
    sample_rate: int = 16_000
    vad: str = field(default_factory=partial(_env, "VT_VAD", "silero"))
    stream_silence_ms: int = field(default_factory=partial(_int, "VT_STREAM_SILENCE_MS", 1000))
    # 부분 전사가 매번 다시 전사하는 끝 구간 길이(초). 발화가 길어져도 비용이
    # 창 길이에 머문다(Issue #22). 늘리면 문맥이 좋아지지만 느려진다.
    stream_interim_window_seconds: float = field(
        default_factory=partial(_float, "VT_STREAM_INTERIM_WINDOW_S", 3.0)
    )
    # 수신 큐 상한(0.1초 청크 개수). 소비가 밀리면 오래된 오디오를 버리고
    # 그 사실을 클라이언트에 알린다(Issue #22 AC-4). 기본 100 = 10초분.
    stream_queue_chunks: int = field(
        default_factory=partial(_int, "VT_STREAM_QUEUE_CHUNKS", 100)
    )
    # 스트리밍에는 지연이 중요하므로 전사 모델 등급을 따로 고를 수 있다.
    # 비우면 VT_MODEL_SIZE를 그대로 쓴다. 예: ``VT_STREAM_MODEL_SIZE=base``.
    stream_model_size: str = field(default_factory=partial(_env, "VT_STREAM_MODEL_SIZE", ""))
    # 언어 자동 검출 신뢰도 임계값 — 이보다 낮으면 로그로 알린다(Issue #8).
    language_threshold: float = field(
        default_factory=partial(_float, "VT_LANGUAGE_THRESHOLD", 0.5)
    )
    # 코드 스위칭 표기 유지를 위한 어휘 힌트(Issue #8 AC-3).
    # **기본은 끔.** 실사용(2026-11-29, 21분 한국어 통화를 tiny로)에서 기본 힌트
    # 20개가 통째로 전사문에 새어 나왔다 — "Microsoft Teams" 308회,
    # "Google Meet" 293회. 힌트를 끄면 같은 구간에서 0회고 고유율도 올랐다
    # (0.65 → 0.72). 영어 제품명이 실제로 자주 나오는 회의라면 직접 켠다:
    # ``VT_LANGUAGE_HINTS="Zoom,Slack,GitHub"`` 또는 ``VT_HINT_POLICY=always``.
    language_hints: str = field(
        default_factory=partial(_env, "VT_LANGUAGE_HINTS", "none")
    )
    # 어휘 힌트 정책: auto(기본, 라틴 표기가 없을 때만 재시도) · always · off
    hint_policy: str = field(default_factory=partial(_env, "VT_HINT_POLICY", "auto"))
    # 화자 분리(Issue #6): embedding(기본, 토큰 불필요) · pyannote(무료 HF 토큰 필요)
    diarization: str = field(default_factory=partial(_env, "VT_DIARIZATION", "embedding"))
    hf_token: str = field(default_factory=partial(_env, "HF_TOKEN", ""))
    # 번역(Issue #9): nllb(기본, 로컬 모델) · libretranslate(자체 호스팅) · none
    translator: str = field(default_factory=partial(_env, "VT_TRANSLATOR", "nllb"))
    translate_model: str = field(
        default_factory=partial(
            _env, "VT_TRANSLATE_MODEL", "facebook/nllb-200-distilled-600M"
        )
    )
    translate_url: str = field(
        default_factory=partial(_env, "VT_TRANSLATE_URL", "http://127.0.0.1:5000")
    )
    translate_timeout: float = field(
        default_factory=partial(_float, "VT_TRANSLATE_TIMEOUT", 30.0)
    )
    # 참이면 모델을 로컬 캐시에서만 읽는다(외부 연결 0건).
    translate_offline: bool = field(
        default_factory=partial(_flag, "VT_TRANSLATE_OFFLINE")
    )
    # 요약(Issue #13): ollama(기본, 로컬 서버) · llamacpp(자체 서버) · none
    summarizer: str = field(default_factory=partial(_env, "VT_SUMMARIZER", "ollama"))
    summarize_model: str = field(
        default_factory=partial(_env, "VT_SUMMARIZE_MODEL", "qwen2.5:7b")
    )
    summarize_url: str = field(
        default_factory=partial(_env, "VT_SUMMARIZE_URL", "http://127.0.0.1:11434")
    )
    summarize_llamacpp_url: str = field(
        default_factory=partial(_env, "VT_SUMMARIZE_LLAMACPP_URL", "http://127.0.0.1:8080")
    )
    summarize_timeout: float = field(
        default_factory=partial(_float, "VT_SUMMARIZE_TIMEOUT", 300.0)
    )
    # 한 번에 모델에 넣는 글자 수 — 넘으면 나눠 요약하고 합친다.
    # 1.5B급 소형 모델은 6000자에서 JSON 형식을 잃었다(검증에서 실제 발생).
    summarize_chunk_chars: int = field(
        default_factory=partial(_int, "VT_SUMMARIZE_CHUNK_CHARS", 2500)
    )
    # 반복 환각 방지 — 실사용에서 tiny 모델이 같은 말을 수백 번 되풀이했다
    # ("Cloud Cloud Cloud…"). 탐색 폭을 넓히고(beam_size) 앞 구간 문맥을
    # 끊어 condition_on_previous_text=False로 두며, 반복이 심한 구간은
    # 파라미터를 바꿔 한 번 더 전사한다(VT_RETRY_ON_REPEAT).
    whisper_beam_size: int = field(default_factory=partial(_int, "VT_BEAM_SIZE", 5))
    whisper_condition_on_previous_text: bool = field(
        default_factory=partial(_flag_true, "VT_CONDITION_ON_PREVIOUS_TEXT", False)
    )
    # 반복이 이 비율을 넘으면 그 구간을 다른 설정으로 다시 전사한다(0이면 재시도 안 함).
    repeat_retry_ratio: float = field(
        default_factory=partial(_float, "VT_REPEAT_RETRY_RATIO", 0.5)
    )
    # 발화 약한 고유명사 구제(Issue #26) — 후보 창을 힌트로 재전사할 때.
    # 꺼두면 ``VT_NAME_RESCUE=0``.
    name_rescue: bool = field(default_factory=partial(_flag_true, "VT_NAME_RESCUE", True))
    # 구제 재전사 창 수 상한(전사 시간 대가 제한, Issue #26 AC-2).
    name_rescue_max_windows: int = field(
        default_factory=partial(_int, "VT_NAME_RESCUE_MAX_WINDOWS", 6)
    )
    # 무음 구간을 VAD로 걷어내고 전사한다(기본 참).
    # 실측: 같은 60초 구간에서 VAD를 켜면 "먹었냐"가 "먹었냐"로 남고 어중간한
    # 조각("...두 분들이" → "...부분들이")이 줄었다. 무음이 긴 통화 녹음에서
    # 할루시네이션도 준다. 끄려면 ``VT_WHISPER_VAD=0``.
    whisper_vad_filter: bool = field(
        default_factory=partial(_flag_true, "VT_WHISPER_VAD", True)
    )
    # 전사 맥락 프롬프트(initial_prompt). **내용어를 넣지 않는다** — 모델이 그 말을
    # 지어내 그대로 출력할 수 있다(어휘 힌트가 새어 나온 2026-11-29 사고와 같은 위험).
    # 담화 표지·구두점 습관만 주면 유창성이 오른다: 같은 구간에서 구두점이
    # 살아나고 문장이 끊기지 않았다. 비우면 프롬프트 없이 건다.
    whisper_prompt: str = field(
        default_factory=partial(
            _env,
            "VT_WHISPER_PROMPT",
            "네, 여보세요. 아 네, 그러니까요. 맞아요, 그렇죠. 회의 시작하겠습니다.",
        )
    )
    # 질문 답변(Issue #17): 답변 모델은 요약 모델과 같은 로컬 경로를 쓴다.
    # 비우면 요약 모델을 그대로 쓰고, 적으면 그 모델로 바꾼다.
    ask_model: str = field(default_factory=partial(_env, "VT_ASK_MODEL", ""))
    # 한 번에 모델에 주는 근거 문장 수 — 늘리면 작은 모델이 근거를 섞어 쓴다.
    ask_evidence_limit: int = field(
        default_factory=partial(_int, "VT_ASK_EVIDENCE_LIMIT", 5)
    )
    # 웹 검색(Issue #43): 날씨·사실 질문에 키 없는 공개 API로 '지금 사실'을
    # 붙인다. **기본은 꺼짐** — 오디오·전사문은 나가지 않지만 질문 속 검색어가
    # 밖으로 나가므로 스스로 켜야 한다. 켜려면 VT_WEB_SEARCH=1.
    web_search: bool = field(default_factory=partial(_flag, "VT_WEB_SEARCH"))
    # 지명을 못 뽑은 날씨 질문에 쓸 기본 지역.
    web_search_place: str = field(
        default_factory=partial(_env, "VT_WEB_SEARCH_PLACE", "서울")
    )
    # 검색 요청 제한 시간(초) — 라이브 답이 검색 때문에 늦어지면 안 된다.
    web_search_timeout: float = field(
        default_factory=partial(_float, "VT_WEB_SEARCH_TIMEOUT", 3.0)
    )
    # 노트 연동(Issue #14): Obsidian·Notion이 읽는 Markdown·JSON을 두는 폴더.
    # 비우면 data_dir/notes — Obsidian vault의 하위 폴더를 지정해 바로 볼 수 있다.
    note_export_dir: str = field(default_factory=partial(_env, "VT_NOTE_DIR", ""))
    # 회의 중 질문에 음성으로 답하기(Issue #27). 꺼두면 ``VT_TTS=0``.
    tts: bool = field(default_factory=partial(_flag_true, "VT_TTS", True))
    # 로컬 TTS 서버 주소(POST JSON {text} → WAV). 비우면 macOS ``say``를 쓴다.
    # 이 컴퓨터 주소만 허용 — 비로컬은 합성 전에 거절한다(AC-3).
    tts_url: str = field(default_factory=partial(_env, "VT_TTS_URL", ""))
    # say가 쓸 음성(예: "Eddy"). 비우면 say가 실제로 소리를 내는 음성을 자동
    # 탐지한다(Issue #28 — 기종에 따라 일부 음성이 침묵만 냄).
    tts_voice: str = field(default_factory=partial(_env, "VT_TTS_VOICE", ""))
    # TTS 보관함 상한(Issue #29): 이 개수·용량까지만 남기고 나머지는 오래된
    # 것부터 지운다. 0이면 해당 상한은 없다.
    tts_max_files: int = field(default_factory=partial(_int, "VT_TTS_MAX_FILES", 100))
    tts_max_mb: float = field(default_factory=partial(_float, "VT_TTS_MAX_MB", 64))
    # 실시간 대화 침묵 감지(Issue #31): 마지막 오디오 이후 이 초를 침묵하면
    # 마지막 확정 전사를 자동으로 질문한다. 0이면 끔(기존 동작: 명시적 ask만).
    live_auto_ask_s: float = field(
        default_factory=partial(_float, "VT_LIVE_AUTO_ASK_S", 3.0)
    )
    # 웹훅(무료 연동 경로): 받는 쪽은 자체 서버·무료 엔드포인트. 비우면 웹훅 연동은 꾾진다.
    webhook_url: str = field(default_factory=partial(_env, "VT_WEBHOOK_URL", ""))
    webhook_timeout: float = field(
        default_factory=partial(_float, "VT_WEBHOOK_TIMEOUT", 5.0)
    )
    # 로컬 HTTPS(Issue #35) — 브라우저는 localhost가 아닌 출처에서 마이크를
    # 막는다. 두 변수를 **모두** 주면 HTTPS로 뜨고, 비우면 지금처럼 HTTP다.
    # 인증서 경로가 틀리면 기동 시 분명한 오류로 멈춘다(tls.ssl_options).
    tls_cert: str = field(default_factory=partial(_env, "VT_TLS_CERT", ""))
    tls_key: str = field(default_factory=partial(_env, "VT_TLS_KEY", ""))
    # 기동 주소 — 다른 기기(폰)에서 접속하려면 0.0.0.0으로 넓힌다.
    host: str = field(default_factory=partial(_env, "VT_HOST", "127.0.0.1"))
    port: int = field(default_factory=partial(_int, "VT_PORT", 8000))
