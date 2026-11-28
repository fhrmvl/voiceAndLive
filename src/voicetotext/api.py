"""REST API: 업로드 → job 생성 → 상태·결과 조회."""

from __future__ import annotations

from typing import Annotated

from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .config import Settings
from .engine import Engine, build_engine
from .jobs import JobStore, run_job_async
from .language import UnsupportedLanguage, language_name, normalize_language, supported_languages
from .media import MediaError, check_supported, extension_of
from .stream import SessionStore, StreamTranscriber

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


def _sha256(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _readable(job) -> str:
    """화자 라벨을 붙인 읽기용 텍스트. 화자 구분이 없으면 전사문 그대로."""
    from .segments import segments_as_text

    if not job.segments:
        return job.transcript
    labeled = any(segment.get("speaker") for segment in job.segments)
    if not labeled:
        return job.transcript
    return segments_as_text(job.segments, job.speaker_labels)


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="voicetotext", version="0.1.0", description="무료·로컬 음성전사 API")
    store = JobStore(settings)
    sessions = SessionStore()
    app.state.sessions = sessions
    app.state.store = store

    def get_engine() -> Engine:
        # 엔진은 첫 전사 때 만들고 재사용한다(모델 로딩이 비싸다).
        nonlocal engine
        if engine is None:
            engine = build_engine(settings)
        return engine

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "engine_configured": settings.engine}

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

        run_job_async(store, settings, active, job.id, upload, requested, num_speakers)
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

    @app.get("/jobs/{job_id}/export/{fmt}")
    def export_job(job_id: str, fmt: str):
        """전사 결과를 SRT·WebVTT·TXT·JSON 파일로 내려받는다(Issue #11).

        화자 라벨을 바꿨으면 자막에도 그 이름이 쓰인다(AC-4). 같은 작업은 같은
        바이트를 돌려준다(AC-3) — 내려받은 파일을 그대로 비교할 수 있다.
        """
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
        body = render(fmt, job)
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
        try:
            hello = await websocket.receive_json()
            try:
                requested = normalize_language(hello.get("language"))
            except UnsupportedLanguage as exc:
                await websocket.send_json({"type": "error", "detail": str(exc)})
                await websocket.close(code=1008)
                return
            session = sessions.get_or_create(hello.get("session_id"), requested)
            try:
                active = get_engine()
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
                }
            )

            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if (audio := message.get("bytes")) is not None:
                    for segment in streamer.feed(audio):
                        await websocket.send_json(
                            {
                                "type": "final",
                                "segment": segment.as_dict(),
                                "text": session.transcript(),
                            }
                        )
                    partial = streamer.interim()
                    if partial:
                        await websocket.send_json(
                            {"type": "interim", "text": partial, "session_text": session.transcript()}
                        )
                elif message.get("text"):
                    payload = message["text"]
                    if payload.strip() in {"stop", "close"}:
                        for segment in streamer.flush():
                            await websocket.send_json(
                                {
                                    "type": "final",
                                    "segment": segment.as_dict(),
                                    "text": session.transcript(),
                                }
                            )
                        await websocket.send_json({"type": "closed", "text": session.transcript()})
                        break
        except WebSocketDisconnect:
            pass
        finally:
            # 연결이 끊겨도 세션의 확정 전사문은 남는다(재연결 시 이어 받는다).
            try:
                await websocket.close()
            except RuntimeError:
                pass

    return app


app = create_app()
