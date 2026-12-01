"""uvicorn 진입점: ``uvicorn voicetotext.main:app`` 또는 ``python -m voicetotext``.

``python -m voicetotext``는 ``VT_TLS_CERT``·``VT_TLS_KEY``가 있으면 HTTPS로,
``VT_HOST``·``VT_PORT``로 주소를 바꿔 뜬다(Issue #35). 인증서 경로가 틀리면
traceback 대신 한 줄 오류를 남기고 멈춘다(AC-3).
"""

from __future__ import annotations

import sys

from .api import app, create_app

__all__ = ["app", "create_app"]


def serve(settings) -> None:  # pragma: no cover - 실제 기동은 테스트에서 대치
    """설정대로 uvicorn을 띄운다. ssl 옵션은 tls.ssl_options가 만든다."""
    import uvicorn

    from .tls import ssl_options

    uvicorn.run(
        "voicetotext.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        **ssl_options(settings),
    )


if __name__ == "__main__":  # pragma: no cover
    from .config import Settings
    from .tls import TLSConfigError, ssl_options

    settings = Settings()
    try:
        ssl_options(settings)  # 기동 전에 인증서를 확인한다(AC-3)
    except TLSConfigError as exc:
        print(f"voicetotext: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    serve(settings)
