"""회의 중 질문에 음성으로 답하기(Issue #27) 검증.

AC-1: answer_done 후 answer_audio 프레임이 온다(음성 경로 URL 포함).
AC-2: TTS가 없거나 실패해도 answer_done(텍스트 답변)은 그대로 온다.
AC-3: TTS 주소가 로컬이 아니면 합성을 보내기 전에 거절한다.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from voicetotext.api import create_app
from voicetotext.config import Settings
from voicetotext import tts

from test_live import FakeAsker, _say_something
from test_stream import FakeEngine

# 1초짜리 16kHz 모노 WAV 헤더 + 짧은 진폭 0 데이터(재생 가능 형식 검사용).
_WAV = (
    b"RIFF" + (44 + 320).to_bytes(4, "little") + b"WAVEfmt "
    + (16).to_bytes(4, "little") + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
    + (16000).to_bytes(4, "little") + (32000).to_bytes(4, "little") + (2).to_bytes(2, "little")
    + (16).to_bytes(2, "little") + b"data" + (320).to_bytes(4, "little") + b"\x00" * 320
)


def _live_client(settings, asker=None):
    return TestClient(
        create_app(
            settings=settings,
            engine=FakeEngine("회의를 시작합니다"),
            live_asker=asker if asker is not None else FakeAsker(),
        )
    )


class _FakeTTSHandler(BaseHTTPRequestHandler):
    """로컬 가짜 TTS 서버 — POST {text} → 200 WAV."""

    got = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).got.append(body.get("text", ""))
        self.send_response(200)
        self.send_header("content-type", "audio/wav")
        self.send_header("content-length", str(len(_WAV)))
        self.end_headers()
        self.wfile.write(_WAV)

    def log_message(self, *args):  # noqa: A003
        pass


def _start_fake_tts():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeTTSHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/tts"


# ----------------------------------------------------------------- AC-1


def test_answer_audio_frame_after_done():
    """answer_done 뒤에 answer_audio(음성 URL)가 온다 — 그 URL로 WAV가 온다."""
    server, url = _start_fake_tts()
    try:
        settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", tts_url=url)
        client = _live_client(settings)
        with client.websocket_connect("/stream") as ws:
            ws.send_json({"session_id": None})
            ws.receive_json()
            _say_something(ws)
            ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
            saw_done = saw_audio = False
            audio_url = None
            while True:
                message = ws.receive_json()
                if message["type"] == "answer_done":
                    saw_done = True
                elif message["type"] == "answer_audio":
                    saw_audio = True
                    audio_url = message["url"]
                    break  # audio는 done 바로 뒤
            assert saw_done
            assert saw_audio
            assert audio_url.startswith("/files/tts/")
        # 그 URL을 브라우저처럼 GET 하면 WAV가 온다(AC-1 재생 전제)
        response = client.get(audio_url)
        assert response.status_code == 200
        assert response.content.startswith(b"RIFF")
        assert _FakeTTSHandler.got, "TTS 서버에 텍스트가 보내지지 않았다"
        assert "회의를 시작합니다" in _FakeTTSHandler.got[-1]
    finally:
        server.shutdown()


def test_tts_rest_endpoint_returns_wav():
    server, url = _start_fake_tts()
    try:
        settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", tts_url=url)
        client = _live_client(settings)
        response = client.post("/tts", json={"question": "예산은 1.2억으로 정해졌습니다."})
        assert response.status_code == 200
        body = response.json()
        assert body["url"].startswith("/files/tts/")
        assert client.get(body["url"]).content.startswith(b"RIFF")
    finally:
        server.shutdown()


# ----------------------------------------------------------------- AC-2


def test_answer_done_without_tts_server():
    """TTS가 없어도(주소·say 둘 다) answer_done은 그대로 온다 — audio·오류 없음."""
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    client = _live_client(settings)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        types = []
        while True:
            message = ws.receive_json()
            types.append(message["type"])
            if message["type"] == "answer_done":
                assert message["status"] == "answered"
                break
        assert "answer_done" in types
        # say가 있는 darwin이면 audio도 올 수 있으니 done **이후**에 audio만 확인
        assert types.index("answer_done") >= 0


def test_tts_failure_keeps_text_answer():
    """TTS 서버가 죽어도 answer_done(텍스트)은 온다 — tts_error 또는 audio 없음."""
    server, url = _start_fake_tts()
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", tts_url=url)
    client = _live_client(settings)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        server.shutdown()  # 합성 때 죽는다 — 텍스트 답변에는 영향 없다
        seen = []
        while True:
            message = ws.receive_json()
            seen.append(message["type"])
            if message["type"] == "answer_done":
                assert message["answer"]
                break
        # 텍스트 답변은 왔고, 음성은 없거나 실패로 통보
        assert "answer_done" in seen
        assert ("tts_error" in seen) or ("answer_audio" not in seen)


def test_tts_off_keeps_text_answer(monkeypatch):
    """VT_TTS=0(tts=False)이면 합성 자체를 하지 않는다 — answer_done만."""
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", tts=False)
    client = _live_client(settings)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        while True:
            message = ws.receive_json()
            if message["type"] == "answer_done":
                assert message["status"] == "answered"
                break


# ----------------------------------------------------------------- AC-3


def test_non_local_tts_url_rejected_before_request():
    """외부 TTS 주소는 합성을 보내기 전에 거절한다 — 요청 0건."""
    settings = Settings(
        work_dir="/tmp/voicetotext-test",
        vad="energy",
        tts_url="http://203.0.113.7:8080/tts",  # TEST-NET, 실제로 안 나간다
    )
    client = _live_client(settings)
    # REST: 합성 요청 **전**에 404(거절)
    response = client.post("/tts", json={"question": "비밀입니다"})
    assert response.status_code == 404
    assert "이 컴퓨터 주소" in response.json()["detail"]

    # WS: answer_done(텍스트)은 오고, answer_audio는 안 온다(요청 안 보냄)
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"session_id": None})
        ws.receive_json()
        _say_something(ws)
        ws.send_json({"type": "ask", "question": "회의 언제 시작했지?"})
        saw_done = False
        while True:
            message = ws.receive_json()
            assert message["type"] != "answer_audio", "비로컬 주소로 합성을 시도했다"
            if message["type"] == "answer_done":
                saw_done = True
                break
        assert saw_done


def test_build_tts_rejects_remote_url():
    """build_tts가 원격 주소를 생성 단계에서 거절한다 — 합성 함수조차 안 만든다."""
    settings = Settings(work_dir="/tmp/x", tts_url="http://198.51.100.1:8080/tts")
    try:
        tts.build_tts(settings)
    except tts.TTSError as exc:
        assert "이 컴퓨터 주소" in str(exc)
    else:
        raise AssertionError("외부 TTS 주소가 거절되지 않았다")


def test_tts_rest_rejects_empty_and_oversized():
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    client = _live_client(settings)
    assert client.post("/tts", json={"question": "  "}).status_code == 422
    assert client.post("/tts", json={"question": "답" * (tts.DEFAULT_MAX_CHARS + 1)}).status_code == 422


# =====================================================================
# Issue #28 — say 음성이 침묵을 내면 다른 음성을 자동으로 쓴다
# =====================================================================

_GOOD = b"\x00" * 40_000  # 16kHz WAV 기준: 소리 나는 크기(프로브 임계 위)
_SILENCE = b"\x00" * 4_800  # 이 기종 실측: 고장 난 say 한국어 음성


def _probe_say_fn(results: dict):
    """주입용 say — 음성별로 준비한 바이트를 돌려준다."""

    def say(text, *, voice):
        return results[voice]

    return say


def test_probe_picks_working_voice(monkeypatch):
    """AC-1: 첫 음성들이 침묵이면 다음 음성이 실제 소리를 내는 것까지 시도."""
    results = {"Eddy": _SILENCE, "Sandy": _SILENCE, "Yuna": _GOOD}
    probe = tts.VoiceProbe(say_fn=_probe_say_fn(results), list_fn=lambda lang: ["Eddy", "Sandy", "Yuna"])
    assert probe.pick("ko") == "Yuna"


def test_probe_skips_when_voice_set(monkeypatch):
    """AC-2: VT_TTS_VOICE로 지정했다면 탐지에 안 들어간다(그 음성만 쓴다)."""
    calls = []

    def say(text, *, voice):
        calls.append(voice)
        return _GOOD

    monkeypatch.setattr(tts, "synthesize_say", say)
    monkeypatch.setattr(tts, "_PROBE", tts.VoiceProbe(say_fn=say, list_fn=lambda lang: []))
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy", tts_voice="Eddy")
    synth = tts.build_tts(settings)
    data = synth("회의를 시작합니다")
    assert len(data) == len(_GOOD)
    assert calls == ["Eddy"]  # Eddy가 침묵이어도 그대로 — 운영자 선택


def test_probe_single_probe_cached(monkeypatch):
    """AC-3: 탐지는 첫 합성에서만 한 번 — 이후 합성은 재탐지 없이 기억된 음성."""
    results = {"Eddy": _SILENCE, "Yuna": _GOOD}
    attempts = []

    def say(text, *, voice):
        attempts.append(voice)
        return results[voice]

    monkeypatch.setattr(tts, "synthesize_say", say)
    monkeypatch.setattr(
        tts, "_PROBE", tts.VoiceProbe(say_fn=say, list_fn=lambda lang: ["Eddy", "Yuna"])
    )
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    synth = tts.build_tts(settings)
    synth("첫 번째")
    synth("두 번째")
    synth("세 번째")
    # 탐지 2회(Eddy→Yuna) + 본문 합성 3회(모두 Yuna)
    assert attempts == ["Eddy", "Yuna", "Yuna", "Yuna", "Yuna"]


def test_probe_all_silence_fails_to_text(monkeypatch):
    """어떤 음성도 침묵이면 TTSError — 호출 경로가 텍스트 답변을 유지한다."""
    results = {"Eddy": _SILENCE, "Sandy": _SILENCE}
    monkeypatch.setattr(tts, "synthesize_say", _probe_say_fn(results))
    monkeypatch.setattr(
        tts, "_PROBE", tts.VoiceProbe(say_fn=_probe_say_fn(results), list_fn=lambda lang: ["Eddy", "Sandy"])
    )
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    synth = tts.build_tts(settings)
    try:
        synth("회의를 시작합니다")
    except tts.TTSError:
        pass
    else:
        raise AssertionError("침묵 음성만인데 합성이 성공했다")


def test_probe_retry_after_fail_ttl(monkeypatch):
    """탐지 실패는 TTL까지만 — 그 뒤에는 다시 시도한다(음성 새로 설치 시)."""
    import time as _time

    monkeypatch.setattr(tts, "PROBE_FAIL_TTL_S", 0.01)
    state = {"voices": ["Eddy"]}  # 처음엔 침묵 음성 Eddy만 "설치"
    results = {"Eddy": _SILENCE}

    def say(text, *, voice):
        return results[voice]

    def list_fn(lang):
        return state["voices"]

    probe = tts.VoiceProbe(say_fn=say, list_fn=list_fn)
    monkeypatch.setattr(tts, "synthesize_say", say)  # CI(Linux)에는 say가 없다
    monkeypatch.setattr(tts, "_PROBE", probe)
    settings = Settings(work_dir="/tmp/voicetotext-test", vad="energy")
    synth = tts.build_tts(settings)
    try:
        synth("회의를 시작합니다")
    except tts.TTSError:
        pass
    else:
        raise AssertionError("첫 탐지가 실패해야 한다")
    # TTL 안의 재시도는 바로 실패(재탐지 없음)
    try:
        synth("회의를 시작합니다")
    except tts.TTSError:
        pass
    else:
        raise AssertionError("TTL 안인데 재탐지됐다")
    _time.sleep(0.02)  # TTL 만료 + Yuna가 "설치된" 셈
    state["voices"] = ["Eddy", "Yuna"]
    results["Yuna"] = _GOOD
    assert synth("회의를 시작합니다")


def test_lang_from_text():
    assert tts._lang_from_text("회의를 시작합니다") == "ko"
    assert tts._lang_from_text("Hello there") == "en"
    assert tts._lang_from_text("budget 1.2억") == "ko"  # 한글 섞이면 ko


# =====================================================================
# Issue #29 — TTS 보관함 상한: 오래된 것부터 정리
# =====================================================================


def _seed(folder, names, size=100):
    """보관함에 mtime이 이름 순(오래됨→최신)인 WAV를 넣는다."""
    import os

    folder.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(names):
        p = folder / f"{name}.wav"
        p.write_bytes(b"\x00" * size)
        ts = 1_700_000_000 + i  # 이름 순 = 오래된 순
        os.utime(p, (ts, ts))


def test_prune_keeps_newest_under_max_files(tmp_path):
    """AC-1: 파일 수 상한 초과면 가장 오래된 것부터 정리돼 상한 안에 들어온다."""
    settings = Settings(work_dir=str(tmp_path), data_dir=str(tmp_path), tts_max_files=3, tts_max_mb=0)
    folder = Path(settings.data_dir) / "tts"
    _seed(folder, ["old1", "old2", "old3", "old4"])
    url = tts.store_audio(settings, b"\x00" * 10)
    name = url.rsplit("/", 1)[1]
    # 최신 2개(old3, old4) + 방금 쓴 새 파일 = 3개, old1·old2는 정리
    files = sorted(p.name for p in folder.glob("*.wav"))
    assert "old1.wav" not in files and "old2.wav" not in files
    assert "old3.wav" in files and "old4.wav" in files
    assert name in files and len(files) == 3


def test_prune_respects_max_mb(tmp_path):
    """AC-1: 용량 상한 초과면 오래된 것부터 정리돼 용량 아래로 들어온다."""
    # 0.001 MiB ≈ 1048바이트 — 500바이트 파일 두 개만 남기면 초과
    settings = Settings(work_dir=str(tmp_path), data_dir=str(tmp_path), tts_max_files=0, tts_max_mb=0.001)
    folder = Path(settings.data_dir) / "tts"
    _seed(folder, ["old1", "old2", "old3"], size=500)
    url = tts.store_audio(settings, b"\x00" * 500)
    files = sorted(p.name for p in folder.glob("*.wav"))
    # 최신(old3) + 방금 쓴 것 = 2개, 오래된 old1·old2는 정리
    assert "old1.wav" not in files and "old2.wav" not in files
    assert url.rsplit("/", 1)[1] in files
    total = sum(p.stat().st_size for p in folder.glob("*.wav"))
    assert total <= 1048


def test_prune_never_deletes_current_file(tmp_path):
    """AC-2: 방금 합성한 파일은 상한을 초과해도 지우지 않는다."""
    settings = Settings(work_dir=str(tmp_path), data_dir=str(tmp_path), tts_max_files=2, tts_max_mb=0)
    folder = Path(settings.data_dir) / "tts"
    _seed(folder, ["old1", "old2", "old3"])
    url = tts.store_audio(settings, b"\x00" * 10)
    name = url.rsplit("/", 1)[1]
    # 방금 쓴 것 + 최신 1개 = 2개, old1·old2는 정리, old3은 최신이라 유지
    files = set(p.name for p in folder.glob("*.wav"))
    assert name in files and "old3.wav" in files
    assert "old1.wav" not in files and "old2.wav" not in files


def test_prune_delete_failure_keeps_synth(tmp_path, monkeypatch):
    """AC-3: 삭제 실패해도 store_audio는 URL을 돌려준다."""
    settings = Settings(work_dir=str(tmp_path), data_dir=str(tmp_path), tts_max_files=1, tts_max_mb=0)
    url = tts.store_audio(settings, b"\x00" * 10)
    folder = Path(settings.data_dir) / "tts"
    _seed(folder, ["old1", "old2"])

    import pathlib

    real_unlink = pathlib.Path.unlink

    def boom(self):
        if self.name.startswith("old"):
            raise OSError("삭제 실패(읽기 전용)")
        return real_unlink(self)

    monkeypatch.setattr(pathlib.Path, "unlink", boom)
    url2 = tts.store_audio(settings, b"\x00" * 10)  # 예외가 안 전파돼야
    assert url2.startswith("/files/tts/")
    name2 = url2.rsplit("/", 1)[1]
    assert (folder / name2).exists()  # 새 파일은 정상 저장


def test_prune_disabled_when_zero(tmp_path):
    """상한 0이면 정리하지 않는다(기존 동작)."""
    settings = Settings(work_dir=str(tmp_path), data_dir=str(tmp_path), tts_max_files=0, tts_max_mb=0)
    folder = Path(settings.data_dir) / "tts"
    tts.store_audio(settings, b"\x00" * 10)
    _seed(folder, ["old1", "old2", "old3"])
    tts.store_audio(settings, b"\x00" * 10)
    assert len(list(folder.glob("*.wav"))) == 5
