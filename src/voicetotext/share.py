"""읽기 전용 공유 링크 (Issue #14 AC-3).

토큰은 기록 id와 **무관하게** 무작위로 만들고 해시만 저장한다. 링크를 아는 사람은
읽을 수 있지만, 쓰기·수정·삭제는 어떤 경로로도 되지 않는다(GET 200, PUT/DELETE 403).

공유 범위(``scope``)는 세 가지다.

- ``transcript``: 전사문만(기본) — 요약·메타데이터를 숨긴다.
- ``full``: 전사문 + 요약 + 화자 이름.
- ``segments``: 전사문 + 세그먼트 시각(자막처럼 읽는다).

범위는 링크를 만들 때 정하고 만든 뒤에는 바꾸지 않는다(바꾸려면 새 링크).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

SCOPES = ("transcript", "segments", "full")
DEFAULT_SCOPE = "transcript"
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,120}$")


class ShareError(RuntimeError):
    """공유 링크를 만들거나 쓸 수 없을 때."""


def _shares_path(settings) -> Path:
    return Path(settings.data_dir) / "shares.json"


def _load(settings) -> dict:
    path = _shares_path(settings)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(settings, data: dict) -> None:
    path = _shares_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_token(token: str) -> str:
    return _digest(token)


def validate_scope(scope: str | None) -> str:
    value = (scope or DEFAULT_SCOPE).strip().lower()
    if value not in SCOPES:
        raise ShareError(f"모르는 공유 범위입니다: {scope!r} ({', '.join(SCOPES)})")
    return value


def create_share(settings, recording_id: str, scope: str | None = None) -> dict:
    """새 공유 링크를 만든다. 토큰 원문은 **이때 한 번만** 돌아온다.

    같은 기록·같은 범위에 이미 링크가 있으면 새 토큰을 만들지 않고 ``existing``으로
    알린다(원문은 다시 줄 수 없다 — 저장하지 않는다).
    """
    scope = validate_scope(scope)
    data = _load(settings)
    for token_hash, entry in data.items():
        if entry.get("recording_id") == recording_id and entry.get("scope") == scope:
            return {
                "recording_id": recording_id,
                "scope": scope,
                "token": None,
                "path": None,
                "existing": True,
                "created_at": entry.get("created_at"),
            }
    token = secrets.token_urlsafe(24)
    data[_digest(token)] = {
        "recording_id": recording_id,
        "scope": scope,
        "created_at": time.time(),
        # 토큰 원문은 **저장하지 않는다** — 파일이 새도 링크를 그대로 쓸 수 없어야 한다.
        # 같은 링크를 다시 보여 줘야 하면 경로만 알려 주고 새 링크를 만들게 한다.
    }
    _save(settings, data)
    return {
        "recording_id": recording_id,
        "scope": scope,
        "token": token,
        "path": f"/shared/{token}",
        "existing": False,
        "created_at": data[_digest(token)]["created_at"],
    }


def resolve(settings, token: str) -> dict | None:
    """토큰으로 공유 항목을 찾는다. 형식이 틀리면 찾지 않는다(비교 전에 거른다)."""
    if not token or not _TOKEN.match(token):
        return None
    data = _load(settings)
    entry = data.get(_digest(token))
    if entry is None:
        # 예전 형식(토큰을 그대로 키로 쓴 경우)도 상수 시간 비교로 받아 준다.
        for stored, candidate in data.items():
            if hmac.compare_digest(stored, token):
                entry = candidate
                break
    if entry is None:
        return None
    return {**entry, "token": token}

def revoke(settings, token: str) -> bool:
    data = _load(settings)
    key = _digest(token)
    if key not in data:
        return False
    del data[key]
    _save(settings, data)
    return True


def list_shares(settings, recording_id: str | None = None) -> list[dict]:
    """공유 링크 목록 — **토큰 원문은 저장하지 않으므로 싣지 않는다**.

    회수는 링크를 만들 때 받은 토큰으로만 할 수 있다.
    """
    items = []
    for entry in _load(settings).values():
        if recording_id and entry.get("recording_id") != recording_id:
            continue
        items.append(
            {
                "recording_id": entry.get("recording_id"),
                "scope": entry.get("scope"),
                "created_at": entry.get("created_at"),
            }
        )
    return sorted(items, key=lambda item: item.get("created_at") or 0, reverse=True)


def shared_view(record: dict, scope: str, *, summary: dict | None = None) -> dict:
    """공유 링크로 보여 줄 내용 — 범위 밖 정보는 **아예 빼고** 만든다.

    숨기는 대신 싣지 않는다. 응답에 키가 있으면 언젠가 새어 나간다.
    """
    scope = validate_scope(scope)
    view: dict = {"scope": scope, "id": record.get("id")}
    if scope != "full":
        # 파일 이름은 원본 파일명이라 개인 정보가 섞일 수 있다 — 범위 밖이면 뺀다.
        view["text"] = record.get("text") or ""
    else:
        view.update(
            {
                "filename": record.get("filename"),
                "created_at": record.get("created_at"),
                "duration_seconds": record.get("duration_seconds"),
                "language": record.get("language"),
                "text": record.get("text") or "",
                "summary": summary,
            }
        )
    if scope in {"segments", "full"}:
        view["segments"] = [
            {
                "start": row.get("start", 0.0),
                "end": row.get("end", 0.0),
                "speaker": row.get("speaker") or "",
                "text": row.get("text") or "",
            }
            for row in record.get("segments") or []
        ]
    return view
