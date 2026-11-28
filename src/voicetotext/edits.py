"""편집 결과 보관 — 새로고침·서버 재시작에도 남는다(Issue #10 AC-1).

작업 폴더(``work_dir/<job_id>``)는 전사가 끝나면 지워진다. 편집 결과와 재생용
오디오는 그와 별개인 ``data_dir/<job_id>``에 둔다. 쓰기는 임시 파일에 쓴 뒤
``os.replace``로 바꿔, 도중에 죽어도 반쯤 쓴 JSON이 남지 않는다.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import time
from pathlib import Path


def job_data_dir(settings, job_id: str) -> Path:
    path = Path(settings.data_dir) / job_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def segments_path(settings, job_id: str) -> Path:
    return job_data_dir(settings, job_id) / "segments.json"


def audio_path(settings, job_id: str) -> Path:
    return job_data_dir(settings, job_id) / "audio.wav"


def load_segments(settings, job_id: str) -> list[dict] | None:
    """저장된 편집본. 없으면 None(아직 편집한 적 없음)."""
    path = segments_path(settings, job_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    segments = data.get("segments")
    return segments if isinstance(segments, list) else None


def save_segments(settings, job_id: str, segments: list[dict]) -> float:
    """편집본을 저장하고 저장 시각(유닉스 초)을 돌려준다."""
    path = segments_path(settings, job_id)
    temporary = path.with_suffix(".json.tmp")
    saved_at = time.time()
    payload = {"segments": segments, "updated_at": saved_at, "revision": _revision(path)}
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporary, path)
    return saved_at


def _revision(path: Path) -> int:
    """저장할 때마다 1씩 오르는 번호(화면이 '저장됨'을 확인하는 데 쓴다)."""
    if not path.exists():
        return 1
    try:
        return int(json.loads(path.read_text(encoding="utf-8")).get("revision", 1)) + 1
    except (ValueError, OSError):
        return 1


def saved_info(settings, job_id: str) -> dict:
    """저장 상태 요약 — 저장한 적이 없으면 ``{"saved": False}``."""
    path = segments_path(settings, job_id)
    if not path.exists():
        return {"saved": False}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {"saved": False}
    return {
        "saved": True,
        "updated_at": data.get("updated_at"),
        "revision": data.get("revision", 1),
    }


def persist_audio(settings, job_id: str, source: Path) -> Path | None:
    """재생용 오디오를 data_dir에 남긴다. 원본이 없으면 None."""
    if not source.exists():
        return None
    target = audio_path(settings, job_id)
    if source.resolve() == target.resolve():
        return target
    shutil.copyfile(source, target)
    return target


def edited_job(job, settings):
    """편집본이 저장돼 있으면 그 세그먼트로 바꾼 사본을 준다(Issue #10 AC-1).

    내보내기·번역처럼 세그먼트를 읽는 기능이 편집 결과를 보게 하려는 것이다.
    전사문도 세그먼트에서 다시 만들어, 고친 문장이 내보낸 자막과 본문에 함께 반영된다.
    """
    segments = load_segments(settings, job.id)
    if not segments:
        return job
    from .segments import segments_as_text

    label_of = getattr(job, "speaker_labels", {}) or {}
    prepared = []
    for segment in segments:
        item = dict(segment)
        if not item.get("text", "").strip():
            continue
        prepared.append(item)
    if not prepared:
        return job
    # segments_as_text는 라벨 이름을 받으므로 화자 이름도 여기서 붙여 둔다.
    for item in prepared:
        speaker = item.get("speaker")
        if speaker:
            item["speaker_name"] = label_of.get(speaker, speaker)

    clone = copy.copy(job)
    clone.segments = prepared
    clone.transcript = segments_as_text(prepared) or job.transcript
    return clone
