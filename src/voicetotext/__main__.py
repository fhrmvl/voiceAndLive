"""``python -m voicetotext`` — 설정대로 서버를 띄운다(Issue #35)."""

import sys

from .config import Settings
from .main import app, create_app, serve
from .tls import TLSConfigError, ssl_options

__all__ = ["app", "create_app"]


def _run() -> None:
    settings = Settings()
    try:
        ssl_options(settings)  # 기동 전에 인증서를 확인한다(AC-3)
    except TLSConfigError as exc:
        print(f"voicetotext: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    serve(settings)


if __name__ == "__main__":
    _run()
