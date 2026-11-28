"""전사 결과 내보내기 — SRT·WebVTT·TXT·JSON (Issue #11).

형식 규칙은 자막 표준을 그대로 따른다.

- SRT: ``HH:MM:SS,mmm --> HH:MM:SS,mmm``, 항목 번호는 1부터, 빈 줄로 구분.
- WebVTT: ``WEBVTT`` 헤더, ``HH:MM:SS.mmm --> HH:MM:SS.mmm``.
- TXT: 화자 라벨을 앞에 붙인 평문 한 줄씩.
- JSON: 전사문·세그먼트·단어·언어·화자를 모두 담은 구조.

출력은 순수 함수다. 같은 자료를 넣으면 같은 바이트가 나와야 골든 파일 비교가
뜻을 가진다(AC-3) — 그래서 ``\\n``을 쓰고 BOM을 넣지 않는다.
"""

from __future__ import annotations

import json

# 형식별 확장자와 MIME (AC-1)
FORMATS: dict[str, dict[str, str]] = {
    "srt": {"extension": "srt", "mime": "application/x-subrip"},
    "vtt": {"extension": "vtt", "mime": "text/vtt; charset=utf-8"},
    "txt": {"extension": "txt", "mime": "text/plain; charset=utf-8"},
    "json": {"extension": "json", "mime": "application/json; charset=utf-8"},
}


def is_supported(fmt: str) -> bool:
    return fmt.lower() in FORMATS


def format_info(fmt: str) -> dict[str, str]:
    try:
        return FORMATS[fmt.lower()]
    except KeyError:
        raise ValueError(f"지원하지 않는 내보내기 형식입니다: {fmt!r} (srt·vtt·txt·json)") from None


def srt_time(seconds: float) -> str:
    """SRT 시각 — 쉼표로 밀리초를 구분한다(AC-3)."""
    return _clock(seconds).replace(".", ",")


def vtt_time(seconds: float) -> str:
    """WebVTT 시각 — 점으로 밀리초를 구분한다(AC-3)."""
    return _clock(seconds)


def _clock(seconds: float) -> str:
    # 반올림은 밀리초 단위에서 한 번만 한다 — 59.999가 00:01:00.000으로 넘어가야 한다.
    total_ms = max(0, int(round(float(seconds) * 1000)))
    hours, rest = divmod(total_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def _speaker_prefix(segment: dict, labels: dict[str, str]) -> str:
    """``화자1: `` 접두. 라벨 이름이 바뀌었으면 그 이름을 쓴다(AC-4)."""
    speaker = segment.get("speaker")
    if not speaker:
        return ""
    return f"{labels.get(speaker, speaker)}: "


def _cues(segments: list[dict], labels: dict[str, str], with_speaker: bool) -> list[dict]:
    """자막 항목으로 정리한다. 빈 문장은 빼고, 시각이 뒤집히면 바로잡는다."""
    cues: list[dict] = []
    for segment in segments:
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        start = float(segment.get("start", 0.0))
        end = float(segment.get("end", start))
        if end < start:
            end = start
        prefix = _speaker_prefix(segment, labels) if with_speaker else ""
        cues.append({"start": start, "end": end, "text": f"{prefix}{text}"})
    return cues


def to_srt(segments: list[dict], labels: dict[str, str] | None = None) -> str:
    labels = labels or {}
    blocks = []
    for index, cue in enumerate(_cues(segments, labels, with_speaker=True), start=1):
        blocks.append(
            f"{index}\n{srt_time(cue['start'])} --> {srt_time(cue['end'])}\n{cue['text']}\n"
        )
    # 항목 사이 빈 줄, 파일 끝에도 개행 하나(SRT 관례)
    return "\n".join(blocks)


def to_vtt(segments: list[dict], labels: dict[str, str] | None = None) -> str:
    labels = labels or {}
    cues = _cues(segments, labels, with_speaker=True)
    if not cues:
        # WebVTT 규격: 헤더 줄 다음에 빈 줄로 헤더 블록을 닫는다.
        return "WEBVTT\n\n"
    lines = ["WEBVTT", ""]
    for index, cue in enumerate(cues, start=1):
        lines.append(str(index))
        lines.append(f"{vtt_time(cue['start'])} --> {vtt_time(cue['end'])}")
        lines.append(cue["text"])
        lines.append("")
    return "\n".join(lines)


def to_txt(segments: list[dict], labels: dict[str, str] | None = None) -> str:
    labels = labels or {}
    lines = [cue["text"] for cue in _cues(segments, labels, with_speaker=True)]
    return ("\n".join(lines) + "\n") if lines else ""


def to_json(job) -> str:
    """전사 결과 전체를 구조로 남긴다(화자는 ``speaker`` 필드, AC-4)."""
    labels = dict(job.speaker_labels or {})
    segments = []
    for segment in job.segments:
        item = {
            "start": round(float(segment.get("start", 0.0)), 3),
            "end": round(float(segment.get("end", 0.0)), 3),
            "text": str(segment.get("text", "")).strip(),
        }
        speaker = segment.get("speaker")
        if speaker:
            item["speaker"] = speaker
            item["speaker_name"] = labels.get(speaker, speaker)
        segments.append(item)
    payload = {
        "id": job.id,
        "state": job.state,
        "language": job.language,
        "transcript": job.transcript,
        "segments": segments,
        "words": list(job.words),
        "speakers": job.speaker_list(),
    }
    # ensure_ascii=False + 고정 들여쓰기 + 개행 유지 → 같은 입력이면 같은 바이트.
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def job_segments(job) -> list[dict]:
    """내보낼 세그먼트를 고른다.

    화자 구분이 없거나 엔진이 단어 시각을 못 준 작업은 ``segments``가 비어 있다.
    그때는 전사문 전체를 한 항목으로 내보낸다 — 빈 파일을 내려보내지 않는다.
    """
    segments = [dict(s) for s in (job.segments or [])]
    if segments:
        return segments
    text = str(getattr(job, "transcript", "") or "").strip()
    if not text:
        return []
    duration = float(getattr(job, "duration_seconds", 0.0) or 0.0)
    return [{"start": 0.0, "end": duration, "text": text}]


def render(fmt: str, job) -> str:
    """형식 이름으로 렌더링한다. 지원하지 않는 형식이면 ``ValueError``."""
    fmt = fmt.lower()
    format_info(fmt)
    segments = job_segments(job)
    if fmt == "srt":
        return to_srt(segments, job.speaker_labels)
    if fmt == "vtt":
        return to_vtt(segments, job.speaker_labels)
    if fmt == "txt":
        return to_txt(segments, job.speaker_labels)
    return to_json(job)


def filename_for(job_id: str, fmt: str) -> str:
    return f"transcript-{job_id}.{format_info(fmt)['extension']}"
