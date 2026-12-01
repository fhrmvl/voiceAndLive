"""정적 화면 제공 — 패키지에 들어 있는 HTML을 그대로 돌려준다(Issue #10).

화면은 빌드 도구 없이 도는 단일 HTML이다(무료·오프라인 제약). 외부 CDN을 쓰지
않으므로 인터넷이 없어도 열린다. 파일 이름은 미리 정한 목록에 있는 것만 허용해
경로 탈출을 막는다.
"""

from __future__ import annotations

from pathlib import Path

PAGES = {"index.html", "editor.html", "library.html", "shared.html", "live.html"}


class PageError(LookupError):
    """없는 화면을 요청했다."""


def pages_dir() -> Path:
    return Path(__file__).parent / "web"


def page(name: str) -> str:
    """화면 HTML을 읽는다. 목록에 없는 이름이면 PageError."""
    if name not in PAGES:
        raise PageError(f"없는 화면입니다: {name}")
    path = pages_dir() / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PageError(f"화면을 읽을 수 없습니다: {exc}") from exc
