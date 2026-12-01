# 검증 기록 — Issue #33 [Bug] api: 끊긴 뒤 WS close()가 traceback을 남긴다

날짜: 2026-12-01 · 분기: `fix/GH-35-ws-close-disconnect`

## 증상

`/stream`을 클라이언트가 먼저 끊으면 서버 `finally`의 `await websocket.close()`가
`starlette.websockets.WebSocketDisconnect(code=1006)`를 던지고, `RuntimeError`만
잡고 있어 uvicorn 로그에 traceback이 남았다. 동작(세션 전사 보존)은 정상이었고
로그만 오염됐다.

발견 경로 : `#30`·`#32` 실측(실제 음성 `/stream`) 중.

## 수정

`src/voicetotext/api.py` `/stream` finally:

```python
try:
    await websocket.close()
except (RuntimeError, WebSocketDisconnect):
    pass
```

이미 끊긴 소켓의 `close()`는 정상 종료 경로로 본다.

## 실측 (127.0.0.1:8000, 실제 음성)

`say -v Yuna`로 만든 음성을 16kHz PCM16으로 `/stream`에 보내고, 마지막에 클라이언트가
먼저 끊었다. 서버 로그에서 `WebSocketDisconnect` traceback이 사라졌는지 확인한다.

## 실측 로그 (127.0.0.1:8000, 수정 후)

클라이언트(수정 전에는 1006 traceback):

```
[  0.02s] ready: ready b18a77b7fc86453ca991b4da39c628a4
[  5.39s] final auto_ask= None 회의는 예산 검토로 시작합니다. 다음 주에 발표합니다.
[  6.55s] auto_ask auto_ask= None 회의는 예산 검토로 시작합니다. 다음 주에 발표합니다.
[  6.56s] answer_evidence auto_ask= True
[  7.87s] answer_done auto_ask= True 회의는 예산 검토로 시작합니다. 다음 주에 발표합니다.
[  8.78s] answer_sentence seq= 0 text= 네, url= /files/tts/2ee007e9...wav
[  8.78s] answer_audio seq= None url= /files/tts/e0f32bcd...wav
[  9.32s] answer_sentence seq= 1 text= 맞습니다. url= /files/tts/2ab9b305...wav
```

서버 로그(클라이언트가 먼저 끊은 뒤 finally의 `close()`):

```
grep -c "WebSocketDisconnect\|Traceback" /tmp/votx_8000.log  →  0
```

`answer_sentence`가 문장 순서(seq 0 → 1)로 왔고, 각 WAV는 `HTTP 200`:

```
s0:200 s1:200 full:200
```

이번 실측은 이슈 #31(자동 질문)과 #32(문장 단위 TTS)를 실제 음성으로 함께 보여준다 :
`final` → 1.16초 뒤 자동 `auto_ask` → `answer_done` → 문장 2개 합성(첫 문장이 전체
합성과 같은 시점, 두 번째는 0.54초 뒤).

## 테스트

- 전체 스위트 : **471 passed** (`python -m pytest tests/ -q`)
- 기존 WebSocket 테스트(`test_stream.py`, `test_live.py`, `test_auto_ask.py`,
  `test_sentence_tts.py`) 모두 통과 — 종료 경로 변경이 정상 흐름을 깨지 않았다.

## 한계

- 이 수정은 로그 오염만 없앤다. 끊김 시 세션 보존·재연결 정책은 바꾸지 않는다.
- `websocket.close()`가 다른 예외(예: `OSError`)를 던지는 경우는 여전히 올라간다.
