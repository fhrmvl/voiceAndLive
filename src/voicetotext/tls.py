"""로컬 HTTPS 기동(Issue #35).

브라우저는 마이크(``getUserMedia``)를 **보안 출처**에서만 연다. ``localhost``는
예외라 HTTP로도 되지만, 같은 Wi-Fi의 다른 기기(폰)는 ``https://<IP>:<포트>``로
접속해야 한다. 인증서 파일 경로를 ``VT_TLS_CERT``·``VT_TLS_KEY``로 주면 앱이
HTTPS로 뜨고, 주지 않으면 지금처럼 HTTP로 뜬다(AC-2).

경로가 틀리거나 인증서·키가 짝이 아니면 기동 시 :class:`TLSConfigError`로
멈춘다 — traceback만 남기고 뜨는 것보다 낫다(AC-3).
"""

from __future__ import annotations

import ssl
from pathlib import Path


class TLSConfigError(RuntimeError):
    """인증서 설정이 잘못됐다 — 기동을 멈추고 분명한 오류를 남긴다."""


def ssl_options(settings) -> dict[str, str]:
    """uvicorn에 넘길 ssl 인자. 인증서 설정이 없으면 빈 dict(HTTP).

    두 변수를 **모두** 줘야 한다 — 하나만 주면 짝이 맞지 않으므로 멈춘다.
    """
    cert = (getattr(settings, "tls_cert", "") or "").strip()
    key = (getattr(settings, "tls_key", "") or "").strip()
    if not cert and not key:
        return {}
    if not cert or not key:
        missing = "VT_TLS_CERT" if not cert else "VT_TLS_KEY"
        raise TLSConfigError(
            f"{missing}가 없습니다 — HTTPS로 뜨려면 VT_TLS_CERT와 VT_TLS_KEY를 모두 주세요"
            " (HTTP로 뜨려면 두 변수를 모두 비우세요)."
        )
    for name, raw in (("VT_TLS_CERT", cert), ("VT_TLS_KEY", key)):
        path = Path(raw).expanduser()
        if not path.is_file():
            raise TLSConfigError(
                f"{name} 파일을 찾을 수 없습니다: {path}"
                " (인증서·키 경로를 확인하거나, HTTP로 뜨려면 두 변수를 모두 비우세요)."
            )
    # 실제로 읽히는지·짝이 맞는지 여기서 확인한다 — 첫 요청에서 실패하면
    # 원인을 찾기 어렵다.
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=str(Path(cert).expanduser()), keyfile=str(Path(key).expanduser()))
    except ssl.SSLError as exc:
        raise TLSConfigError(
            f"인증서·키를 읽을 수 없습니다: {exc}"
            " (자체 서명 인증서라면 인증서와 키가 같은 쌍인지 확인하세요)."
        ) from exc
    except OSError as exc:
        raise TLSConfigError(f"인증서·키 파일을 열 수 없습니다: {exc}") from exc
    return {"ssl_certfile": str(Path(cert).expanduser()), "ssl_keyfile": str(Path(key).expanduser())}
