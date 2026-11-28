"""전사 결과를 노트 도구로 내보내기 — Markdown·JSON·폴더·웹훅 (Issue #14).

Obsidian은 **YAML frontmatter + Markdown 본문**을 읽고, Notion은 Markdown 가져오기와
블록 JSON을 받는다. 두 도구 모두 유료 구독 없이 쓸 수 있는 형식만 만든다(무료 제약).

설계에서 중요하게 지킨 것:

- **같은 기록은 같은 파일 이름**이 된다(``YYYY-MM-DD-<슬러그>-<id8>.md``). 두 번 내보내면
  같은 파일을 덮어쓸 뿐 새 파일이 생기지 않는다(AC-1·AC-2).
- 쓰기는 임시 파일 → ``os.replace``. 도중에 죽어도 반쯤 쓴 노트가 남지 않는다.
- 웹훅은 실패해도 **사유를 남기고** 다시 시도할 수 있다(AC-4). 사유는
  ``data_dir/integrations.json``에 기록별·대상별로 남는다.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

NOTE_FORMATS = ("md", "notion")
INTEGRATION_KINDS = ("folder", "webhook")

# 노트 파일 이름에 쓸 수 없는 문자(윈도·맥 공통)와 공백.
_UNSAFE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


class NoteError(RuntimeError):
    """노트로 만들 수 없거나 내보낼 수 없을 때."""


class DeliveryError(RuntimeError):
    """연동 대상에 전달하지 못했을 때. 사유는 그대로 기록된다."""


# --- 형식 ------------------------------------------------------------------
def clock(seconds: float) -> str:
    """``mm:ss``(1시간 넘으면 ``h:mm:ss``) — 노트에서 시각을 찾기 쉽게."""
    total = max(0, int(float(seconds or 0)))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _date_of(job) -> str:
    created = float(getattr(job, "created_at", 0.0) or 0.0)
    if created <= 0:
        return datetime.now().astimezone().strftime("%Y-%m-%d")
    return datetime.fromtimestamp(created).astimezone().strftime("%Y-%m-%d")


def _stamp_of(job) -> str:
    created = float(getattr(job, "created_at", 0.0) or 0.0)
    moment = datetime.fromtimestamp(created) if created > 0 else datetime.now()
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def title_of(job) -> str:
    """노트 제목 — 파일 이름에서 확장자를 떼고 쓴다(``회의_1128.wav`` → ``회의_1128``)."""
    name = str(getattr(job, "filename", "") or "").strip() or str(job.id)
    stem = Path(name).stem.strip() or str(job.id)
    return stem


def slug_of(text: str, limit: int = 40) -> str:
    """파일 이름에 쓸 수 있는 형태. 한글은 그대로 두고 공백·기호만 바꾼다."""
    cleaned = _UNSAFE.sub(" ", text or "").strip()
    cleaned = re.sub(r"\s+", "-", cleaned)
    cleaned = cleaned.strip("-.")
    return cleaned[:limit] or "transcript"


def note_filename(job) -> str:
    """**결정적** 파일 이름 — 같은 기록은 언제 내보내도 같은 이름이다(AC-2)."""
    return f"{_date_of(job)}-{slug_of(title_of(job))}-{str(job.id)[:8]}.md"


def _segments(job) -> list[dict]:
    from .export import job_segments

    return job_segments(job)


def _speaker_names(job, segments: list[dict]) -> list[str]:
    labels = dict(getattr(job, "speaker_labels", {}) or {})
    seen: list[str] = []
    for segment in segments:
        speaker = segment.get("speaker")
        if not speaker:
            continue
        name = labels.get(speaker, speaker)
        if name not in seen:
            seen.append(name)
    return seen


def _yaml_string(value: str) -> str:
    """frontmatter에 넣을 쌍따옴표 문자열 — 안쪽 따옴표·역슬래시를 이스케이프한다."""
    return '"' + (value or "").replace("\\", "\\\\").replace('"', '\\"') + '"'


def _yaml_list(values: list[str]) -> str:
    if not values:
        return "[]"
    return "[" + ", ".join(_yaml_string(value) for value in values) + "]"


def to_markdown(job, segments: list[dict] | None = None) -> str:
    """Obsidian이 읽는 Markdown(AC-1). 제목·날짜·화자·세그먼트가 모두 들어간다.

    Notion의 "Markdown 가져오기"도 같은 파일을 읽는다 — 형식을 하나로 유지한다.
    """
    rows = _segments(job) if segments is None else segments
    labels = dict(getattr(job, "speaker_labels", {}) or {})
    title = title_of(job)
    duration = clock(getattr(job, "duration_seconds", 0.0) or 0.0)
    language = str(getattr(job, "language", "") or "").strip() or "unknown"
    names = _speaker_names(job, rows)

    lines = [
        "---",
        f"title: {_yaml_string(title)}",
        f"date: {_date_of(job)}",
        f"source: {_yaml_string(str(getattr(job, 'filename', '') or job.id))}",
        f"job: {job.id}",
        f"language: {language}",
        f"duration: {duration}",
        f"speakers: {_yaml_list(names)}",
        "tags: [transcript]",
        "---",
        "",
        f"# {title}",
        "",
        f"- 날짜: {_stamp_of(job)}",
        f"- 파일: {str(getattr(job, 'filename', '') or job.id)}",
        f"- 길이: {duration}",
        f"- 언어: {language}",
    ]
    if names:
        lines.append(f"- 화자: {', '.join(names)}")
    lines += ["", "## 전사", ""]
    for segment in rows:
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        speaker = segment.get("speaker")
        who = f"**{labels.get(speaker, speaker)}**: " if speaker else ""
        lines.append(f"- `[{clock(segment.get('start', 0.0))}]` {who}{text}")
    if not rows:
        lines.append("_전사문이 비어 있습니다._")
    return "\n".join(lines) + "\n"


def _rich_text(text: str) -> list[dict]:
    return [{"type": "text", "text": {"content": text[:2000]}}]


def to_notion_blocks(job, segments: list[dict] | None = None) -> dict:
    """Notion 블록 JSON — API 없이도 가져올 수 있는 형태로 남긴다.

    제목은 ``heading_1``, 머리 정보는 ``bulleted_list_item``, 세그먼트는
    ``paragraph``로 만든다(Notion 가져오기가 그대로 받는 세 가지 블록).
    """
    rows = _segments(job) if segments is None else segments
    labels = dict(getattr(job, "speaker_labels", {}) or {})
    title = title_of(job)
    blocks: list[dict] = [
        {"object": "block", "type": "heading_1", "heading_1": {"rich_text": _rich_text(title)}}
    ]
    meta = [
        f"날짜: {_stamp_of(job)}",
        f"파일: {str(getattr(job, 'filename', '') or job.id)}",
        f"길이: {clock(getattr(job, 'duration_seconds', 0.0) or 0.0)}",
    ]
    names = _speaker_names(job, rows)
    if names:
        meta.append(f"화자: {', '.join(names)}")
    for line in meta:
        blocks.append(
            {
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": _rich_text(line)},
            }
        )
    for segment in rows:
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        speaker = segment.get("speaker")
        who = f"{labels.get(speaker, speaker)}: " if speaker else ""
        body = f"[{clock(segment.get('start', 0.0))}] {who}{text}"
        blocks.append(
            {"object": "block", "type": "paragraph", "paragraph": {"rich_text": _rich_text(body)}}
        )
    return {
        "object": "page",
        "properties": {"title": {"title": _rich_text(title)}},
        "children": blocks,
    }


def render(fmt: str, job, segments: list[dict] | None = None) -> str:
    """``md`` 또는 ``notion``(JSON 문자열)."""
    fmt = (fmt or "md").lower()
    if fmt in {"md", "markdown"}:
        return to_markdown(job, segments)
    if fmt in {"notion", "json"}:
        return json.dumps(to_notion_blocks(job, segments), ensure_ascii=False, indent=2) + "\n"
    raise NoteError(f"모르는 노트 형식입니다: {fmt!r} (md·notion)")


# --- 폴더 저장(AC-1·AC-2) ---------------------------------------------------
def export_dir(settings) -> Path:
    raw = getattr(settings, "note_export_dir", "") or ""
    folder = Path(raw).expanduser() if raw else Path(settings.data_dir) / "notes"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def export_to_folder(settings, job, segments: list[dict] | None = None) -> list[dict]:
    """폴더에 Markdown과 Notion JSON을 쓴다. **같은 이름을 덮어쓴다**(AC-2).

    돌려주는 것은 쓴 파일 목록이다 — 두 번째 내보내기에서도 길이가 같아야 한다.
    """
    folder = export_dir(settings)
    marks = {
        "md": note_filename(job),
        "notion": Path(note_filename(job)).with_suffix(".notion.json").name,
    }
    written: list[dict] = []
    for fmt, name in marks.items():
        target = folder / name
        _atomic_write(target, render(fmt, job, segments))
        written.append(
            {
                "format": fmt,
                "path": str(target),
                "bytes": target.stat().st_size,
            }
        )
    return written


# --- 연동 기록·웹훅(AC-4) ----------------------------------------------------
def _log_path(settings) -> Path:
    return Path(settings.data_dir) / "integrations.json"


def _load_log(settings) -> dict:
    path = _log_path(settings)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_log(settings, data: dict) -> None:
    path = _log_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _key(job_id: str, kind: str) -> str:
    return f"{job_id}:{kind}"


def delivery_state(settings, job_id: str, kind: str) -> dict:
    """대상별 마지막 전달 상태 — 없으면 ``{"attempts": 0, "ok": False}``."""
    entry = _load_log(settings).get(_key(job_id, kind)) or {}
    return {"attempts": 0, "ok": False, **entry, "kind": kind, "job_id": job_id}


def deliveries(settings, job_id: str) -> list[dict]:
    return [delivery_state(settings, job_id, kind) for kind in INTEGRATION_KINDS]


def _record(settings, job_id: str, kind: str, *, ok: bool, error: str = "", detail: dict | None = None) -> dict:
    data = _load_log(settings)
    key = _key(job_id, kind)
    before = data.get(key) or {}
    entry = {
        "ok": ok,
        "attempts": int(before.get("attempts", 0)) + 1,
        "last_attempt_at": time.time(),
        "error": "" if ok else error[:500],
        "failures": int(before.get("failures", 0)) + (0 if ok else 1),
    }
    if ok:
        entry["delivered_at"] = entry["last_attempt_at"]
    if detail:
        entry["detail"] = detail
    data[key] = entry
    _save_log(settings, data)
    return {"attempts": entry["attempts"], "ok": ok, **entry, "kind": kind, "job_id": job_id}


def check_webhook_url(url: str) -> str:
    """웹훅 주소 검사. ``http(s)://``만 받고, 자격 증명이 붙은 주소는 거절한다."""
    value = (url or "").strip()
    if not value:
        raise DeliveryError("웹훅 주소가 비어 있습니다(VT_WEBHOOK_URL)")
    if not re.match(r"^https?://", value, re.IGNORECASE):
        raise DeliveryError("웹훅 주소는 http:// 또는 https://로 시작해야 합니다")
    if "@" in value.split("://", 1)[1].split("/", 1)[0]:
        raise DeliveryError("주소에 자격 증명(user:pass@)을 넣을 수 없습니다")
    return value


