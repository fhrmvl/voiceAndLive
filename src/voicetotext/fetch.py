"""외부 GET — 실패를 예외로 올리지 않는다(Issue #43·#44).

날씨·시세·환율·헤드라인이 모두 이 모듈을 지난다.

* 어떤 실패(시간 초과·DNS·HTTP 오류·깨진 JSON)도 ``None``으로 돌려준다 —
  라이브 답이 외부 요청 때문에 깨지면 안 된다. 부르는 쪽은 '정보 없이' 답한다.
* 실패는 로그에 남기되 **주소·검색어·질문은 남기지 않는다**(#43 AC-5).
  로그 파일에 무엇을 물었는지가 쌓이면 프라이버시 원칙이 깨진다.
"""

from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request

# 로그 이름은 #43부터 쓰던 것을 그대로 둔다(운영 중 로그 필터가 걸려 있다).
log = logging.getLogger("voicetotext.websearch")

USER_AGENT = "voicetotext/0.1 (local)"
MAX_BYTES = 1_000_000


def _request(url: str, params: dict | None, timeout: float):
    target = f"{url}?{urllib.parse.urlencode(params)}" if params else url
    return urllib.request.Request(target, headers={"User-Agent": USER_AGENT})


def get_bytes(
    url: str, *, params: dict | None = None, timeout: float = 3.0
) -> bytes | None:
    """GET 본문. 실패하면 ``None``."""
    try:
        with urllib.request.urlopen(  # noqa: S310 - 주소는 코드에 고정돼 있다
            _request(url, params, timeout), timeout=timeout
        ) as response:
            return response.read(MAX_BYTES)
    except Exception as exc:  # noqa: BLE001 - 외부 실패가 답을 깨면 안 된다
        # 예외 메시지에는 주소가 들어 있다("HTTP Error 404: ... /api/search?q=...")
        # — 종류 이름만 남긴다(#43 AC-5).
        log.info("외부 요청 실패(%s)", type(exc).__name__)
        return None


def get_text(
    url: str,
    *,
    params: dict | None = None,
    timeout: float = 3.0,
    encoding: str = "utf-8",
) -> str | None:
    """GET 본문을 글로. 실패하면 ``None``."""
    raw = get_bytes(url, params=params, timeout=timeout)
    return None if raw is None else raw.decode(encoding, "replace")


def get_json(url: str, params: dict, timeout: float) -> dict | None:
    """GET JSON — 어떤 실패도 예외로 올리지 않는다."""
    text = get_text(url, params=params, timeout=timeout)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError as exc:
        log.info("외부 응답이 JSON이 아니다(%s)", type(exc).__name__)
        return None
    return data if isinstance(data, dict) else None


__all__ = ["get_bytes", "get_json", "get_text", "USER_AGENT"]
