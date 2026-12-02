"""REST API: 업로드 → job 생성 → 상태·결과 조회."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Annotated

from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from .config import Settings
from .engine import Engine, build_engine
from .jobs import Job, JobStore, run_job_async
from .language import UnsupportedLanguage, language_name, normalize_language, supported_languages
from .media import MediaError, check_supported, extension_of
from .stream import SessionStore, StreamTranscriber
from .vad import _rms

_CHUNK = 1024 * 1024


class SpeakerLabelsRequest(BaseModel):
    """화자 표시 이름 변경 본문: ``{"labels": {"화자1": "김민수"}}``.

    본문을 맨 dict로 받으면 ``{"labels": ...}`` 형태를 보냈을 때 422가 나고
    무엇이 틀렸는지 알기 어렵다. 키를 드러내 두면 오류 메시지가 정확해진다.
    """

    labels: dict[str, str] = Field(
        ...,
        description='화자 키 → 표시 이름. 예: {"화자1": "김민수"}',
    )


class TranslationRequest(BaseModel):
    """번역 요청 본문: ``{"target": "en", "source": "ko"}`` (Issue #9).

    ``source``를 비우면 전사에서 검출한 언어를 쓴다.
    """

    target: str = Field(..., description="번역할 언어 코드(ko·en·ja·zh, 또는 ko-KR·한국어)")
    source: str | None = Field(
        default=None,
        description="원문 언어. 비우면 전사에서 검출한 언어를 쓴다",
    )


class EditRequest(BaseModel):
    """편집 한 단계(Issue #10).

    ``operation``은 ``text``·``split``·``merge``·``delete``·``undo``·``redo``다.
    ``text``는 본문 수정, ``split``은 ``at``(초)에서 나눈다. ``merge``와 ``delete``는
    ``index`` 세그먼트를 기준으로 한다.
    """

    operation: str = Field(
        ...,
        description="text·split·merge·delete·undo·redo",
    )
    index: int | None = Field(default=None, description="대상 세그먼트 번호(0부터)")
    text: str | None = Field(default=None, description="바꿀 본문(operation=text)")
    at: float | None = Field(default=None, description="나눌 시각(초, operation=split)")


class ShareRequest(BaseModel):
    """공유 링크 생성 본문: ``{"scope": "transcript"}`` (Issue #14).

    범위를 비우면 전사문만 보이는 ``transcript``다 — 가증 좁은 쪽을 기본으로 둔다.
    """

    scope: str | None = Field(
        default=None,
        description="transcript(기본)·segments·full",
    )


def _with_speaker_names(store, evidence: list[dict]) -> list[dict]:
    """보관함 질문의 근거에 화자 표시 이름을 입힌다(PATCH /speakers, Issue #6).

    색인에는 ``화자1``만 남으므로, 메모리에 살아 있는 기록이면 붙인 이름으로 바꾼다.
    """
    labels: dict[str, dict[str, str]] = {}
    for item in evidence:
        recording = item.get("recording_id") or ""
        if recording not in labels:
            job = store.get(recording)
            labels[recording] = dict(getattr(job, "speaker_labels", None) or {}) if job else {}
        names = labels[recording]
        speaker = item.get("speaker") or ""
        item["speaker_name"] = names.get(speaker, speaker)
    return evidence


class AskRequest(BaseModel):
    """전사 기록에 질문하는 본문(Issue #17): ``{"question": "예산은 얼마로 정했지?"}``."""

    question: str = Field(..., min_length=1, max_length=500, description="자연어 질문(1~500자)")
    recording: str | None = Field(
        default=None,
        description="질문할 기록 id. 비우면 보관함 전체에서 근거를 찾는다",
    )
    limit: int | None = Field(
        default=None,
        description="근거 문장 수 상한(기본 VT_ASK_EVIDENCE_LIMIT=5)",
    )


class HotwordsRequest(BaseModel):
    """고유명사 사전 전체 교체(Issue #21): ``{"words": ["김경민", "VOTX"]}``."""

    words: list[str] = Field(default_factory=list, max_length=100)


def _extension(fmt: str) -> str:
    return "notion.json" if (fmt or "").lower() in {"notion", "json"} else "md"


def _edited_segments(settings, job) -> list[dict] | None:
    """편집본이 있으면 그 세그먼트를 쓴다 — 고친 문장이 노트에 실린다."""
    from .edits import edited_job
    from .export import job_segments

    return job_segments(edited_job(job, settings))


def _evidence_limit(settings, requested: int | None) -> int:
    """근거 문장 수 상한 — 요청 값과 기본값을 함께 지킨다(1~12)."""
    base = int(getattr(settings, "ask_evidence_limit", 5) or 5)
    value = base if requested is None else int(requested)
    return max(1, min(value, 12))


def _answer_response(question: str, evidence: list[dict], settings, limit, *, asker=None) -> dict:
    """근거로 답한다.

    - 근거가 없으면 **모델을 부르지 않고** not_found를 돌려준다(AC-5). 모델 서버가
      꺼져 있어도 같은 답이다 — 부를 모델이 없는 것과 답을 만들 근거가 없는 것을
      함께 503으로 몰면 사용자는 사유를 알 수 없다.
    - 모델 서버 없음·비로컬 주소는 503(AC-4). 이 검사는 요청을 보내기 전에 한다.
    """
    from .ask import Answer, AskError, ask_question, build_asker

    count = _evidence_limit(settings, limit)
    if not evidence:
        return Answer(
            question=question,
            answer="근거에서 찾지 못했습니다.",
            status="not_found",
            notes=["질문한 낱말이 기록에 없어 모델을 부르지 않았습니다"],
        ).as_dict()
    try:
        active = build_asker(settings, asker=asker)
        answer = ask_question(question, evidence, asker=active, limit=count)
    except AskError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return answer.as_dict()


def _deliverable(settings, store, job_id: str):
    """노트·공유에 쓸 수 있는 작업인가. ``(job, error_response)``."""
    job = store.get(job_id)
    if job is None:
        from .search import restore_job

        job = restore_job(settings, job_id)
    if job is None:
        return None, JSONResponse(status_code=404, content={"detail": "그런 기록이 없습니다"})
    return job, None


def _shared_payload(settings, token: str) -> dict:
    """공유 링크의 응답 본문. 공유 범위 밖 정보는 싣지 않는다."""
    from .search import open_index
    from .share import resolve, shared_view
    from .summarize import load_summary

    found = resolve(settings, token)
    if found is None:
        raise HTTPException(status_code=404, detail="그런 공유 링크가 없습니다")
    record = open_index(settings).get_recording(found["recording_id"], with_segments=True)
    if record is None:
        raise HTTPException(status_code=404, detail="공유된 기록이 더 이상 없습니다")
    summary = load_summary(settings, record["id"])
    return shared_view(record, found.get("scope") or "transcript", summary=summary)


def _sha256(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fallback_segments(job) -> list[dict]:
    """세그먼트가 비어 있으면 전사문 한 덩어리로 만든다(Issue #10).

    엔진이 단어 시각을 못 준 작업도 편집할 수 있어야 한다 — 빈 화면을 주지 않는다.
    """
    text = str(getattr(job, "transcript", "") or "").strip()
    if not text:
        return []
    return [
        {
            "start": 0.0,
            "end": float(getattr(job, "duration_seconds", 0.0) or 0.0),
            "text": text,
        }
    ]


def _done_job_or_error(store, job_id: str, settings=None):
    """완료된 작업이면 Job, 아니면 그대로 돌려줄 오류 응답.

    메모리에 없으면 보관함 색인에서 되살린다 — 서버가 다시 떠도 지난 기록을
    편집·내보내기할 수 있어야 한다(Issue #12).
    """
    job = store.get(job_id)
    if job is None and settings is not None:
        from .search import restore_job

        job = restore_job(settings, job_id)
    if job is None:
        return JSONResponse(status_code=404, content={"detail": "그런 작업이 없습니다."})
    if job.state == "failed":
        return JSONResponse(
            status_code=409, content={"id": job.id, "state": job.state, "error": job.error}
        )
    if job.state != "done":
        return JSONResponse(
            status_code=409,
            content={"id": job.id, "state": job.state, "progress": job.progress},
        )
    assert isinstance(job, Job)
    return job


def _editor_for(app, job_id: str, segments: list[dict]):
    """작업별 편집 이력(되돌리기)을 메모리에 유지한다(Issue #10 AC-3).

    이력은 프로세스 안에만 둔다. 서버가 다시 뜨면 저장된 세그먼트에서 새로
    시작하고, 그 전의 되돌리기는 사라진다 — 저장된 결과 자체는 남는다.
    """
    from .edit import Editor

    editors = app.state.editors
    editor = editors.get(job_id)
    if editor is None:
        editor = Editor(segments)
        editors[job_id] = editor
    return editor


def _readable(job) -> str:
    """화자 라벨을 붙인 읽기용 텍스트. 화자 구분이 없으면 전사문 그대로."""
    from .segments import segments_as_text

    if not job.segments:
        return job.transcript
    labeled = any(segment.get("speaker") for segment in job.segments)
    if not labeled:
        return job.transcript
    return segments_as_text(job.segments, job.speaker_labels)


def create_app(
    settings: Settings | None = None,
    engine: Engine | None = None,
    live_asker=None,
    summarizer=None,
) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="voicetotext", version="0.1.0", description="무료·로컬 음성전사 API")
    store = JobStore(settings)
    sessions = SessionStore()
    app.state.sessions = sessions
    app.state.store = store
    app.state.settings = settings
    # 회의 정리용 모델 — 주입 안 하면 경로가 만들 때 만든다.
    app.state.summarizer = summarizer
    # 작업별 편집 이력(Issue #10 AC-3) — 프로세스 안에서만 산다.
    app.state.editors = {}

    def get_engine() -> Engine:
        # 엔진은 첫 전사 때 만들고 재사용한다(모델 로딩이 비싸다).
        nonlocal engine
        if engine is None:
            engine = build_engine(settings)
        return engine

    # 스트리밍 전용 엔진(Issue #22) — 지연이 중요해 모델 등급을 따로 고를 수 있다.
    # 설정이 비어 있거나 엔진을 주입받았으면 파일 전사와 같은 엔진을 쓴다.
    stream_engine: list[Engine] = []

    def get_stream_engine() -> Engine:
        size = (settings.stream_model_size or "").strip()
        if not size or engine is not None:
            return get_engine()
        if not stream_engine:
            stream_engine.append(build_engine(replace(settings, model_size=size)))
        return stream_engine[0]

    # 회의 중 실시간 질문용 답변기(Issue #23) — 요약기와 같은 로컬 경로.
    # 주입되는 것(`live_asker`)은 **백엔드**(generate·stream_generate)
    # 이고, 세그먼트 점수 매기는 LiveAnswerer로 감싼 뒤 쓴다.
    def get_live_answerer():
        from .live import LiveAnswerer, build_live_backend

        backend = live_asker if live_asker is not None else build_live_backend(settings)
        return LiveAnswerer(
            backend,
            evidence_limit=settings.ask_evidence_limit,
            web_search=settings.web_search,
            web_place=settings.web_search_place,
            web_timeout=settings.web_search_timeout,
        )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "engine_configured": settings.engine}

    @app.get("/cert")
    def cert() -> Response:
        """HTTPS 인증서를 내려준다 — 폰이 이 파일을 설치·신뢰해야 마이크가 열린다.

        iOS는 신뢰되지 않은 자체 서명 인증서에서 ``getUserMedia``를 거부하고,
        마이크 없이는 이 앱이 쓸 수 없다. 인증서를 폰으로 옮기는 가장 쉬운
        길이 **이미 열어 둔 HTTPS 서버로 내려받는 것**이라 라우트를 둔다
        (Issue #42). 인증서는 공개 정보이고 개인 키는 내려주지 않는다.
        """
        path = (getattr(settings, "tls_cert", "") or "").strip()
        if not path or not Path(path).expanduser().is_file():
            return JSONResponse(
                {"detail": "이 서버는 HTTPS 인증서를 쓰지 않습니다"}, status_code=404
            )
        # iOS·Android가 설치 화면을 띄우려면 MIME이 인증서여야 한다.
        return FileResponse(
            Path(path).expanduser(),
            media_type="application/x-x509-ca-cert",
            filename="voicetotext-cert.pem",
        )

    @app.get("/cert-help", response_class=HTMLResponse)
    def cert_help(request: Request) -> str:
        """폰에서 인증서를 신뢰시키는 절차 — 접속이 '연결할 수 없음'일 때의 안내."""
        origin = str(request.base_url).rstrip("/")
        return f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>폰에서 접속하기</title>
<style>body{{font-family:-apple-system,sans-serif;max-width:40rem;margin:2rem auto;
padding:0 1.2rem;line-height:1.7;color:#222}}code{{background:#f2f2f7;padding:.15rem .4rem;
border-radius:.3rem;font-size:.92em}}ol li{{margin:.6rem 0}}a.btn{{display:inline-block;
background:#0a84ff;color:#fff;padding:.7rem 1.2rem;border-radius:.6rem;text-decoration:none;
margin:.6rem 0}}</style>
<h2>폰에서 이 서버에 접속하기</h2>
<p>이 서버는 <b>자체 서명 인증서</b>로 HTTPS를 씁니다. 폰이 이 인증서를 신뢰하지
않으면 페이지가 열려도 <b>마이크가 열리지 않습니다</b>(iOS·Android 모두).</p>
<a class="btn" href="{origin}/cert">인증서 내려받기</a>
<h3>iPhone</h3>
<ol>
<li>위 버튼으로 인증서를 내려받습니다(Safari가 '이 프로파일을 다운로드하겠습니까'를
물으면 허용).</li>
<li><b>설정 → 일반 → VPN 및 기기 관리 → 다운로드된 프로파일</b>에서 설치합니다.</li>
<li><b>설정 → 일반 → 정보 → 인증서 신뢰 설정</b>에서 이 인증서를 <b>켬</b>으로
바꿉니다. (이 단계를 빼면 계속 신뢰되지 않습니다)</li>
<li>주소창에 <code>{origin}/live</code>를 엽니다.</li>
</ol>
<h3>Android</h3>
<ol>
<li>인증서를 내려받아 <b>설정 → 보안 → 암호화 및 사용자 인증 정보 → 인증서 설치
→ CA 인증서</b>로 설치합니다.</li>
<li>Chrome에서 <code>{origin}/live</code>를 엽니다.</li>
</ol>
<p>브라우저 경고에서 <b>고급 → 계속</b>으로 페이지를 열 수는 있지만, 그 상태로는
마이크가 열리지 않습니다(인증서 신뢰가 먼저입니다).</p>
</html>"""

    @app.get("/", response_class=HTMLResponse)
    def index_page():
        """업로드·편집으로 들어가는 첫 화면."""
        from .web import page

        return page("index.html")

    @app.get("/capabilities")
    def capabilities() -> dict:
        """쓸 수 있는 엔진·장치와 모델 등급별 디스크 사용량."""
        from .devices import detect_devices
        from .engine import ENGINES
        from .models import model_tiers

        return {
            "engines": [
                {"name": name, "configured": name == settings.engine} for name in ENGINES
            ],
            "requested_device": settings.device,
            "devices": [
                {
                    "name": d.name,
                    "available": d.available,
                    "reason": d.reason,
                }
                for d in detect_devices()
            ],
            "model_tiers": [t.as_dict() for t in model_tiers(settings.engine)],
            "languages": supported_languages(),
            "offline_processing": True,
        }

    @app.post("/jobs", status_code=202)
    async def create_job(
        file: Annotated[UploadFile, File(description="오디오·영상 파일")],
        language: Annotated[str | None, Form(description="ko·en·ja·zh, 비우면 자동 검출")] = None,
        num_speakers: Annotated[int | None, Form(description="화자 수(비우면 자동 추정)")] = None,
        auto_summary: Annotated[str | None, Form(description="1이면 전사 끝나자마자 회의 정리 자동 생성")]
        = None,
    ):
        filename = file.filename or ""
        if num_speakers is not None and not 1 <= num_speakers <= 8:
            raise HTTPException(status_code=422, detail="num_speakers는 1~8 사이여야 합니다.")
        try:
            check_supported(filename)
        except MediaError as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc

        try:
            requested = normalize_language(language)
        except UnsupportedLanguage as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        job = store.new_job(filename)
        upload = store.job_dir(job.id) / f"upload{extension_of(filename)}"

        size = 0
        try:
            with upload.open("wb") as sink:
                while chunk := await file.read(_CHUNK):
                    size += len(chunk)
                    if size > settings.max_upload_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=f"파일이 너무 큽니다(상한 {settings.max_upload_bytes} 바이트)",
                        )
                    sink.write(chunk)
        except HTTPException:
            store.discard(job.id)
            raise
        finally:
            await file.close()

        if size == 0:
            store.discard(job.id)
            raise HTTPException(status_code=400, detail="빈 파일입니다.")

        try:
            active = get_engine()
        except MediaError as exc:
            store.discard(job.id)
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        run_job_async(
            store,
            settings,
            active,
            job.id,
            upload,
            requested,
            num_speakers,
            auto_summary=auto_summary in ("1", "true", "yes", "on"),
            summarizer=app.state.summarizer,
        )
        job.language = requested
        job.detection_skipped = requested is not None
        return job.as_dict()

    @app.get("/jobs/{job_id}")
    def get_job(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="그런 작업이 없습니다.")
        return job.as_dict(include_transcript=False)

    @app.get("/jobs/{job_id}/transcript")
    def get_transcript(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="그런 작업이 없습니다.")
        if job.state == "failed":
            return JSONResponse(status_code=409, content={"id": job.id, "state": job.state, "error": job.error})
        if job.state != "done":
            return JSONResponse(status_code=409, content={"id": job.id, "state": job.state, "progress": job.progress})
        # AC-1: words 배열(word·start·end)을 전사문과 함께 돌려준다.
        return {
            "id": job.id,
            "state": job.state,
            "text": _readable(job),
            "transcript": job.transcript,
            "words": list(job.words),
            "segments": [dict(s) for s in job.segments],
            "speakers": job.speaker_list(),
            "diarization": dict(job.diarization),
            **job.language_dict(settings.language_threshold),
        }

    @app.get("/jobs/{job_id}/speakers")
    def get_speakers(job_id: str):
        """화자별 라벨과 발화 수, 화자 구간(Issue #6)."""
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="그런 작업이 없습니다.")
        if job.state == "failed":
            return JSONResponse(status_code=409, content={"id": job.id, "state": job.state, "error": job.error})
        if job.state != "done":
            return JSONResponse(
                status_code=409,
                content={"id": job.id, "state": job.state, "progress": job.progress},
            )
        return {
            "id": job.id,
            "speakers": job.speaker_list(),
            "diarization": dict(job.diarization),
        }

    @app.patch("/jobs/{job_id}/speakers")
    def rename_speakers(job_id: str, body: SpeakerLabelsRequest):
        """화자 라벨을 사람 이름으로 바꾼다(Issue #6 AC-3). 저장 후 조회에 유지된다.

        본문은 ``{"labels": {"S1": "김민수"}}`` 꼴이다. 키를 감싸 두면 나중에
        필드를 더해도 뜻이 흔들리지 않는다.
        """
        labels = body.labels
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="그런 작업이 없습니다.")
        if job.state != "done":
            raise HTTPException(status_code=409, detail="완료된 작업만 라벨을 바꿀 수 있습니다.")
        known = {speaker["speaker"] for speaker in job.speaker_list()}
        unknown = sorted(set(labels) - known)
        if unknown:
            raise HTTPException(status_code=422, detail=f"없는 화자입니다: {', '.join(unknown)}")
        cleaned = {}
        for key, value in labels.items():
            name = (value or "").strip()
            if not name or len(name) > 40:
                raise HTTPException(status_code=422, detail="라벨은 1~40자여야 합니다.")
            cleaned[key] = name
        store.update(job_id, speaker_labels={**job.speaker_labels, **cleaned})
        return {"id": job.id, "speakers": job.speaker_list(), "text": _readable(job)}

    @app.get("/jobs/{job_id}/language")
    def get_language(job_id: str):
        """검출 언어와 신뢰도만 따로 본다(Issue #8)."""
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="그런 작업이 없습니다.")
        if job.state == "failed":
            return JSONResponse(status_code=409, content={"id": job.id, "state": job.state, "error": job.error})
        if job.state != "done":
            return JSONResponse(
                status_code=409,
                content={"id": job.id, "state": job.state, "progress": job.progress},
            )
        return {"id": job.id, "state": job.state, **job.language_dict(settings.language_threshold)}

    @app.get("/jobs/{job_id}/words")
    def get_words(job_id: str):
        """단어 타임스탬프만 따로 본다(자막·편집기용)."""
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="그런 작업이 없습니다.")
        if job.state == "failed":
            return JSONResponse(status_code=409, content={"id": job.id, "state": job.state, "error": job.error})
        if job.state != "done":
            return JSONResponse(status_code=409, content={"id": job.id, "state": job.state, "progress": job.progress})
        return {"id": job.id, "state": job.state, "words": list(job.words)}

    @app.post("/jobs/{job_id}/translate")
    def translate_job_route(job_id: str, body: TranslationRequest):
        """전사 결과를 다른 언어로 번역한다(Issue #9).

        본문은 ``{"target": "en"}``이고 ``source``를 주지 않으면 전사에서 검출한
        언어를 쓴다. 세그먼트마다 ``text``(원문)와 ``translated_text``(번역문)를
        나란히 주고, ``start``·``end``는 원문 그대로 둔다(AC-2).
        """
        from .translate import TranslationError, translate_job

        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="그런 작업이 없습니다.")
        if job.state == "failed":
            return JSONResponse(status_code=409, content={"id": job.id, "state": job.state, "error": job.error})
        if job.state != "done":
            return JSONResponse(
                status_code=409,
                content={"id": job.id, "state": job.state, "progress": job.progress},
            )
        try:
            result = translate_job(job, settings, body.target, body.source)
        except UnsupportedLanguage as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except TranslationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        store.update(job_id, translations={**job.translations, result.target: result.as_dict()})
        return {"id": job.id, **result.as_dict()}

    @app.get("/jobs/{job_id}/translation/{target}")
    def get_translation(job_id: str, target: str):
        """이미 만든 번역을 다시 조회한다(없으면 404)."""
        try:
            code = normalize_language(target)
        except UnsupportedLanguage as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="그런 작업이 없습니다.")
        if code is None or code not in job.translations:
            raise HTTPException(status_code=404, detail="그 언어로 번역한 적이 없습니다.")
        return {"id": job.id, **job.translations[code]}

    @app.post("/jobs/{job_id}/summarize")
    def summarize_job_route(job_id: str):
        """전사문을 로컬 소형 모델로 요약한다(Issue #13).

        요약·주제·결정사항·할 일(근거 문장 포함)·감정을 돌려주고, 보관 폴더에
        남겨 이후 다시 조회할 수 있게 한다. 외부 API는 부르지 않는다(AC-4).
        """
        from .summarize import SummaryError, save_summary, summarize_job

        job = _done_job_or_error(store, job_id, settings)
        if not isinstance(job, Job):
            return job
        try:
            result = summarize_job(job, settings, summarizer=app.state.summarizer)
        except SummaryError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        payload = result.as_dict()
        saved_at = save_summary(settings, job_id, payload)
        return {"id": job.id, **payload, "saved_at": saved_at}

    @app.get("/jobs/{job_id}/summary")
    def get_summary(job_id: str):
        """이미 만든 요약을 다시 조회한다(없으면 404)."""
        from .summarize import load_summary

        job = _done_job_or_error(store, job_id, settings)
        if not isinstance(job, Job):
            return job
        found = load_summary(settings, job_id)
        if found is None:
            raise HTTPException(status_code=404, detail="아직 요약하지 않았습니다")
        return {"id": job.id, **found}

    # --- 전사 기록에 질문하기(Issue #17) --------------------------------
    @app.post("/jobs/{job_id}/ask")
    def ask_recording(job_id: str, body: AskRequest):
        """기록 하나에 질문한다 — 그 기록의 편집본 세그먼트에서 근거를 고른다(AC-1·AC-2).

        답과 함께 근거(기록 id·시각·화자·문장)를 주고, 근거에서 확인되지 않는
        숫자·이름은 ``unsupported``로 알린다(AC-3). 근거가 없으면 모델을 부르지
        않는다(AC-5).
        """
        from .ask import rank_segments

        question = (body.question or "").strip()
        if not question:
            raise HTTPException(status_code=422, detail="질문이 비어 있습니다")
        job = _done_job_or_error(store, job_id, settings)
        if not isinstance(job, Job):
            return job
        segments = _edited_segments(settings, job) or []
        evidence = rank_segments(
            question,
            segments,
            limit=_evidence_limit(settings, body.limit),
            recording_id=job.id,
            filename=job.filename or job.id,
            labels=dict(getattr(job, "speaker_labels", None) or {}),
        )
        return _answer_response(question, evidence, settings, body.limit, asker=None)

    @app.post("/ask")
    def ask_library(body: AskRequest):
        """보관함 전체에 질문한다 — 색인(#12)에서 근거를 고른다.

        ``recording``을 주면 그 기록으로 범위를 좁힌다.
        """
        from .ask import find_evidence
        from .search import open_index

        question = (body.question or "").strip()
        if not question:
            raise HTTPException(status_code=422, detail="질문이 비어 있습니다")
        evidence = find_evidence(
            open_index(settings),
            question,
            recording_id=(body.recording or None),
            limit=_evidence_limit(settings, body.limit),
        )
        return _answer_response(
            question, _with_speaker_names(store, evidence), settings, body.limit, asker=None
        )

    @app.get("/jobs/{job_id}/export/{fmt}")
    def export_job(job_id: str, fmt: str):
        """전사 결과를 SRT·WebVTT·TXT·JSON 파일로 내려받는다(Issue #11).

        화자 라벨을 바꿨으면 자막에도 그 이름이 쓰인다(AC-4). 같은 작업은 같은
        바이트를 돌려준다(AC-3) — 내려받은 파일을 그대로 비교할 수 있다.
        """
        from .edits import edited_job
        from .export import filename_for, format_info, is_supported, render

        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="그런 작업이 없습니다.")
        if not is_supported(fmt):
            # 형식 이름이 틀린 것은 작업 상태와 무관하게 415로 알린다.
            raise HTTPException(
                status_code=415,
                detail=f"지원하지 않는 형식입니다: {fmt} (srt·vtt·txt·json)",
            )
        if job.state == "failed":
            return JSONResponse(
                status_code=409,
                content={"id": job.id, "state": job.state, "error": job.error},
            )
        if job.state != "done":
            return JSONResponse(
                status_code=409,
                content={"id": job.id, "state": job.state, "progress": job.progress},
            )
        # 편집한 세그먼트가 있으면 그것을 내보낸다 — 고친 문장이 자막에 반영된다.
        body = render(fmt, edited_job(job, settings))
        headers = {
            "Content-Disposition": f'attachment; filename="{filename_for(job.id, fmt)}"',
            # 같은 작업·같은 형식이면 같은 바이트임을 알린다.
            "X-Content-SHA256": _sha256(body),
            "Cache-Control": "no-store",
        }
        return Response(
            content=body.encode("utf-8"),
            media_type=format_info(fmt)["mime"],
            headers=headers,
        )

    # --- 기록 보관함·검색(Issue #12) -------------------------------------
    @app.get("/recordings")
    def list_recordings(limit: int = 20, offset: int = 0):
        """보관한 전사 기록 목록 — 최신순."""
        from .search import open_index

        index = open_index(settings)
        items = index.list_recordings(limit=max(1, min(limit, 100)), offset=max(0, offset))
        return {"items": items, "total": index.count_recordings()}

    @app.get("/recordings/{recording_id}")
    def get_recording(recording_id: str):
        """기록 하나의 정보와 세그먼트."""
        from .search import open_index

        found = open_index(settings).get_recording(recording_id, with_segments=True)
        if found is None:
            raise HTTPException(status_code=404, detail="그 기록이 없습니다")
        return found

    @app.delete("/recordings/{recording_id}")
    def delete_recording(recording_id: str):
        """기록을 지운다 — 목록·검색·보관 파일에서 함께 사라진다(AC-4)."""
        from .search import remove_recording

        if not remove_recording(settings, recording_id):
            raise HTTPException(status_code=404, detail="그 기록이 없습니다")
        app.state.store.discard(recording_id)
        app.state.editors.pop(recording_id, None)
        return {"id": recording_id, "deleted": True}

    # --- 고유명사 사전(Issue #21) ----------------------------------------
    @app.get("/hotwords")
    def get_hotwords():
        """등록한 고유명사 목록."""
        from .hotwords import default_path, get_hotwords as load_hotwords

        return {"words": load_hotwords(default_path(settings))}

    @app.put("/hotwords")
    def put_hotwords(body: HotwordsRequest):
        """사전을 통째로 바꾼다. 전사에 즉시 반영된다."""
        from .hotwords import HotwordError, default_path, set_hotwords

        try:
            words = set_hotwords(default_path(settings), body.words)
        except HotwordError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return {"words": words}

    @app.post("/hotwords", status_code=201)
    def add_hotword_route(body: dict):
        """낱말 하나를 추가한다. 본문은 ``{"word": "김경민"}``."""
        from .hotwords import HotwordError, add_hotword, default_path

        word = str(body.get("word", "")).strip()
        if not word:
            raise HTTPException(status_code=422, detail="낱말이 필요합니다.")
        try:
            words = add_hotword(default_path(settings), word)
        except HotwordError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return {"words": words}

    @app.delete("/hotwords")
    def delete_hotword_route(body: dict):
        """낱말 하나를 뺀다. 본문은 ``{"word": "김경민"}``."""
        from .hotwords import default_path, remove_hotword

        word = str(body.get("word", "")).strip()
        if not word:
            raise HTTPException(status_code=422, detail="낱말이 필요합니다.")
        return {"words": remove_hotword(default_path(settings), word)}

    @app.get("/jobs/{job_id}/hotword-candidates")
    def hotword_candidates(job_id: str):
        """이 기록에서 자주 나오는 낱말 — 편집기에서 사전으로 올릴 후보."""
        from .hotwords import candidates_from_text, default_path, get_hotwords as load_hotwords

        job = _done_job_or_error(store, job_id, settings)
        if not isinstance(job, Job):
            return job
        segments = _edited_segments(settings, job) or []
        text = " ".join(str(s.get("text", "")) for s in segments) or (job.transcript or "")
        known = {w.lower() for w in load_hotwords(default_path(settings))}
        words = [w for w in candidates_from_text(text) if w.lower() not in known]
        return {"words": words}

    # --- 노트 내보내기·연동(Issue #14) ----------------------------------
    @app.get("/jobs/{job_id}/note")
    def export_note(job_id: str, fmt: str = "md", save: bool = False):
        """Obsidian·Notion이 읽는 Markdown·JSON을 만든다(Issue #14 AC-1).

        ``save=true``면 연동 폴더에도 쓴다 — 같은 기록은 같은 파일을 덮어쓴다(AC-2).
        """
        from .notes import NoteError, export_to_folder, render

        job, error = _deliverable(settings, store, job_id)
        if error is not None:
            return error
        segments = _edited_segments(settings, job)
        try:
            body = render(fmt, job, segments)
            written = export_to_folder(settings, job, segments) if save else []
        except NoteError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        media = "application/json; charset=utf-8" if fmt.lower() in {"notion", "json"} else "text/markdown; charset=utf-8"
        return Response(
            content=body.encode("utf-8"),
            media_type=media,
            headers={
                "Content-Disposition": f'attachment; filename="{job_id}.{_extension(fmt)}"',
                "X-Note-Files": str(len(written)),
                "Cache-Control": "no-store",
            },
        )

    @app.post("/jobs/{job_id}/integrations/{kind}")
    def run_integration(job_id: str, kind: str):
        """연동 하나를 실행한다(폴더 저장·웹훅). 실패해도 사유만 기록한다(AC-4)."""
        from .notes import DeliveryError, deliver

        job, error = _deliverable(settings, store, job_id)
        if error is not None:
            return error
        if kind.lower() not in {"folder", "webhook"}:
            raise HTTPException(status_code=404, detail=f"모르는 연동입니다: {kind}")
        try:
            state = deliver(settings, job, kind, _edited_segments(settings, job))
        except DeliveryError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"id": job.id, **state}

    @app.get("/jobs/{job_id}/integrations")
    def integration_state(job_id: str):
        """연동별 마지막 결과와 실패 사유 — 화면의 재시도 버튼이 이것을 본다."""
        from .notes import deliveries

        job, error = _deliverable(settings, store, job_id)
        if error is not None:
            return error
        return {"id": job.id, "items": deliveries(settings, job.id)}

    # --- 읽기 전용 공유 링크(Issue #14 AC-3) -----------------------------
    @app.post("/recordings/{recording_id}/share")
    def create_share_link(recording_id: str, body: ShareRequest | None = None):
        """읽기 전용 공유 링크를 만든다. 범위는 transcript·segments·full."""
        from .share import ShareError, create_share, list_shares

        if app.state.store.get(recording_id) is None:
            from .search import open_index

            if open_index(settings).get_recording(recording_id) is None:
                raise HTTPException(status_code=404, detail="그 기록이 없습니다")
        try:
            created = create_share(settings, recording_id, (body.scope if body else None))
        except ShareError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {**created, "shares": list_shares(settings, recording_id)}

    @app.get("/recordings/{recording_id}/share")
    def recording_shares(recording_id: str):
        """이 기록의 공유 링크 목록(토큰 원문은 만들 때만 돌려줬다)."""
        from .share import list_shares

        return {"id": recording_id, "items": list_shares(settings, recording_id)}

    @app.delete("/recordings/{recording_id}/share/{token}")
    def delete_share_link(recording_id: str, token: str):
        """공유 링크를 회수한다 — 이후 그 링크는 404."""
        from .share import resolve, revoke

        found = resolve(settings, token)
        if found is None or found.get("recording_id") != recording_id:
            raise HTTPException(status_code=404, detail="그런 공유 링크가 없습니다")
        revoke(settings, token)
        return {"id": recording_id, "revoked": True}

    # --- 보관함 기록 회의 정리 -------------------------------------------
    @app.post("/recordings/{recording_id}/summarize")
    def summarize_recording_route(recording_id: str):
        """보관함의 기록을 회의 정리로 요약한다.

        전사 작업이 메모리에 남아 있지 않아도(서버 재시작 후) 색인의
        세그먼트를 써서 된다. 만든 정리는 <recording>/summary.json에
        남고, ``GET``으로 다시 볼 수 있다. 기존 요약은 덮어쓴다.
        """
        from .summarize import SummaryError, save_summary, summarize_recording

        from .search import open_index

        if open_index(settings).get_recording(recording_id) is None:
            raise HTTPException(status_code=404, detail="그 기록이 없습니다")
        try:
            result = summarize_recording(settings, recording_id, summarizer=app.state.summarizer)
        except SummaryError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        payload = result.as_dict()
        saved_at = save_summary(settings, recording_id, payload)
        return {"id": recording_id, **payload, "saved_at": saved_at}

    @app.get("/recordings/{recording_id}/summary")
    def get_recording_summary(recording_id: str):
        """이 기록의 회의 정리(없으면 404)."""
        from .summarize import load_summary

        from .search import open_index

        if open_index(settings).get_recording(recording_id) is None:
            raise HTTPException(status_code=404, detail="그 기록이 없습니다")
        found = load_summary(settings, recording_id)
        if found is None:
            raise HTTPException(status_code=404, detail="아직 회의 정리가 없습니다")
        return {"id": recording_id, **found}

    @app.get("/shared/{token}", response_class=HTMLResponse)
    def shared_page(token: str, format: str = ""):
        """공유 링크 — 브라우저는 화면, ``?format=json``은 JSON(AC-3)."""
        from .share import resolve
        from .web import page

        # 링크가 없으면 화면도 주지 않는다(404).
        if resolve(settings, token) is None:
            raise HTTPException(status_code=404, detail="그런 공유 링크가 없습니다")
        if format.lower() == "json":
            return JSONResponse(content=_shared_payload(settings, token))
        return HTMLResponse(content=page("shared.html"))

    @app.api_route(
        "/shared/{token}",
        methods=["POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    def shared_write_refused(token: str):
        """공유 링크로는 쓰기·수정·삭제를 할 수 없다(AC-3: 403)."""
        raise HTTPException(status_code=403, detail="공유 링크는 읽기 전용입니다")

    @app.get("/search")
    def search_recordings(q: str = "", limit: int = 20, recording: str | None = None):
        """전사문 전문 검색 — 그 말이 나온 세그먼트와 시각을 돌려준다."""
        from .search import open_index

        if not q.strip():
            return {"query": q, "items": [], "total": 0}
        hits = open_index(settings).search(
            q, limit=max(1, min(limit, 100)), recording_id=recording
        )
        return {"query": q, "items": [hit.as_dict() for hit in hits], "total": len(hits)}

    @app.get("/live", response_class=HTMLResponse)
    def live_page():
        """실시간 대화 화면(Issue #30) — 브라우저 마이크 → 전사·질문·음성 답변."""
        from .web import page

        return page("live.html")

    @app.get("/library", response_class=HTMLResponse)
    def library_page():
        """기록 목록·검색 화면."""
        from .web import page

        return page("library.html")

    @app.get("/editor/{job_id}", response_class=HTMLResponse)
    def editor_page(job_id: str):
        """편집 화면(Issue #10) — 파형·전사문을 같은 시간축에 그린다."""
        from .web import page

        return page("editor.html")

    @app.get("/jobs/{job_id}/edit")
    def get_editable(job_id: str):
        """편집 화면이 필요한 것을 한 번에 준다(Issue #10).

        세그먼트(편집본이 있으면 그것), 파형 봉우리, 재생용 오디오 주소,
        되돌리기 가능 여부를 담는다.
        """
        from .edits import edited_job, load_segments, saved_info
        from .waveform import WaveformError, duration_of, peaks

        job = _done_job_or_error(store, job_id, settings)
        if not isinstance(job, Job):
            return job
        segments = load_segments(settings, job_id) or [dict(s) for s in job.segments]
        if not segments:
            segments = _fallback_segments(job)
        audio = job.audio_path
        values: list[float] = []
        duration = job.duration_seconds
        if audio:
            try:
                values = peaks(Path(audio))
                duration = duration_of(Path(audio)) or duration
            except WaveformError:
                values = []
        editor = _editor_for(app, job_id, segments)
        return {
            "id": job.id,
            "filename": job.filename,
            "duration_seconds": round(float(duration), 3),
            "segments": editor.segments,
            "waveform": values,
            "audio_url": f"/jobs/{job.id}/audio" if audio else None,
            "can_undo": editor.can_undo,
            "can_redo": editor.can_redo,
            "labels": dict(job.speaker_labels),
            **saved_info(settings, job_id),
        }

    @app.post("/jobs/{job_id}/edit")
    def apply_edit(job_id: str, body: EditRequest):
        """편집 한 단계를 적용하고 저장한다(Issue #10).

        성공하면 편집한 세그먼트와 저장 시각을 돌려준다. 화면은 이 시각을 보고
        "저장됨"을 표시하므로, 서버가 저장하지 못했는데 저장됐다고 보이지 않는다.
        """
        from .edit import EditError, delete, edit_text, merge, split
        from .edits import load_segments, save_segments, saved_info

        job = _done_job_or_error(store, job_id, settings)
        if not isinstance(job, Job):
            return job
        existing = load_segments(settings, job_id) or [dict(s) for s in job.segments]
        if not existing:
            existing = _fallback_segments(job)
        editor = _editor_for(app, job_id, existing)
        try:
            if body.operation == "text":
                if body.index is None or body.text is None:
                    raise EditError("text 편집에는 index와 text가 필요합니다")
                segments = editor.apply(edit_text, body.index, body.text)
            elif body.operation == "split":
                if body.index is None or body.at is None:
                    raise EditError("split 편집에는 index와 at이 필요합니다")
                segments = editor.apply(split, body.index, body.at)
            elif body.operation == "merge":
                if body.index is None:
                    raise EditError("merge 편집에는 index가 필요합니다")
                segments = editor.apply(merge, body.index)
            elif body.operation == "delete":
                if body.index is None:
                    raise EditError("delete 편집에는 index가 필요합니다")
                segments = editor.apply(delete, body.index)
            elif body.operation == "undo":
                segments = editor.undo()
            elif body.operation == "redo":
                segments = editor.redo()
            else:
                raise EditError(f"모르는 편집입니다: {body.operation}")
        except EditError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        saved_at = save_segments(settings, job_id, segments)
        store.update(job_id, segments_saved_at=saved_at)
        # 고친 문장이 검색에도 바로 잡히도록 색인을 다시 쓴다(Issue #12).
        try:
            from .search import index_job

            index_job(settings, job, segments)
        except Exception:  # pragma: no cover - 색인은 부가 기능
            pass
        return {
            "id": job_id,
            "segments": segments,
            "saved_at": saved_at,
            "can_undo": editor.can_undo,
            "can_redo": editor.can_redo,
            "count": len(segments),
            **saved_info(settings, job_id),
        }

    @app.get("/jobs/{job_id}/audio")
    def job_audio(job_id: str):
        """편집 화면 재생용 오디오(Issue #10 AC-4).

        ``FileResponse``가 Range 요청을 처리하므로 브라우저가 일부만 받아
        원하는 지점부터 바로 재생할 수 있다.
        """
        job = _done_job_or_error(store, job_id, settings)
        if not isinstance(job, Job):
            return job
        if not job.audio_path or not Path(job.audio_path).exists():
            raise HTTPException(status_code=404, detail="이 작업의 오디오가 남아 있지 않습니다.")
        return FileResponse(job.audio_path, media_type="audio/wav", filename=f"{job_id}.wav")

    @app.post("/tts")
    def synthesize_tts(body: AskRequest):
        """답변 텍스트를 로컬 TTS로 WAV로 합성한다(Issue #27 AC-1·AC-3).

        텍스트는 질문 본문(``question``)에 실어 준다. 비로컬 TTS 주소는 합성을
        보내기 **전에** 거절한다(AC-3). 합성 실패·꺼짐은 404(클라이언트는
        텍스트 답변으로 유지한다, AC-2).
        """
        from .tts import DEFAULT_MAX_CHARS, TTSError, build_tts, store_audio, tts_available

        text = (body.question or "").strip()
        if not text:
            raise HTTPException(status_code=422, detail="합성할 문장이 비어 있습니다")
        if len(text) > DEFAULT_MAX_CHARS:
            raise HTTPException(
                status_code=422, detail=f"합성할 문장이 {DEFAULT_MAX_CHARS}자를 넘습니다"
            )
        if not getattr(settings, "tts", True) or not tts_available(settings):
            raise HTTPException(status_code=404, detail="이 컴퓨터에 로컬 TTS가 없습니다")
        try:
            data = build_tts(settings)(text)
        except TTSError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        url = store_audio(settings, data)
        return {"url": url, "text": text}

    @app.get("/files/tts/{name}")
    def tts_file(name: str):
        """합성한 답변 음성을 브라우저에서 재생한다(Issue #27 AC-1).

        보관함(``data_dir/tts``) 안 파일만 준다 — 경로 탈출은 404.
        """
        base = (Path(settings.data_dir) / "tts").resolve()
        path = (base / name).resolve()
        if path.parent != base or not path.exists():
            raise HTTPException(status_code=404, detail="그런 음성이 없습니다")
        return FileResponse(path, media_type="audio/wav", filename=name)

    @app.get("/sessions/{session_id}/transcript")
    def get_session(session_id: str):
        session = sessions.get(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="그런 세션이 없습니다.")
        return session.as_dict()

    @app.websocket("/stream")
    async def stream(websocket: WebSocket):
        """마이크 오디오(16kHz 모노 PCM16)를 받아 부분·확정 전사문을 돌려준다.

        클라이언트가 먼저 ``{"session_id": str|null}`` JSON을 보내 세션을 연다.
        서버는 ``{"type": "ready", "session_id": ...}``로 답한 뒤,
        binary 프레임을 오디오로 받고 발화가 확정될 때마다
        ``{"type": "final", "segment": {...}, "text": ...}``을 보낸다.
        """
        await websocket.accept()
        session = None
        streamer = None
        # 침묵 감지 자동 질문(Issue #31) 상태.
        auto_ask_s = settings.live_auto_ask_s
        last_audio_at: float | None = None  # 마지막 "소리" 프레임 수신 시각(monotonic)
        last_final_text: str | None = None  # 마지막 확정 전사문(세션 전체)
        last_session_len: int = 0  # 직전 final의 세션 전사 길이 — 이번 발화가 몇 글자인지 알기 위해(#47)
        last_utterance_text: str | None = None  # 마지막 확정 **발화** — 자동 질문은 이걸 쓴다(#47)
        vad_speaking = False  # 지금 발화 진행 중인지(VAD pending) — 소비 스레드가 쓰고 워치가 읽음
        answer_tasks: set[asyncio.Task] = set()
        # 문장 단위 합성 태스크들(Issue #32) — 재생을 중단하면 남은 것을 취소한다.
        tts_tasks: set[asyncio.Task] = set()
        # 지금 답이 누구의 것이냐(중단 프레임을 그 id로 보낸다). 중단은 답당 1회.
        last_answer_task_id: str | None = None
        interrupted_answers: set[str] = set()
        # 새 답변 시작 시 이전 답변을 중단시킨 프레임 전송 태스크들(Issue #36).
        interrupt_tasks: set[asyncio.Task] = set()
        # 답변 모드(Issue #38): 회의 근거(evidence) / 자유 대화(chat).
        # hello에서 정하고, 이후 ``ask`` 메시지가 모드를 바꿀 수 있다.
        live_mode = "evidence"
        chat_history: list[dict] = []  # 자유 대화 모드의 앞뒤 말
        auto_ask_stop = asyncio.Event()
        watcher: asyncio.Task | None = None
        try:
            hello = await websocket.receive_json()
            try:
                requested = normalize_language(hello.get("language"))
            except UnsupportedLanguage as exc:
                await websocket.send_json({"type": "error", "detail": str(exc)})
                await websocket.close(code=1008)
                return
            session = sessions.get_or_create(hello.get("session_id"), requested)
            from .live import normalize_mode

            live_mode = normalize_mode(hello.get("mode"))
            try:
                active = get_stream_engine()
            except MediaError as exc:
                await websocket.send_json({"type": "error", "detail": str(exc)})
                await websocket.close(code=1011)
                return
            streamer = StreamTranscriber(session, active, settings)
            await websocket.send_json(
                {
                    "type": "ready",
                    "session_id": session.session_id,
                    "segments": [s.as_dict() for s in session.segments],
                    "text": session.transcript(),
                    "language": session.language,
                    "detection_skipped": session.detection_skipped,
                    "mode": live_mode,
                    # 웹 검색이 켜져 있는지 화면에 알린다 — 검색어가 밖으로
                    # 나가는 기능이라 사용자가 알고 있어야 한다(Issue #43).
                    "web_search": bool(settings.web_search),
                }
            )

            # 전사는 **스레드**에서 돌린다(Issue #22). async 함수 안에서 동기 전사를
            # 부르면 그동안 이벤트 루프가 막혀 오디오 수신·하트비트·다른 HTTP 요청이
            # 모두 멈췄다(17초 발화에서 /health조차 응답하지 못했다).
            # 수신은 계속 하고, 소비가 밀리면 큐 상한으로 막는다.
            audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue(
                maxsize=settings.stream_queue_chunks
            )
            send_lock = asyncio.Lock()
            dropped = 0
            stopping = False

            async def send(payload: dict) -> None:
                async with send_lock:
                    try:
                        await websocket.send_json(payload)
                    except RuntimeError:
                        # 닫힌 소켓에 보내는 것은 **오류**가 아니라 "클라이언트가
                        # 떠났다"다 — 태스크는 조용히 멈추고 수신 루프가 끊김을
                        # 알아채 정리한다(별의별 "Task exception never retrieved").
                        raise WebSocketDisconnect(code=1000) from None

            async def consume() -> None:
                nonlocal dropped, last_final_text, last_audio_at, vad_speaking
                nonlocal last_session_len, last_utterance_text
                while True:
                    chunk = await audio_queue.get()
                    if chunk is None:
                        return

                    def _feed(c):
                        # VAD 상태는 **스레드 안에서**만 건든다 — feed와 같은
                        # 호출에서 확인해야 feed(스레드)와 동시에 읽는 경합이 없다.
                        segments = list(streamer.feed(c))
                        return segments, bool(streamer.vad.pending())

                    segments, speaking = await asyncio.to_thread(_feed, chunk)
                    vad_speaking = speaking  # 워치가 다음 틱에서부터 본다
                    # "소리"(발화 진행) 중이거나 확정 구간이 나온 순간이
                    # "마지막 발화"다 — 침묵 타이머는 그 이후부터 쌓인다.
                    # 무음만(마이크 대기)이면 갱신하지 않아 침묵이 쌓인다(AC-2).
                    if speaking or segments:
                        last_audio_at = time.monotonic()
                    for segment in segments:
                        whole = session.transcript()
                        # 이번 발화만(세션 전사에서 직전 final까지를 뺀 것)이
                        # 자유대화 질문 문장이 된다(#47). segment.text가 비어
                        # 있어서도 세션 전사가 채워진 길이(실측: 짧은 발화의
                        # energy VAD는 segment.text를 채우지 않았다).
                        new_text = whole[last_session_len:].strip()
                        last_final_text = whole
                        last_session_len = len(whole)
                        if new_text:
                            last_utterance_text = new_text
                        await send(
                            {
                                "type": "final",
                                "segment": segment.as_dict(),
                                "text": session.transcript(),
                            }
                        )
                    partial = await asyncio.to_thread(streamer.interim)
                    if partial:
                        await send(
                            {"type": "interim", "text": partial, "session_text": session.transcript()}
                        )
                    # 오디오를 버렸으면 소비가 따라잡았으니 그 사실을 알린다.
                    if dropped:
                        await send({"type": "dropped", "chunks": dropped})
                        dropped = 0

            consumer = asyncio.create_task(consume())

            # 세션 질문(Issue #23) — **전사가 도는 동안에도** 답이 흘러야 하므로
            # 별도 태스크에서 만들고, 수신 루프는 즉시 계속한다(AC-3).
            # 문장 단위 합성(Issue #32) — 문장별로 합성해 순서대로 answer_sentence.
            # 전체 합성(answer_audio)도 병렬로 만들어 기존 클라이언트 호환을 유지한다.
            def _tts_task(t):
                tts_tasks.add(t)
                t.add_done_callback(tts_tasks.discard)
                return t

            async def _send_sentence(task_id: str, seq: int, text: str, mark: dict) -> None:
                from .tts import TTSError, build_tts, store_audio

                try:
                    data = await asyncio.to_thread(build_tts(settings), text)
                except asyncio.CancelledError:
                    # 재생 중단으로 취소된 태스크 — 합성 결과도 보내지 않는다.
                    raise
                except TTSError as exc:
                    await send({"type": "tts_error", "id": task_id, "seq": seq, "detail": str(exc)})
                    return
                await send(
                    {"type": "answer_sentence", "id": task_id, "seq": seq, "text": text, "url": store_audio(settings, data), **mark}
                )

            async def _answer_audio_sentences(task_id: str, answer: str, send, mark: dict) -> None:
                from .tts import DEFAULT_MAX_CHARS, split_sentences, tts_available

                if len(answer) > DEFAULT_MAX_CHARS or not tts_available(settings):
                    return  # 합성하지 않을 뿐 — 텍스트 답변은 이미 왔다
                sentences = split_sentences(answer)

                async def sentences_task() -> None:
                    # 순서대로 합성·전송 — 앞 문장이 먼저 도착해야 재생이
                    # 순서대로 된다(AC-1). 중단 취소는 각 문장 대기점에서 발생.
                    for seq, sentence in enumerate(sentences or [answer]):
                        await _send_sentence(task_id, seq, sentence, mark)

                async def full_task() -> None:
                    # 전체 합성 — answer_audio(호환)는 문장들과 병렬로, 뒤에 온다.
                    await _answer_audio(task_id, answer, send)

                _tts_task(asyncio.create_task(sentences_task()))
                _tts_task(asyncio.create_task(full_task()))

            async def _answer_audio(task_id: str, text: str, send) -> None:
                from .tts import DEFAULT_MAX_CHARS, TTSError, build_tts, store_audio, tts_available

                if len(text) > DEFAULT_MAX_CHARS or not tts_available(settings):
                    return  # 합성하지 않을 뿐 — 텍스트 답변은 이미 왔다(AC-2)
                try:
                    # say는 프로세스를 켜서 합성한다 — 이벤트 루프를 막지 않는다.
                    data = await asyncio.to_thread(build_tts(settings), text)
                except TTSError as exc:
                    await send({"type": "tts_error", "id": task_id, "detail": str(exc)})
                    return
                await send({"type": "answer_audio", "id": task_id, "url": store_audio(settings, data)})

            async def _answer_live(task_id: str, question: str, sess, send, auto_ask: bool = False) -> None:
                from .live import AskRejected

                mark = {"auto_ask": auto_ask} if auto_ask else {}
                try:
                    await _answer_live_inner(task_id, question, sess, send, mark)
                except (WebSocketDisconnect, RuntimeError, StopIteration):
                    # 클라이언트가 끊긴 뒤에도 태스크는 남는다 — 더 이상 보낼 곳이
                    # 없으니 조용히 끝낸다("Task exception never retrieved" 방지).
                    return

            async def _answer_live_inner(task_id: str, question: str, sess, send, mark: dict) -> None:
                from .live import AskRejected
                try:
                    answerer = get_live_answerer()
                except AskRejected as exc:
                    await send(
                        {"type": "answer_error", "id": task_id, "detail": str(exc), **mark}
                    )
                    return
                segments = [s.as_dict() for s in sess.segments]

                try:
                    # 모드는 세션 상태에 맞춰 매번 읽는다 — 도중에 바뀔 수 있다.
                    gen = answerer.answer(
                        question, segments, mode=live_mode, history=list(chat_history)
                    )
                    while True:
                        # 생성기는 **스레드**에서 다음 이벤트 하나씩 꺼낸다 —
                        # 그래야 모델이 토큰을 뱉는 대로 그 즉시 프레임이 나간다
                        # (모든 이벤트를 쌓으면 첫 토큰이 끝날 때까지 기다린다).
                        # next()는 I/O가 아니면 바로 돌아오므로 이벤트 루프가 막히지 않는다.
                        kind, value = await asyncio.to_thread(gen.__next__)
                        if kind == "evidence":
                            await send(
                                {"type": "answer_evidence", "id": task_id, "evidence": value, **mark}
                            )
                        elif kind == "delta":
                            await send({"type": "answer_delta", "id": task_id, "text": value, **mark})
                        elif kind == "done":
                            await send({"type": "answer_done", "id": task_id, **value.as_dict(), **mark})
                            # 자유 대화 모드는 앞뒤 말을 기억한다 — 다음 답이 흐름을
                            # 이어 가려면 방금 한 말과 방금 한 답이 필요하다.
                            if live_mode == "chat" and value.status == "answered" and value.answer:
                                chat_history.append({"role": "assistant", "text": value.answer})
                            # 답을 음성으로 — **문장 단위로** 합성해 앞 문장이 먼저
                            # 도착한다(Issue #32). 전체 합성(answer_audio)도
                            # 병렬로 유지해 기존 클라이언트는 그대로 동작한다.
                            if getattr(settings, "tts", True) and value.status == "answered" and value.answer:
                                await _answer_audio_sentences(task_id, value.answer, send, mark)
                            break
                except StopIteration:
                    pass
                except AskRejected as exc:
                    await send(
                        {"type": "answer_error", "id": task_id, "detail": str(exc)}
                    )

            # ----------------------------------------------------------
            # 침묵 감지 자동 질문(Issue #31) — 마지막 발화 이후 N초 침묵이면
            # 마지막 확정 전사를 자동으로 질문한다.
            #
            # 침묵이란 **메시지가 안 오는 것**이므로 수신 루프는 막혀 있고,
            # 타이머를 돌릴 **워치 태스크**가 0.25초마다 조건을 본다.
            # 재트리거 방지는 세 가지로: 답변이 진행 중이면 대기, 같은 전사문은
            # 한 번만(명시적 질문으로 이미 물은 말도 포함), 0이면 기능 자체가
            # 꺼진다(AC-3).
            auto_ask_fired_for: str | None = None

            def _interrupt_frame(prev: str) -> asyncio.Task:
                """이전 답변을 중단시킨다는 프레임을 보내는 태스크(Issue #36).

                start_answer는 동기 함수라 await할 수 없다 — 별도 태스크로 보내고
                끊긴 소켓 오류는 삼킨다(더 보낼 곳이 없을 뿐이다).
                """

                async def _send() -> None:
                    try:
                        await send({"type": "answer_interrupted", "id": prev})
                    except (WebSocketDisconnect, RuntimeError):
                        return

                t = asyncio.create_task(_send())
                t.add_done_callback(interrupt_tasks.discard)
                return t

            def start_answer(question: str, auto_ask: bool = False) -> None:
                nonlocal auto_ask_fired_for, last_answer_task_id
                # 새 답변이 시작된다 — 앞 답변의 음성이 아직 합성·재생 중이면
                # 멈춘다(Issue #36 AC-1). 클라이언트도 첫 프레임에서 멈추지만,
                # 서버가 남은 합성을 계속 쌓으면 늦게 도착한 문장이 뒤늦게
                # 재생될 수 있어 여기서도 취소한다.
                if last_answer_task_id is not None and last_answer_task_id not in interrupted_answers:
                    interrupted_answers.add(last_answer_task_id)
                    for t in list(tts_tasks):
                        t.cancel()
                    prev = last_answer_task_id
                    interrupt_tasks.add(
                        _interrupt_frame(prev)
                    )
                task_id = f"ask-{uuid.uuid4().hex[:8]}"
                last_answer_task_id = task_id  # 재생 중 발언 → 중단 프레임을 보낼 id
                task = asyncio.create_task(
                    _answer_live(task_id, question, session, send, auto_ask=auto_ask)
                )
                answer_tasks.add(task)
                task.add_done_callback(answer_tasks.discard)
                if not auto_ask and last_final_text:
                    # 명시적 질문은 "이미 물은 말"로 취급 — 같은 말에 자동
                    # 질문이 또 가서는 안 된다(AC-2의 침묵 중 명시 ask도 포함).
                    auto_ask_fired_for = last_final_text

            async def maybe_auto_ask() -> None:
                nonlocal auto_ask_fired_for
                # 자유 대화 모드(Issue #38)에서는 전사를 **질문으로 삼는다** —
                # 말을 마치면 그 말이 대화 턴이 되어 바로 답한다. 회의 근거
                # 모드에서도 같은 침묵 감지를 쓰지만, 그때 답은 전사 안에서만
                # 고른다(질문이 아니라 근거를 찾는 일) — 그쪽은 게이트를 거치지
                # 않는다(#47: 옆 사람 말이 질문 문장에 섞이지 않도록).
                if auto_ask_s <= 0 or last_audio_at is None or vad_speaking:
                    return  # 꺼짐 · 소리 없었음 · 지금 말하는 중
                text = last_final_text
                if not text or answer_tasks:  # 전사 없음(빈 세션) · 답변 진행 중
                    return
                if auto_ask_fired_for == text:  # 같은 전사문은 재질문 금지
                    return
                if time.monotonic() - last_audio_at < auto_ask_s:
                    return
                auto_ask_fired_for = text
                question = text
                if live_mode == "chat":
                    from .ask_gate import is_likely_question

                    # 질문 형식이 없으면 자동 질문으로 만들지 않는다(#47) —
                    # 옆 사람의 "아 맞다"가 질문에 섞이지 않도록. 질문 문장은
                    # 세션 전체 전사가 아니라 **마지막 확정 발화**다(컨텍스트는
                    # chat_history로 이미 간다). 회의 근거 모드는 그대로
                    # 전체 전사를 쓴다(근거를 찾는 일이니까).
                    if not is_likely_question(last_utterance_text or ""):
                        auto_ask_fired_for = text  # 다시 보지 않는다
                        return
                    question = last_utterance_text or text
                await send({"type": "auto_ask", "question": question})
                if live_mode == "chat":
                    chat_history.append({"role": "user", "text": question})
                start_answer(question, auto_ask=True)

            async def auto_ask_watch() -> None:
                while not auto_ask_stop.is_set():
                    try:
                        await asyncio.wait_for(auto_ask_stop.wait(), timeout=0.25)
                    except asyncio.TimeoutError:
                        pass
                    if auto_ask_stop.is_set():
                        return
                    await maybe_auto_ask()

            watcher = asyncio.create_task(auto_ask_watch())

            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if (audio := message.get("bytes")) is not None:
                    # 사용자가 말하는 중이고, 지금 답의 음성 합성이 진행 중이면
                    # 재생을 중단한다(Issue #32 AC-3) — 남은 합성 태스크만 취소하고,
                    # 텍스트 답변(answer_done)은 이미 왔으므로 유지된다.
                    # "말하는 중"은 **이 프레임 자체**의 에너지로 본다 —
                    # vad.pending()는 소비 스레드 상태라 여기서는 늦게 바뀐다.
                    if (
                        last_answer_task_id is not None
                        and last_answer_task_id not in interrupted_answers
                        and _rms(audio) >= 0.01  # VAD 기본 임계와 같은 크기
                    ):
                        interrupted_answers.add(last_answer_task_id)
                        for t in list(tts_tasks):
                            t.cancel()
                        await send({"type": "answer_interrupted", "id": last_answer_task_id})
                    try:
                        audio_queue.put_nowait(audio)
                    except asyncio.QueueFull:
                        # 소비가 못 따라간다 — 가장 오래된 청크를 버려 지연이 무한히
                        # 쌓이지 않게 한다(마이크 입력이 밀리는 것보다 낫다).
                        try:
                            audio_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                        audio_queue.put_nowait(audio)
                        dropped += 1
                elif message.get("text"):
                    payload = message["text"]
                    if payload.strip() in {"stop", "close"}:
                        stopping = True
                        break
                    # 회의 중 질문(Issue #23) — {"type":"ask","question":"..."}
                    # 전사가 도는 **동안에도** 답이 토큰 단위로 흘러야 하므로
                    # 별도 태스크에서 만들고, 수신 루프는 즉시 계속한다.
                    if payload.lstrip().startswith("{"):
                        try:
                            body = json.loads(payload)
                        except json.JSONDecodeError:
                            await send({"type": "error", "detail": "텍스트는 JSON(ask)이거나 stop이어야 합니다"})
                            continue
                        if body.get("type") == "mode":
                            # 화면이 모드를 바꾸면 즉시 알려 준다(Issue #38). hello는
                            # 연결 때 한 번만 가므로, 이 경로가 없으면 도중에
                            # 바꿔도 다음 발화부터 적용되지 않는다.
                            live_mode = normalize_mode(body.get("mode"))
                            auto_ask_fired_for = None  # 새 모드로 같은 말도 다시 답한다
                            last_utterance_text = None  # 이전 모드의 발화는 새 모드에 안 남는다
                            await send({"type": "mode", "mode": live_mode})
                            continue
                        if body.get("type") == "ask":
                            question = str(body.get("question") or "").strip()
                            if not question:
                                await send({"type": "error", "detail": "질문이 비어 있습니다"})
                                continue
                            if body.get("mode") is not None:
                                live_mode = normalize_mode(body.get("mode"))
                                await send({"type": "mode", "mode": live_mode})
                            if live_mode == "chat":
                                chat_history.append({"role": "user", "text": question})
                            start_answer(question)

            auto_ask_stop.set()
            if watcher is not None:
                await watcher
            await audio_queue.put(None)
            await consumer
            if stopping:
                for segment in await asyncio.to_thread(streamer.flush):
                    await send(
                        {
                            "type": "final",
                            "segment": segment.as_dict(),
                            "text": session.transcript(),
                        }
                    )
                await send({"type": "closed", "text": session.transcript()})
        except WebSocketDisconnect:
            pass
        finally:
            auto_ask_stop.set()
            if watcher is not None and not watcher.done():
                watcher.cancel()
            for t in list(tts_tasks):
                t.cancel()  # 남은 합성(문장·전체)은 연결이 끊겼으니 더 안 한다
            for t in list(interrupt_tasks):
                t.cancel()  # 중단 프레임 전송도 더 보낼 곳이 없다(Issue #36)
            # 연결이 끊겨도 세션의 확정 전사문은 남는다(재연결 시 이어 받는다).
            # 이미 끊긴 소켓의 close()는 RuntimeError 또는 WebSocketDisconnect
            # (1006)를 던진다 — 정상 종료 경로이므로 조용히 넘긴다.
            try:
                await websocket.close()
            except (RuntimeError, WebSocketDisconnect):
                pass

    return app


app = create_app()
