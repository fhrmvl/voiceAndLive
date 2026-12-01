"""로컬 HTTPS 기동(Issue #35) 검증.

AC-2: VT_TLS_CERT·VT_TLS_KEY를 주면 HTTPS로 뜨고(uvicorn ssl 옵션), 없으면 HTTP.
AC-3: 인증서 경로가 잘못되면 기동 시 분명한 오류로 멈춘다.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from voicetotext.config import Settings
from voicetotext.tls import TLSConfigError, ssl_options

REPO = Path(__file__).parent.parent


def _settings(**kw):
    base = {"work_dir": "/tmp/voicetotext-test", "vad": "energy"}
    base.update(kw)
    return Settings(**base)


def test_no_tls_means_http():
    """인증서를 주지 않으면 ssl 인자가 없다 — 지금처럼 HTTP(AC-2)."""
    assert ssl_options(_settings()) == {}


def test_tls_pair_gives_ssl_options(tmp_path):
    """인증서·키를 주면 uvicorn ssl 인자로 넘어간다(AC-2)."""
    cert, key = _make_self_signed(tmp_path)
    opts = ssl_options(_settings(tls_cert=str(cert), tls_key=str(key)))
    assert opts["ssl_certfile"] == str(cert)
    assert opts["ssl_keyfile"] == str(key)


def test_only_one_of_pair_is_an_error(tmp_path):
    """하나만 주면 짝이 안 맞는다 — 조용히 HTTP로 뜨지 않고 멈춘다."""
    cert, _key = _make_self_signed(tmp_path)
    with pytest.raises(TLSConfigError) as exc:
        ssl_options(_settings(tls_cert=str(cert)))
    assert "VT_TLS_KEY" in str(exc.value)
    with pytest.raises(TLSConfigError) as exc:
        ssl_options(_settings(tls_key=str(cert)))
    assert "VT_TLS_CERT" in str(exc.value)


def test_missing_cert_file_is_clear_error(tmp_path):
    """경로가 틀리면 어느 변수가 문제인지 말한다(AC-3)."""
    cert, key = _make_self_signed(tmp_path)
    with pytest.raises(TLSConfigError) as exc:
        ssl_options(_settings(tls_cert=str(tmp_path / "nope.pem"), tls_key=str(key)))
    msg = str(exc.value)
    assert "VT_TLS_CERT" in msg and "찾을 수 없습니다" in msg


def test_mismatched_cert_and_key_stops(tmp_path):
    """인증서와 키가 다른 쌍이면 읽을 수 없다 — 분명한 오류로 멈춘다."""
    cert1, _k1 = _make_self_signed(tmp_path / "a")
    _c2, key2 = _make_self_signed(tmp_path / "b")
    with pytest.raises(TLSConfigError) as exc:
        ssl_options(_settings(tls_cert=str(cert1), tls_key=str(key2)))
    assert "읽을 수 없습니다" in str(exc.value)


def test_main_exits_with_clear_message_on_bad_cert(tmp_path):
    """``python -m voicetotext``가 traceback 대신 한 줄 오류로 멈춘다(AC-3)."""
    env = {
        "PATH": "/usr/bin:/bin",
        "VT_TLS_CERT": str(tmp_path / "missing.pem"),
        "VT_TLS_KEY": str(tmp_path / "missing.key"),
    }
    proc = subprocess.run(
        [sys.executable, "-m", "voicetotext"], cwd=str(REPO), env=env,
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 2, proc.stderr
    assert "VT_TLS_CERT 파일을 찾을 수 없습니다" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_host_and_port_are_configurable():
    """다른 기기에서 접속하려면 주소를 넓힐 수 있어야 한다."""
    s = _settings(host="0.0.0.0", port=8443)
    assert s.host == "0.0.0.0" and s.port == 8443
    assert _settings().host == "127.0.0.1" and _settings().port == 8000


def _make_self_signed(dirpath: Path):
    """openssl로 자체 서명 인증서·키를 만든다(외부 서비스 불필요)."""
    dirpath = Path(dirpath)
    dirpath.mkdir(parents=True, exist_ok=True)
    cert, key = dirpath / "cert.pem", dirpath / "key.pem"
    if cert.exists() and key.exists():
        return cert, key
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
         "-keyout", str(key), "-out", str(cert), "-days", "1",
         "-subj", "/CN=localhost"],
        check=True, capture_output=True, timeout=120,
    )
    return cert, key
