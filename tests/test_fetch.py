"""외부 GET(Issue #43·#44) — 실패는 조용히, 로그에는 주소를 남기지 않는다."""

from __future__ import annotations

import logging

from voicetotext import fetch


def test_failure_returns_none_and_logs_no_url(caplog):
    """실패 로그에 주소·검색어가 남으면 무엇을 물었는지가 쌓인다(#43 AC-5)."""
    with caplog.at_level(logging.INFO, logger="voicetotext.websearch"):
        assert fetch.get_json("http://127.0.0.1:1/secret?q=회의내용", {}, 1.0) is None
    assert caplog.records, "실패는 로그에 남아야 한다"
    text = " ".join(record.getMessage() for record in caplog.records)
    assert "secret" not in text
    assert "회의내용" not in text
    assert "127.0.0.1" not in text


def test_text_is_decoded_even_when_bytes_are_broken(monkeypatch):
    monkeypatch.setattr(fetch, "get_bytes", lambda *a, **k: b"\xff\xfe\x00a")
    got = fetch.get_text("http://example.invalid/")
    assert isinstance(got, str)


def test_non_json_returns_none(monkeypatch):
    monkeypatch.setattr(fetch, "get_text", lambda *a, **k: "<html>blocked</html>")
    assert fetch.get_json("http://example.invalid/", {}, 1.0) is None


def test_json_array_is_not_used_as_object(monkeypatch):
    """부르는 쪽이 ``.get``을 쓰므로 배열·숫자는 버린다."""
    monkeypatch.setattr(fetch, "get_text", lambda *a, **k: "[1, 2, 3]")
    assert fetch.get_json("http://example.invalid/", {}, 1.0) is None
