# 검증 기록 — Issue #30 [Feature] ui : 실시간 대화 웹 UI

날짜: 2026-11-30 · 분기: `feature/GH-30-live-ui`

## 구현 내용

- `src/voicetotext/api.py`
  - `PAGES`에 `live` 등록, `GET /live` 라우트 추가(`live.html` 서빙)
- `src/voicetotext/web/live.html` (신규, 단일 HTML)
  - 브라우저 마이크 캡처: `getUserMedia` → `AudioContext(16kHz)` →
    `ScriptProcessor(4096)`로 PCM16 변환, 4096샘플(약 128ms)씩 `/stream` WS에
    바이너리 프레임으로 송신
  - 텍스트 질문: `#q` 입력 + Enter/질문 버튼 →
    `{"type":"ask","question":...}` JSON 프레임
  - 수신 프레임 렌더링: `ready`(세션 id), `interim`(초록 가변 전사),
    `final`(확정 전사), `answer_delta`(스트리밍 답변), `answer_evidence`(근거),
    `answer_done`, `answer_audio`(자동 재생 + `▶` 표시), `tts_error`,
    `answer_error`
  - 상태 표시: `마이크를 켜세요` → `● 들리고 있습니다` →
    `마이크 꺼짐 — 다시 켜면 이어 전사합니다`, WS 끊기 시 `연결 끊김`
- `src/voicetotext/web/index.html`
  - 홈 화면에 `실시간 대화 →` 링크 추가

## 테스트

### 1. 통합(플레잉) — `tests/test_live_ui_browser.py` (신규)

Chromium headless에서 실제 `/live`를 열고 WebSocket·`getUserMedia`·
`AudioContext`·`Audio`만 가짜로 대치한 뒤:

- `ready` 수신 → `#sess`에 `sess-fake` 표시
- 마이크 버튼 클릭 → `getUserMedia` 1회 호출, 상태가 `● 들리고 있습니다`로
  전환, `#send` 버튼 활성화
- `예산은 얼마였어?` 입력 → `#send` 클릭 → WS `ask` 프레임
  `{"type":"ask","question":"예산은 얼마였어?"}` 송신 확인
- 서버가 쏜 `answer_delta`×2 → `#ans-t1`에 `회의를 예산으로 시작했습니다.`
  렌더 확인
- `answer_audio` 수신 → `#ans-t1 .tts` 재생 시도 표시 렌더 확인

```
tests/test_live_ui_browser.py::test_live_page_browser_flow PASSED
```

### 2. 전체 스위트

```
456 passed, 72 warnings in 51.65s
```

(기존 453건 + 신규 `test_live_ui.py` 2건 + `test_live_ui_browser.py` 1건)

### 3. 실서버 스모크 — `127.0.0.1:8000`

| 항목 | 결과 |
|---|---|
| `GET /live` | 200 |
| `GET /` (홈) | 200, `실시간 대화` 링크 포함 |
| `GET /health` | 200 |

브라우저에서 직접 마이크 연동 확인은 이 환경에 마이크가 없어
플레이이트 헤드리스 검증으로 대체했다. WS 바이너리→전사→답변→TTS 흐름은
`/tmp/votx_live.py` 간이 클라이언트로 8000 서버에서 이미 실측
완료(전사 `안녕하세요, 오늘 회의는 예산 검토로 시작하겠습니다.` →
답변 `회의를 예산 검토로 시작했습니다.`, `answer_done`·`answer_audio`,
WAV `GET 200`).

## 한계·참고

- `ScriptProcessor`는 비권장 API지만 단일 HTML에 내장하려면
  `AudioWorklet`(별도 파일 필요)보다 단순하다. Chrome은
  `processor → destination` 연결 없이는 콜백이 안 도는 경우가 있어 연결해
  둔다(헤드폰으로 들리지 않는 잡음 레벨은 무시).
- `answer_audio` 재생은 `Audio.play()` 자동 재생 시도이며, 브라우저가
  자동 재생을 막으면 `▶ 음성 답변` 표시만 남는다.
- 침묵 감지 자동 질문(`#31`)과 문장 단위 TTS·중단(`#32`)은 다음 이슈에서
  이 UI 위에 얹는다.
