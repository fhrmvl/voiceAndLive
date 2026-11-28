"""REST API: 업로드 → job 생성 → 상태·결과 조회."""

from __future__ import annotations

from typing import Annotated

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from .config import Settings
from .engine import Engine, build_engine
from .jobs import JobStore, run_job_async
from .media import MediaError, check_supported, extension_of

_CHUNK = 1024 * 1024


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="voicetotext", version="0.1.0", description="무료·로컬 음성전사 API")
    store = JobStore(settings)

    def get_engine() -> Engine:
        # 엔진은 첫 전사 때 만들고 재사용한다(모델 로딩이 비싸다).
        nonlocal engine
        if engine is None:
            engine = build_engine(settings)
        return engine

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "engine_configured": settings.engine}

    @app.post("/jobs", status_code=202)
    async def create_job(file: Annotated[UploadFile, File(description="오디오·영상 파일")]):
        filename = file.filename or ""
        try:
            check_supported(filename)
        except MediaError as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc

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

        run_job_async(store, settings, active, job.id, upload)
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
        return {"id": job.id, "state": job.state, "text": job.transcript}

    return app


app = create_app()
