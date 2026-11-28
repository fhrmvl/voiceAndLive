"""전사 작업(job) 저장소와 처리기.

작업 상태: queued → running → done | failed. 진행률은 0~100 정수.
"""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings
from .engine import Engine
from .media import MediaError, cut_chunk, extract_audio, plan_chunks, probe_duration
from .words import clamp_words, refine_words, shift_words, transcribe_words


@dataclass
class Job:
    id: str
    filename: str
    state: str = "queued"
    progress: int = 0
    transcript: str = ""
    words: list[dict] = field(default_factory=list)
    error: str = ""
    duration_seconds: float = 0.0
    created_at: float = field(default_factory=time.time)

    def as_dict(self, *, include_transcript: bool = True) -> dict:
        data = {
            "id": self.id,
            "filename": self.filename,
            "state": self.state,
            "progress": self.progress,
            "duration_seconds": round(self.duration_seconds, 3),
            "created_at": self.created_at,
        }
        if self.error:
            data["error"] = self.error
        if include_transcript:
            data["transcript"] = self.transcript
            data["words"] = list(self.words)
        return data


class JobStore:
    """메모리 저장소. 작업별 작업 폴더를 만들고 끝나면 정리한다."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        Path(settings.work_dir).mkdir(parents=True, exist_ok=True)

    def new_job(self, filename: str) -> Job:
        job = Job(id=uuid.uuid4().hex, filename=filename)
        with self._lock:
            self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def update(self, job_id: str, **changes) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            for key, value in changes.items():
                setattr(job, key, value)

    def job_dir(self, job_id: str) -> Path:
        path = Path(self._settings.work_dir) / job_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def discard(self, job_id: str) -> None:
        shutil.rmtree(Path(self._settings.work_dir) / job_id, ignore_errors=True)


def run_job(store: JobStore, settings: Settings, engine: Engine, job_id: str, upload: Path) -> None:
    """업로드 파일 하나를 끝까지 처리한다. 예외는 job.error로 남긴다."""
    workdir = store.job_dir(job_id)
    try:
        store.update(job_id, state="running", progress=0, error="")
        duration = probe_duration(upload)
        store.update(job_id, duration_seconds=duration)

        audio = extract_audio(upload, workdir / "audio.wav", settings.sample_rate)
        chunks = plan_chunks(duration, settings.chunk_seconds)

        parts: list[str] = []
        words: list[dict] = []
        for index, (start, length) in enumerate(chunks):
            chunk_path = workdir / f"chunk-{index:04d}.wav"
            if len(chunks) == 1:
                chunk_path = audio
            else:
                cut_chunk(audio, chunk_path, start, length, settings.sample_rate)
            segment_words = transcribe_words(engine, chunk_path)
            if segment_words is None:
                # 단어 시각을 못 주는 엔진: 텍스트만 받고 words는 비워 둔다.
                text = engine.transcribe(chunk_path)
                if text:
                    parts.append(text)
            else:
                if segment_words:
                    # Whisper 단어 시각은 침묵을 다음 단어에 붙여 이르다.
                    # VAD 발화 경계에 맞춰 보정한다(AC-3, 무료·로컬).
                    segment_words = refine_words(chunk_path, segment_words, settings.sample_rate, settings.vad)
                if segment_words and start:
                    # 구간 오프셋을 더해 파일 전체 시간축으로 옮긴다(AC-2).
                    segment_words = shift_words(segment_words, start)
                if segment_words:
                    parts.append(" ".join(w["word"] for w in segment_words))
                words.extend(segment_words)
            store.update(job_id, progress=int((index + 1) / len(chunks) * 95))

        store.update(
            job_id,
            transcript=" ".join(parts).strip(),
            words=clamp_words(words, duration),
            progress=100,
            state="done",
        )
    except MediaError as exc:
        store.update(job_id, state="failed", error=str(exc))
    except Exception as exc:  # 엔진 내부 오류 등 — job을 실패로 남기고 서버는 산다
        store.update(job_id, state="failed", error=f"{type(exc).__name__}: {exc}")
    finally:
        store.discard(job_id)
        upload.unlink(missing_ok=True)


def run_job_async(store: JobStore, settings: Settings, engine: Engine, job_id: str, upload: Path) -> None:
    thread = threading.Thread(
        target=run_job, args=(store, settings, engine, job_id, upload), daemon=True
    )
    thread.start()
