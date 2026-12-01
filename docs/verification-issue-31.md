# 검증 기록 — Issue #31 [Feature] api: 침묵 감지 시 자동 질문

날짜: 2026-12-01 · 브랜치: `feature/GH-31-auto-ask`

## 구현 내용

- `src/voicetotext/config.py`
  - `Settings.live_auto_ask_s`: `VT_LIVE_AUTO_ASK_S`, 기본 3.0초(0이면 off)
- `src/voicetotext/api.py` (`/stream` WS)
  - **침묵 타이머 기준** : VAD 발화 진행 중이거나 확정 구간(final)이 나온 순간을 "마지막 발화"로
    갱신(`last_audio_at`). 무음만 오면 갱신하지 않아 침묵이 쌓인다.
  - **워치 태스크** : 0.25초마다 조건을 점검 — 수신 루프가 프레임 대기 중이므로
    별도 태스크가 필요하다.
  - 트리거 조건: off 아님 + 발화 있었음 + 지금 발화 중이 아님 + 전사 있음 +
    답변 진행 중 아님 + 같은 전사문에 이미问过 아님 + 침묵 ≥ N초
  - 트리거 시 `{"type":"auto_ask","question":...}` 프레임 → 같은 태스크가
    `answer_*`를 만든다. `answer_evidence`·`answer_delta`·`answer_done`(·`tts_error`·
    `answer_error`)에 `auto_ask:true`가 붙어 화면이 "자동으로 물었습니다"를
    표시할 수 있다(프레임 구조만 — UI 반영은 #30·#32 영역).
  - 재트리거 방지 3종: ① 답변 진행 중(`answer_tasks`) 대기 → 끝나면 재점검,
    ② `auto_ask_fired_for`(같은 전사문 1회만; 명시적 ask한 문장도 포함),
    ③ 발화 재개 시 타이머 재시작.
- `tests/test_auto_ask.py` (7개)
  - AC-1 침묵 0.3초(테스트용) → `auto_ask` + `answer_done(auto_ask=true)`, 모델 1회
  - AC-1' 명시적 ask 프레임엔 `auto_ask` 키 없음(구분 확인)
  - AC-2 침묵 타이머 중 발화 재개 → 트리거 0회
  - AC-2' 2초 걸린 첫 답변 진행 중 새 전사 확정 → 2번째 자동 질문은 첫 답변 종료 후
    (시차 ≥1.9초)
  - AC-2'' 같은 전사문에 자동 질문 1회만(침묵이어져도 재질문 없음)
  - AC-3 `VT_LIVE_AUTO_ASK_S=0` → 침묵에도 자동 질문 없음, 명시적 ask는 정상
  - AC-3' 전사 없는 세션(무음만) → 자동 질문 없음

## 테스트 결과

- `pytest tests/test_auto_ask.py` : **7 passed**(14.17s)
- 전체 스위트 `pytest tests/` : **463 passed**(65.78s, 기존 456 + 신규 7)

## 실측

- `tests/` 밖에서 단독 WS 시연: `create_app`에 `FakeEngine`·`FakeAsker`(에너지 VAD,
  `VT_LIVE_AUTO_ASK_S=0.3`)을 넣고 `TestClient.websocket_connect("/stream")`으로
  `tone_pcm(0.6)+silence_pcm(1.2)`을 보내면 `ready → final(회의를 시작합니다) →
  auto_ask(question=마지막 전사문) → answer_done(auto_ask:true, answered)` 순으로
  프레임이 온다(아래 "테스트"가 이 경로를 재현).
- 실 마이크·실 LLM은 이 PC에 없으므로(마이크 부재, Ollama 미기동) 자동화 테스트와
  위 인프로세스 WS 시연으로 AC를 커버했다.

## 한계

- 침묵 기준은 "마지막 발화(확정) 후"이므로, 말을 한 문장만 하고 바로 끊는다면
  VAD 확정(기본 1초 침묵 후) + N초가 겹쳐 체감 지연은 `1초 + N초`다. N 기본값 3초.
- "같은 전사문 1회" 제한은 문장 단위로 판별한다 — 같은 말을 두 번 해도 전사문 텍스트가
  같으면 한 번만 자동 질문한다(의도한 동작).
- TTS 음성은 auto_ask 답변에도 붙는다(#27 재사용). 재생·중단은 #32에서 다룬다.
