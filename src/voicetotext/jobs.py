"""전사 작업(job) 저장소와 처리기.

작업 상태: queued → running → done | failed. 진행률은 0~100 정수.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings
from .engine import Engine
from .language import language_info, normalize_language
from .media import MediaError, cut_chunk, extract_audio, plan_chunks, probe_duration
from .repeats import clean_repeats, looks_hallucinated
from .words import clamp_words, refine_words, shift_words, transcribe_words

log = logging.getLogger(__name__)


@dataclass
class Job:
    id: str
    filename: str
    state: str = "queued"
    progress: int = 0
    transcript: str = ""
    words: list[dict] = field(default_factory=list)
    language: str | None = None
    language_probability: float | None = None
    detected_language: str | None = None
    detection_skipped: bool = False
    segments: list[dict] = field(default_factory=list)
    speaker_labels: dict[str, str] = field(default_factory=dict)
    diarization: dict = field(default_factory=dict)
    # 번역 결과 — 대상 언어 코드 → Translation.as_dict() (Issue #9)
    translations: dict[str, dict] = field(default_factory=dict)
    error: str = ""
    duration_seconds: float = 0.0
    # 편집 화면(Issue #10) — data_dir에 남긴 재생용 오디오. 없으면 None.
    audio_path: str | None = None
    segments_saved_at: float | None = None
    # 자동 회의 정리 — 전사가 끝나면 바로 만든다(2026-11-29).
    summary_saved_at: float | None = None
    summary_error: str = ""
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
        if self.summary_saved_at is not None:
            data["summary_saved_at"] = self.summary_saved_at
        if self.summary_error:
            data["summary_error"] = self.summary_error
        if include_transcript:
            data["transcript"] = self.transcript
            data["words"] = list(self.words)
            data["segments"] = [dict(s) for s in self.segments]
        return data

    def speaker_list(self) -> list[dict]:
        """세그먼트에 등장한 화자와 표시 이름(Issue #6 AC-3)."""
        seen: list[str] = []
        for segment in self.segments:
            speaker = segment.get("speaker")
            if speaker and speaker not in seen:
                seen.append(speaker)
        return [
            {
                "speaker": name,
                "label": self.speaker_labels.get(name, name),
                "segments": sum(1 for s in self.segments if s.get("speaker") == name),
            }
            for name in seen
        ]

    def language_dict(self, threshold: float = 0.5) -> dict:
        """언어 정보만 따로(Issue #8) — 한 번의 전사 결과로 채운다.

        사용자가 언어를 지정했으면 ``detection_skipped``가 참이고 검출값은 비운다(AC-2).
        """
        info = language_info(
            self.language if self.detection_skipped else None,
            self.detected_language,
            self.language_probability,
            threshold,
        )
        return info.as_dict()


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


def _hotword_file(settings: Settings):
    from .hotwords import default_path

    return default_path(settings)


def _user_hotwords(settings: Settings) -> list[str]:
    """사용자가 등록한 고유명사 사전. 파일이 없거나 못 읽으면 빈 목록."""
    from .hotwords import get_hotwords

    try:
        return get_hotwords(_hotword_file(settings))
    except Exception:  # 사전 읽기 실패가 전사를 멈추게 하지 않는다
        return []


def _merged_hints(settings: Settings) -> list[str]:
    """전사에 쓸 어휘 힌트: 설정 힌트(정책 기준) + 고유명사 사전(Issue #21).

    사전은 사용자가 직접 등록한 것이므로 힌트 정책 ``off``여도 쓴다 — 정책은
    기본·설정 힌트의 자동 사용만 다룬다. 힌트 없이 다시 전사하는 판정
    (``auto`` 정책)과 누수 검사는 합친 전체 목록을 대상으로 한다.
    """
    from .hints import parse_hints
    from .hintpolicy import normalize_policy

    configured = (
        [] if normalize_policy(settings.hint_policy) == "off" else parse_hints(settings.language_hints)
    )
    seen = {hint.lower() for hint in configured}
    return configured + [word for word in _user_hotwords(settings) if word.lower() not in seen]


def hint_text(settings: Settings) -> str | None:
    """어휘 힌트 문자열을 만든다(Issue #8 AC-3, #21 — 사전 포함)."""
    from .hints import build_hint

    return build_hint(_merged_hints(settings))


def _hints(settings: Settings) -> list[str]:
    """``auto``·``always`` 정책에서 쓸 어휘 목록(사전 포함)."""
    return _merged_hints(settings)


def _transcribe_with_policy(
    engine, chunk_path, language, settings, hints: list[str]
) -> tuple[list[dict] | None, object]:
    """어휘 힌트 정책에 따라 한 구간을 전사한다(Issue #8 AC-3).

    ``auto``는 힌트를 붙여 전사하고, 결과가 힌트 단어로 뒤덮인 경우(힌트가
    문장을 잠식) 힌트 없이 한 번 더 돌린다. 힌트가 잘 맞으면 두 번 돌지 않는다.

    그 뒤에도 반복 혈상이 남아 있으면 ``strict`` 모드로 한 번 더 전사한다 —
    힌트를 빼고 반복·무음 임계값을 엄하게 둔 호출이다(실사용 대원).
    """
    from .hintpolicy import normalize_policy

    policy = normalize_policy(settings.hint_policy)
    hint = hint_text(settings)
    if not hint:
        words, result = transcribe_words(engine, chunk_path, language, "")
    elif policy == "off":
        # ``off``는 기본·설정 힌트의 자동 사용을 끄는 것이다. 사용자가 직접
        # 등록한 고유명사(Issue #21)는 그대로 쓰되, 재전사 판단은 안 한다.
        words, result = transcribe_words(engine, chunk_path, language, hint)
    else:
        words, result = _transcribe_with_hint_policy(engine, chunk_path, language, hint, hints, policy)
    if result is None or getattr(result, "text", "") == "":
        return words, result

    limit = getattr(settings, "repeat_retry_ratio", 0.5)
    if limit <= 0 or not looks_hallucinated(result.text, threshold=limit):
        return words, result

    # 반복 혈상 — 설정을 바꿔 다시 전사하고 나은 쪽을 쓴다.
    retry_words, retry = _retry_strict(engine, chunk_path, language)
    if retry is None:
        return words, result
    if looks_hallucinated(retry.text, threshold=limit):
        # 다시 돌려도 반복이 남으면 두 번 중 짧고 깨끗한 쪽을 쓴다.
        return (retry_words, retry) if len(retry.text) < len(result.text) else (words, result)
    log.info(
        "repeat retry recovered",
        extra={"event": "repeat_retry", "before": len(result.text), "after": len(retry.text)},
    )
    return retry_words, retry


def _transcribe_with_hint_policy(
    engine, chunk_path, language, hint: str, hints: list[str], policy: str
) -> tuple[list[dict] | None, object]:
    """힌트를 붙여 전사하고, ``auto``면 힌트 지배 여부로 한 번 더 판단한다."""
    from .hintpolicy import hint_dominated, pick

    from .hintpolicy import hint_echo

    hinted_words, hinted = transcribe_words(engine, chunk_path, language, hint)
    if policy != "auto" or hinted is None:
        return hinted_words, hinted
    if not (hint_dominated(hinted.text, hints) or hint_echo(hinted.text, hints)):
        return hinted_words, hinted

    plain_words, plain = transcribe_words(engine, chunk_path, language, "")
    if plain is None:
        return hinted_words, hinted
    chosen_hint, chosen_text = pick([(hint, hinted.text), ("", plain.text)], hints)
    if chosen_hint == "" and chosen_text == plain.text:
        return plain_words, plain
    return hinted_words, hinted


def _retry_strict(engine, chunk_path, language) -> tuple[list[dict] | None, object]:
    """반복 혈상 구간을 엄한 설정으로 다시 전사한다(엔진이 지원할 때만)."""
    from .words import Word

    transcribe = getattr(engine, "transcribe_chunk", None)
    if transcribe is None:
        return None, None
    try:
        retry = transcribe(chunk_path, language=language, hint="", strict=True)
    except TypeError:
        # strict 인자를 모르는 다른 엔진 — 다시 돌리지 않는다.
        return None, None
    except Exception as exc:  # 재시도 실패가 전사 전체를 망치지 않는다
        log.warning("repeat retry failed", extra={"event": "repeat_retry_failed", "error": str(exc)})
        return None, None
    words = [w.as_dict() if isinstance(w, Word) else dict(w) for w in (retry.words or [])]
    return (words if retry.words_supported else None), retry


def rescue_hotwords(
    engine,
    audio: Path,
    workdir: Path,
    words: list[dict],
    settings: Settings,
    language: str | None = None,
) -> list[dict]:
    """오인식된 고유명사 후보의 짧은 창을 힌트로 재전사해 원 표기를 붙인다(Issue #26).

    후보가 없으면 그대로 돌려준다(엔진 호출 0). 재전사 창이 원 표기를 안 주면
    그 창은 기존 출력을 유지한다 — 구제가 망설여도 전사는 안 망가진다.
    """
    from .hotwords import get_hotwords
    from .language import ChunkResult
    from .media import cut_chunk
    from .rescue import find_rescue_windows
    from .words import transcribe_words

    if not getattr(settings, "name_rescue", False):
        return words
    try:
        hotwords = get_hotwords(_hotword_file(settings))
    except Exception:
        return words
    if not hotwords or not words:
        return words

    windows = find_rescue_windows(
        words, hotwords, max_windows=getattr(settings, "name_rescue_max_windows", 6)
    )
    if not windows:
        return words

    out = list(words)
    covered: list[tuple[int, int]] = []
    for index, window in enumerate(windows):
        if any(s <= window["start"] <= e for s, e in covered):
            continue
        start, end = window["start"], window["end"]
        hotword = window["hotword"]
        length = window["end_time"] - window["start_time"] + 0.5
        chunk_path = workdir / f"rescue-{index:02d}.wav"
        try:
            cut_chunk(audio, chunk_path, window["start_time"], length, settings.sample_rate)
            window_words, result = transcribe_words(engine, chunk_path, language, hotword)
        except Exception as exc:  # 구제 실패는 전체 전사에 영향 없다
            log.warning("name rescue window failed", extra={"event": "name_rescue_failed", "error": str(exc)})
            continue
        finally:
            chunk_path.unlink(missing_ok=True)
        if result is None or not window_words:
            continue
        new_text = " ".join(w["word"] for w in window_words)
        if hotword not in new_text:
            continue
        # 재전사 결과가 창 길이를 벗어나면(발화가 창 밖까지 이어진 경우) 붙이지 않는다.
        if len(window_words) > (end - start + 1) + 2:
            continue
        offset = window["start_time"] - out[start]["start"]
        for item in window_words[: end - start + 1]:
            item["start"] = round(max(item["start"] + offset, 0.0), 3)
            item["end"] = round(item["end"] + offset, 3)
        out[start : end + 1] = window_words[: end - start + 1]
        covered.append((start, end))
    return out


def _finish_speakers(
    store: JobStore,
    settings: Settings,
    job_id: str,
    audio: Path,
    duration: float,
    num_speakers: int | None,
    enabled: bool,
) -> None:
    """단어 시각을 세그먼트로 묶고 화자 라벨을 붙인다(Issue #6).

    화자 분리가 실패해도 전사 자체는 살린다 — 라벨 없이 끝내고 사유만 남긴다.
    """
    from .diarize import assign_speakers, diarize
    from .segments import build_segments

    job = store.get(job_id)
    if job is None:
        return
    segments = build_segments(job.words)
    if not enabled or not segments:
        store.update(job_id, segments=segments)
        return
    try:
        result = diarize(
            audio,
            num_speakers=num_speakers,
            method=settings.diarization,
            token=settings.hf_token or None,
        )
    except Exception as exc:  # 모델·토큰 문제 — 전사는 유지한다
        store.update(
            job_id,
            segments=segments,
            diarization={"method": settings.diarization, "speakers": 0, "error": str(exc)},
        )
        return
    assign_speakers(segments, result.turns)
    store.update(
        job_id,
        segments=segments,
        diarization={**result.as_dict(), "turns": [t.as_dict() for t in result.turns]},
    )


def run_job(
    store: JobStore,
    settings: Settings,
    engine: Engine,
    job_id: str,
    upload: Path,
    language: str | None = None,
    num_speakers: int | None = None,
    diarize: bool = True,
    auto_summary: bool = False,
    summarizer=None,
) -> None:
    """업로드 파일 하나를 끝까지 처리한다. 예외는 job.error로 남긴다.

    ``language``가 ``None``이면 첫 구간에서 엔진이 언어를 검출하고, 그 언어를
    나머지 구간에도 고정한다(긴 파일에서 구간마다 언어가 튀는 것을 막는다).
    ``auto_summary``면 전사가 끝나자마자 회의 정리를 만든다 — 실패해도
    전사 결과는 유효하다(사유만 job.summary_error로).
    """
    workdir = store.job_dir(job_id)
    try:
        store.update(job_id, state="running", progress=0, error="")
        duration = probe_duration(upload)
        store.update(job_id, duration_seconds=duration)

        audio = extract_audio(upload, workdir / "audio.wav", settings.sample_rate)
        chunks = plan_chunks(duration, settings.chunk_seconds)

        requested = normalize_language(language)
        store.update(job_id, detection_skipped=requested is not None)
        hints = _hints(settings)

        parts: list[str] = []
        words: list[dict] = []
        pinned = requested
        for index, (start, length) in enumerate(chunks):
            chunk_path = workdir / f"chunk-{index:04d}.wav"
            if len(chunks) == 1:
                chunk_path = audio
            else:
                cut_chunk(audio, chunk_path, start, length, settings.sample_rate)
            segment_words, result = _transcribe_with_policy(
                engine, chunk_path, pinned, settings, hints
            )
            if result is not None and index == 0:
                # 언어는 첫 구간에서만 정하고 나머지 구간에 고정한다(AC-1).
                if pinned is None:
                    pinned = result.language
                store.update(
                    job_id,
                    language=result.language or pinned,
                    detected_language=result.language if result.detected else None,
                    language_probability=result.language_probability,
                )
            if segment_words is None:
                # 단어 시각을 못 주는 엔진: 텍스트만 받고 words는 비워 둔다.
                if result is not None and result.text:
                    parts.append(result.text)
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
                elif result is not None and result.text:
                    # 단어는 없는데 텍스트가 있으면 텍스트를 버리지 않는다.
                    parts.append(result.text)
                words.extend(segment_words)
            store.update(job_id, progress=int((index + 1) / len(chunks) * 95))

        job = store.get(job_id)
        if job is not None and job.language is None:
            # 발화가 없거나 엔진이 언어를 못 준 경우 — 요청 언어가 있으면 그것을 쓴다.
            store.update(job_id, language=pinned)

        # 발화 약한 사전 낱말을 짧은 창 재전사로 구제한다(Issue #26).
        # 실패해도 기존 전사는 그대로 — 구제는 강화이지 필수 경로가 아니다.
        words = rescue_hotwords(engine, audio, workdir, words, settings, pinned)

        # 구제는 words를 바꾼다 — 전사문도 같은 words에서 다시 만든다.
        # (단어 시각을 안 주는 엔진은 words가 비어 parts만 있다.)
        if words:
            transcript = " ".join(w["word"] for w in words)
        else:
            transcript = " ".join(parts)

        store.update(
            job_id,
            transcript=clean_transcript(transcript.strip(), settings),
            words=clamp_words(words, duration),
            progress=98,
        )
        # 화자 라벨까지 붙인 뒤에야 done으로 바꾼다 — 그 전에 done이면 클라이언트가
        # 세그먼트 없는 결과를 완료로 읽는다.
        _finish_speakers(store, settings, job_id, audio, duration, num_speakers, diarize)
        # 편집 화면이 재생·파형을 그리려면 오디오가 남아 있어야 한다.
        # work_dir은 곧 지워지므로 data_dir에 복사해 둔다(Issue #10).
        _keep_for_editor(store, settings, job_id, audio)
        # 기록 보관함에 넣는다(Issue #12) — 색인 실패가 전사 결과를 망치지는 않는다.
        # 다만 조용히 넘기면 색인이 비어도 모르므로 사유는 로그에 남긴다.
        try:
            from .search import index_job

            index_job(settings, store.get(job_id))
        except Exception:  # pragma: no cover - 색인은 부가 기능
            logging.getLogger(__name__).warning("기록 색인 실패: %s", job_id, exc_info=True)
        # 전사가 끝나면 회의 정리를 바로 만든다 — 사용자가 요약 버튼을
        # 안 눌러도 "회의록"이 자동으로 생긴다. 실패해도 전사 결과는
        # 유효하므로 완료 상태로 두고 사유만 남긴다.
        if auto_summary:
            _auto_summarize(store, settings, job_id, summarizer)
        store.update(job_id, progress=100, state="done")
    except MediaError as exc:
        store.update(job_id, state="failed", error=str(exc))
    except Exception as exc:  # 엔진 내부 오류 등 — job을 실패로 남기고 서버는 산다
        store.update(job_id, state="failed", error=f"{type(exc).__name__}: {exc}")
    finally:
        store.discard(job_id)
        upload.unlink(missing_ok=True)


def _auto_summarize(store: JobStore, settings: Settings, job_id: str, summarizer=None) -> None:
    """전사 끝나자마자 회의 정리를 만든다. 실패는 기록만 남기고 끝난다.

    요약은 모델이 도는 데 전사보다 오래 걸리므로, 작업 상태는 ``done``으로
    먼저 끝낸 뒤 요약이 ``summary.json``으로 떨어지면 끝으로 본다 — 사용자가
    "전사 끝"을 기다리다 요약까지 기다리게 하지 않는다.
    """
    import logging

    log = logging.getLogger(__name__)
    job = store.get(job_id)
    if job is None or not (job.transcript or "").strip():
        return
    try:
        from .summarize import SummaryError, save_summary, summarize_job

        result = summarize_job(job, settings, summarizer=summarizer)
        saved_at = save_summary(settings, job_id, result.as_dict())
        store.update(job_id, summary_saved_at=saved_at)
        log.info("auto summary saved", extra={"event": "auto_summary", "job": job_id})
    except SummaryError as exc:
        # 모델·서버 없음 — 전사에는 영향을 주지 않는다.
        store.update(job_id, summary_error=str(exc))
        log.info("auto summary skipped: %s", exc, extra={"event": "auto_summary_skipped", "job": job_id})
    except Exception as exc:  # 요약 실패가 전사 결과를 실패로 만들지는 않는다
        store.update(job_id, summary_error=f"{type(exc).__name__}: {exc}")
        log.warning("auto summary failed", extra={"event": "auto_summary_failed", "error": str(exc)})


def _keep_for_editor(store: JobStore, settings: Settings, job_id: str, audio: Path) -> None:
    """편집 화면용 오디오를 data_dir에 남기고 경로를 작업에 적는다(Issue #10).

    복사가 실패해도 전사 결과는 유효하다 — 재생만 안 되므로 사유를 남기지 않고 넘어간다.
    """
    from .edits import persist_audio

    try:
        kept = persist_audio(settings, job_id, audio)
    except OSError:
        return
    if kept is not None:
        store.update(job_id, audio_path=str(kept))


def clean_transcript(text: str, settings: Settings) -> str:
    """전사문에서 힌트 누수와 반복 혈상을 걷어낸다.

    (1) 어휘 힌트에서 끼어든 토큰(Issue #8 AC-3, #21 — 고유명사 사전 포함)
    — 힌트를 쓰지 않는 설정이면 건드리지 않는다. (2) 반복 혈상("Cloud Cloud
    Cloud…")은 설정과 무관하게 걷어낸다. 문장을 지어내거나 다시 쓰지 않고,
    되풀이만 하나로 줄인다.
    """
    from .hints import strip_leaked_hint
    from .hintpolicy import strip_hint_echo

    # 반복을 먼저 접는다 — 힌트를 먼저 지우면 "Microsoft Teams, Microsoft Teams,
    # …"가 문장 경계마다 끊겨 반복 고리가 깨지고 어중간한 꼬리가 남는다.
    cleaned, _ = clean_repeats(text)
    hints = _merged_hints(settings)
    if hints:
        cleaned = strip_leaked_hint(cleaned, hints)
        cleaned = strip_hint_echo(cleaned, hints)
    return cleaned


def run_job_async(
    store: JobStore,
    settings: Settings,
    engine: Engine,
    job_id: str,
    upload: Path,
    language: str | None = None,
    num_speakers: int | None = None,
    auto_summary: bool = False,
    summarizer=None,
) -> None:
    thread = threading.Thread(
        target=run_job,
        args=(store, settings, engine, job_id, upload, language, num_speakers),
        kwargs={"auto_summary": auto_summary, "summarizer": summarizer},
        daemon=True,
    )
    thread.start()