def post_webhook(url: str, payload: str, *, timeout: float = 5.0) -> int:
    """Markdown 본문을 POST 한다. 2xx가 아니면 ``DeliveryError``(사유 포함)."""
    data = payload.encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "text/markdown; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 사용자가 지정한 주소
            status = int(response.status)
    except urllib.error.HTTPError as exc:
        raise DeliveryError(f"대상이 {exc.code}로 거절했습니다") from exc
    except urllib.error.URLError as exc:
        raise DeliveryError(f"대상에 연결하지 못했습니다: {exc.reason}") from exc
    except OSError as exc:  # 타임아웃·DNS 실패
        raise DeliveryError(f"대상에 연결하지 못했습니다: {exc}") from exc
    if not 200 <= status < 300:
        raise DeliveryError(f"대상이 {status}로 응답했습니다")
    return status


def deliver(settings, job, kind: str, segments: list[dict] | None = None) -> dict:
    """연동 하나를 실행하고 결과(성공·실패 사유)를 기록한다(AC-4).

    실패해도 예외를 올리지 않고 기록을 돌려준다 — 화면이 사유와 재시도 버튼을 보여 준다.
    """
    kind = (kind or "").lower()
    if kind == "folder":
        try:
            written = export_to_folder(settings, job, segments)
        except (OSError, NoteError) as exc:
            return _record(settings, job.id, kind, ok=False, error=f"폴더에 쓰지 못했습니다: {exc}")
        return _record(
            settings,
            job.id,
            kind,
            ok=True,
            detail={"files": [item["path"] for item in written]},
        )
    if kind != "webhook":
        raise DeliveryError(f"모르는 연동입니다: {kind!r} (folder·webhook)")
    url = check_webhook_url(getattr(settings, "webhook_url", "") or "")
    body = to_markdown(job, segments)
    try:
        status = post_webhook(url, body, timeout=float(getattr(settings, "webhook_timeout", 5.0)))
    except DeliveryError as exc:
        return _record(settings, job.id, kind, ok=False, error=str(exc))
    return _record(settings, job.id, kind, ok=True, detail={"status": status, "url": url})


@dataclass
class Attempt:
    """재시도 결과 묶음 — 화면에 그대로 보여 준다."""

    job_id: str
    kind: str
    ok: bool
    state: dict

    def as_dict(self) -> dict:
        return {"job_id": self.job_id, "kind": self.kind, "ok": self.ok, **self.state}
