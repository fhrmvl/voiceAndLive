"""uvicorn 진입점: ``uvicorn voicetotext.main:app`` 또는 ``python -m voicetotext``."""

from __future__ import annotations

from .api import app, create_app

__all__ = ["app", "create_app"]

if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run("voicetotext.main:app", host="127.0.0.1", port=8000, reload=False)
