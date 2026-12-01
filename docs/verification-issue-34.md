# 검증 기록 — Issue #34 [Change] ui: 질문 입력 제거, 마이크 하나로 실시간 대화

날짜: 2026-12-01 · 분기: `feature/GH-34-mic-only`

## 바꾼 것

### `src/voicetotext/web/live.html`
- 질문 입력(`#q`)·`#send`·`ask()` 삭제. 마이크 버튼(`#mic`) 하나로 시작/멈춤
  - 문구: `대화 시작` ↔ `대화 멈추기`
- **hello 누락 버그 수정** : 서버 `/stream`은 클라이언트의 hello(JSON)를 첫 메시지로
  기다려 세션을 연다(`ready` 응답). 페이지가 이를 보내지 않아 실제 브라우저에서
  `ready`도 오디오 처리도 없었다. 가짜 WS를 쓰는 테스트가 이 누락을 가리고 있었다.
  → `ws.onopen`에서 `{"session_id": sessionId}`를 먼저 보낸다.
- 세션 이어받기 : `ready.session_id`를 `sessionStorage["votx.session"]`에 기억해
  새로 고침해도 같은 세션(전사 이력)으로 이어진다.
- 초안 잔재 제거 : 빈 interim은 줄을 만들지 않고, `final`이 오면 `#draft` 줄을 지운 뒤
  확정 전사 줄을 추가한다(전에는 "나 (말하는 중)" 줄이 남았다).
- 안내 문구 정리(첫 화면, 상태 표시).

### 서버
변경 없음. `/stream`의 `ask` 프로토콜은 스크립트·다른 클라이언트용으로 그대로 둔다.

## 테스트

```
.venv/bin/python -m pytest tests/ -q
471 passed
```

- `tests/test_live_ui.py`
  - `#q` 없음, `#mic` 있음, hello 송신 문자열(`JSON.stringify({ session_id: sessionId })`)
- `tests/test_live_ui_browser.py` (Playwright headless, 가짜 WS·마이크)
  - `ready` → `#sess` 표시
  - `대화 시작` 클릭 → `getUserMedia` 1회, 상태 `● 들리고 있습니다`
  - 오디오가 WS **바이너리**로 나감(`__binaryBytes == 4096*2`)
  - `final`/`answer_delta`/`answer_sentence` 렌더
  - `#q`·`#send` 없음 확인

## 실측 (실제 Chromium + 실제 서버 127.0.0.1:8000)

`VT_LIVE_AUTO_ASK_S=2.0`, `say -v Yuna` 음성을 16kHz PCM16으로 0.1초 간격 주입.

```
대화 시작 클릭 → 상태: ● 들리고 있습니다
[초안] 나 (말하는 중): 회의는 예산
[확정] 나: 회의는 예산 검토로 시작합니다 . 다음 주에 발표합니다 .
[자동 질문] 질문: 회의는 예산 검토로 시작합니다 . 다음 주에 발표합니다 .
[답변] 네, 맞습니다 .
▶ 음성 답변
```

- 마지막 `#log`에 `나 (말하는 중)` 줄이 남지 않음(AC-4)
- 답변 음성 문장 WAV `GET 200`
- 클라이언트가 먼저 끊은 뒤 서버 로그 traceback 0건(#33 수정 유효)

## 한계

- 이 화면은 **자동 질문이 켜진 상태**(`VT_LIVE_AUTO_ASK_S > 0`)를 전제로 한다. 0이면
  마이크로 말해도 답이 오지 않는다(질문 수단을 없앴으므로). 기본값 3.0초.
- 마이크는 보안 컨텍스트에서만 허용된다. 폰 등 다른 기기에서 쓰려면 HTTPS(로컬 인증서)
  또는 Chrome 플래그가 필요하다.
- 자동 질문은 마지막 확정 전사를 그대로 질문으로 보낸다. 전사 오류가 있으면 그대로
  질문이 된다.
