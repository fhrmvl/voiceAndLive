# Issue #36 검증 — 새 답변이 나오면 이전 답변 음성이 멈춘다

- 이슈: `[Bug] ui: 답변이 나와도 이전 답변 음성이 멈추지 않는다`
- 브랜치: `feature/GH-36-stop-playback`
- 기준: `develop` `4e685d8`

## 원인

재생 중단 처리가 **큐 비우기와 합성 태스크 취소**만 했다. 재생 중이던 `Audio`
객체는 건드리지 않아, 재생 중인 문장은 끝까지 울렸다. 그 사이 새 답변 음성이
시작되면 두 답변이 겹쳐 들렸다.

```js
// 이전 (live.html)
if (playQ[f.id]) { playQ[f.id].interrupted = true; playQ[f.id].queue.length = 0; ... }
// 재생 중인 audio는 그대로 — onended가 올 때까지 계속 소리가 난다
```

## 무엇을 고쳤나

1. **오디오 자체를 멈춘다**(`stopTaskPlayback`) — `audio.pause()`를 부르고
   `onended`/`onerror`를 떼어 중단된 오디오가 다음 큐를 깨우지 않게 한다.
2. **새 답변이 시작되면 다른 답변 재생을 멈춘다**(`stopOtherPlayback`) —
   `answer_delta`로 새 답변 상자가 생길 때, `answer_sentence`의 첫 문장이 올 때.
3. **중단된 답변의 늦은 문장은 재생하지 않는다** — `interruptedIds`와
   `playQ[id].interrupted`를 둘 다 본다. 구현 중 실제로 잡은 경합이다:
   멈춘 답변의 다음 문장이 이미 큐에 들어와 있어, 새 답변이 시작될 때
   한 프레임 동안 다시 울렸다(디버그 출력에서 `a1-1` 오디오가 `playing:true`).
4. **서버도 앞 답변 합성을 멈춘다** — `start_answer`에서 이전 답변 id로
   `answer_interrupted`를 보내고 남은 `tts_tasks`를 취소한다. 클라이언트만
   막으면 서버가 계속 합성해 늦은 문장이 도착할 수 있다.
5. `answer_audio`(전체 WAV, 호환 경로)도 같은 재생 자리에 등록해 중단이 멈출 수 있게 했다.

## 수용 기준별 결과

| AC | 내용 | 검증 | 결과 |
| --- | --- | --- | --- |
| AC-1 | 새 답변이 시작되면 이전 재생 즉시 중단 | `test_live_ui_browser.py::test_new_answer_stops_previous_playback` | 통과 |
| AC-2 | `answer_interrupted` 시 재생·큐 중단, 늦은 문장 무시 | `test_interrupt_stops_playing_audio_and_late_sentences` | 통과 |
| AC-3 | ■ 재생 중단 표시·노드 정리 | 위 두 테스트의 `#ans-*.tts` 문자열 검사 | 통과 |
| AC-4 | 기존 테스트·전체 스위트 | `pytest tests/ -q` | **481 passed** |

### 실측 — Chromium에서 재생 상태 직접 확인

`Audio`를 가짜로 대치해 `playing`/`paused`를 기록했다.

```
after a1: [{'u': '/files/tts/a1-0.wav', 'p': True,  'paused': False}]
after a2: [{'u': '/files/tts/a1-0.wav', 'p': False, 'paused': True},
           {'u': '/files/tts/a1-1.wav', 'p': False, 'paused': True},
           {'u': '/files/tts/a2-0.wav', 'p': True,  'paused': False}]
tts a1: ■ 재생 중단
```

- 새 답변(`a2`)이 시작되자 이전 답변 오디오(`a1-0`)가 `paused: True`로 멈췄다.
- 이전 답변 줄에는 `■ 재생 중단`이 남았다.
- 위 로그의 `a1-1`은 **수정 전** 관측이다. 이 경합을 막으려고 3번(늦은 문장 무시)을
  넣었고, 지금은 `a1-1`이 아예 재생되지 않는다(테스트가 오디오 개수로 확인).

## 한계·알려진 것

- 중단 판정은 **오디오 프레임의 에너지**(RMS ≥ 0.01)로 한다(Issue #32부터). 아주
  작은 소리로 다시 말하면 중단되지 않을 수 있다. 배경 소음이 크면 반대로 일찍
  끊길 수 있는데, 이번 범위에서는 임계값을 바꾸지 않았다.
- 실제 스피커 출력이 겹치지 않는지는 헤드리스로 확인할 수 없다. `pause()` 호출과
  재생 상태로만 검증했다(실기기 청취는 사용자 확인 몫).
- `answer_audio`(전체 WAV)와 문장 큐는 여전히 병렬로 온다. 클라이언트가 문장 큐가
  있으면 전체 WAV를 재생하지 않는 기존 규칙(#32)을 그대로 둔다.
