# Issue #40 검증 — 답변 재생 중 자기 소리 되먹임 차단

- 브랜치: `feature/GH-40-echo-loop`
- 기준: `develop`(이슈 #39까지)

## 문제

답변 음성이 재생되는 동안에도 마이크 전송이 계속됐다. 같은 장치 스피커에서
재생되는 내 답변 소리가 마이크로 다시 들어 → 확정 전사로 → 침묵 뒤 자동
처리(#31)가 그 문장을 질문으로 삼아 또 답변을 만든다. 자유 대화에서 "답변이
이상하고 같은 말을 반복한다"는 실측의 주된 원인.

```
사용자: 오늘 피곤하네
  → 답변 TTS 재생 시작
  → (재생 중에도 마이크 ON) TTS 소리가 다시 전사됨: "네, 오늘은 힘들었네요…"
  → 침묵 → 자동 처리가 그 문장을 질문으로
  → 또 답변… (루프)
```

## 해결 — 재생 중 전송 차단 + barge-in

`web/live.html`의 `onaudioprocess`(마이크 → WS 바이너리 송신 지점)에 두 가지를 넣었다.

### 1. 재생 중에는 보내지 않는다(AC-1)

`isPlaying()` — 재생 큐(`playQ`)에 재생 중·오디오가 있는 태스크가 있으면 참.
참이면 프레임을 버린다. Web Audio의 `echoCancellation: true`(기존, getUserMedia
옵션)가 스피커 잔향의 대부분을 걷어 내고, 그 잔량도 임계 아래로 떨어져
"보낼 만큼 크지 않다"는 판단과 함께 버려진다.

### 2. 사용자가 말하면 재생을 멈추고 다시 듣는다(AC-2, barge-in)

프레임의 RMS(평균 제곱근 진폭)가 임계(`0.05`, 약 −26 dBFS)를 넘는 것이
**연속 2프레임**(4096 샘플@16kHz = 256ms/프레임, 2개 = 512ms)이면
진짜 사람이 말한 것으로 보고:

- 모든 재생 태스크를 중단(`stopTaskPlayback` — #36의 오디오 즉시 정지 재사용)
- 그 프레임부터는 다시 전송
- 그 말이 침묵 뒤 전사·질문·대화 턴으로 처리됨

임계 1개만 넘는 프레임(마이크 톡, 키보드)은 카운트 1에 그치고,
임계 미만이 끼어들면 카운트가 리셋된다 — 재생이 한 번의 소음에 멈추지 않는다.

## 구현

- `src/voicetotext/web/live.html` :
  - `isPlaying()` — 재생 큐 검사 헬퍼
  - `onaudioprocess` — RMS 계산, 재생 중 send 차단, barge-in 감지·전송 재개
- `tests/test_live_ui_browser.py` : 2건 추가
  - `test_no_send_while_tts_playing` : 재생 시작 전 send, 재생 중(잔향 크기) send 0,
    barge-in(2연속)에 재생 정지·표시·전송 재개
  - `test_barge_in_needs_two_consecutive_frames` : 임계 1개 프레임에 재생은 안 멈추고,
    잔량 끼임에 카운트 리셋

## 검증

### 단위·통합 : 전체 512 passed

```
.venv/bin/python -m pytest tests/ -q     →  512 passed
```

(기존 507 + 브라우저 5. 브라우저 5 = 기존 3 + 신규 2)

### 브라우저 통합 실측(Chromium headless, 가짜 WS·마이크·오디오)

```
test_new_answer_stops_previous_playback        PASSED   (#36 회귀)
test_interrupt_stops_playing_audio_and_late_sentences  PASSED   (#36 회귀)
test_no_send_while_tts_playing                 PASSED   (AC-1·AC-2 신규)
test_barge_in_needs_two_consecutive_frames     PASSED   (AC-2 신규)
```

`test_no_send_while_tts_playing`의 검증 순서 :

1. 재생 없음 → RMS 0.02 프레임 → **1개 send**(정상 전사, 회귀 방지)
2. `answer_sentence` 재생 시작(`isPlaying()===true`)
3. RMS 0.02 프레임 5개 → **send 0건, 재생 유지**(AC-1)
4. RMS 0.5 프레임 1개 → send 0, 재생 유지(1개로는 안 됨)
5. RMS 0.5 프레임 2개 → **send 1건 + 재생 정지**(AC-2)
6. 정지 표시 "재생 중단", 이 후 RMS 0.1 → **send 1건**(전송 재개)

## 한계

- **임계값 고정(0.05 / 2프레임)**. 사용자 목소리 크기와 스피커 잔향 크기에 따라
  barge-in 반응이 달라질 수 있다. 실제 장치(폰 스피커·마이크)에서 잔향이 임계를
  넘으면 재생이 자주 끊길 수 있고, 반대라면 말걸기가 느려질 수 있다.
  다음 단계는 적응형 임계(재생 전 기본 잡음 수준에 비례)인데 이번 범위 밖이다.
- **브라우저 AEC에 의존한다.** `echoCancellation: true`를 지원하지 않는 환경
  (일부 Android)에서는 잔향이 크고, 그 잔량이 임계 2연속을 넘으면 재생이
  사용자 말 없이도 멈출 수 있다.
- **서버에는 "재생 중"을 알리지 않는다.** 차단이 전부 클라이언트 사이드다
  (이슈 scope의 AC-1·AC-2가 클라이언트 전송 차단을 요구했음). 클라이언트
  차단이 실패해도(버그·네트워크) 서버에까지 TTS 문장이 안 들어가는 2층
  방벽은 이번 범위 밖이다.
- **TTS가 없으면 무관** : `answer_sentence`가 없으면 `isPlaying()`은 항상
  거짓이라 기존 동작과 같다.
