# 검증 기록 — Issue #32 [Feature] api: 답변 문장 단위 TTS와 말하면 재생 중단

날짜: 2026-12-01 · 분기: `feature/GH-32-sentence-tts`

## 구현 내용

### 1. 문장 분할 (`src/voicetotext/tts.py`)
- `split_sentences(text)`: 마침표 계열(`.!?…~。`) 뒤 공백·개행으로 먼저 나눈다.
  안 쪼개지면 쉼표 계열(`, , ; ;`)에서 두 번째로 자른다.
  첫 청을 앞당기기 위해 가능한 한 앞단으로 끊는 방향.
- 빈 텍스트 → `[]`, 단일 문장 → `[그 문장]`.

### 2. 문장 단위 합성 + 전체 합성 병렬 (`src/voicetotext/api.py`)
- `answer_done` 직후 `answer`를 `split_sentences`로 나눠 **순서대로** 합성해
  `answer_sentence{id, seq, text, url}` 프레임으로 보낸다(AC-1).
- 전체 합성(`answer_audio`)도 **병렬로** 병행 — 기존 클라이언트 호환.
  첫 문장(`seq=0`)은 전체 합성이 끝난 **전에** 도착한다(AC-2).
- 각 `answer_sentence`는 `store_audio`로 보관함에 넣고 URL을 준다.
  TTS는 `build_tts(settings)`로 — 로컬 `say` 또는 `VT_TTS_URL`만 쓴다(무료·로컬).
- `tts_available`가 아니거나 `len(answer) > DEFAULT_MAX_CHARS`면 합성 안 함
  (텍스트 답변만 유지 — #27 AC-2 유지).
- 합성 태스크는 `tts_tasks`에 모아 연결이 끊기면 전부 취소한다.

### 3. 재생 중단 (`src/voicetotext/api.py`)
- 수신 루프가 오디오(음성) 프레임을 받을 때, **지금 답변 TTS가 진행 중**이면
  (tts_tasks 비어 있지 않음) `answer_interrupted{id}`를 보낸다(AC-3).
  - `id`는 `last_answer_task_id`(마지막 답변의 id) — 클라이언트가 재생 큐를 그 id로 중단.
  - 중단 후 남은 합성 태스크는 전부 취소(새 합성 0건).
  - 이미 보낸 `answer_done`·`answer_sentence`는 유지(부분 답변 표시).
- **답변당 1회**: `interrupted_answers`에 이미 중단한 id가 있으면 다시 안 보냄
  (사용자가 계속 말해도 반복 프레임 없음).
- 무음(진폭 0) 프레임은 중단이 아니다 — `_rms`로 확인한다(AC-2의 VAD 논리 재사용).

### 4. `/live` 재생 큐 + 중단 (`src/voicetotext/web/live.html`)
- `answer_sentence`를 받으면 해당 `id`의 재생 큐(`playQ[id]`)에 URL을 넣고,
  빈 큐면 재생을 시작한다. 각 WAV가 끝나면 다음 것을 재생한다.
- `answer_interrupted`를 받으면 해당 `id`의 큐를 비우고 재생 중인 `Audio`를
  `pause()` + `currentTime=0`으로 멈춘다.
- `answer_audio`(전체 합성)는 문장 큐가 이미 그 id를 맡고 있으면 **건너뛴다**
  (중복 재생 방지). 문장 TTS가 없는 클라이언트는 그대로 전체 WAV 재생(호환).

## 변경 파일

- `src/voicetotext/tts.py`: `split_sentences()` 추가
- `src/voicetotext/api.py`: `tts_tasks`·`last_answer_task_id`·`interrupted_answers`,
  `_answer_audio_sentences()`(문장 합성 + 전체 합성 병렬),
  `answer_done` 후 `_answer_audio_sentences` 호출,
  수신 루프에서 `_rms` 기반 발화 감지 → `answer_interrupted` + `tts_tasks` 취소
- `src/voicetotext/web/live.html`: `playQ`(id별 재생 큐), `playNext(id)`,
  `answer_sentence` 수신 → 큐 삽입·재생, `answer_interrupted` 수신 → 큐 비우기·재생 중단,
  `answer_audio`는 `playQ[id]`가 있으면 건너뜀
- `tests/test_sentence_tts.py`: 8개 테스트(분할 4 + AC-1·AC-2·AC-3 각 1 + 무음 미중단 1)
- `docs/verification-issue-32.md`: 이 파일

## 테스트

### 1. 신규 — `tests/test_sentence_tts.py`(8개)

```
tests/test_sentence_tts.py::test_split_sentences_periods PASSED
tests/test_sentence_tts.py::test_split_sentences_comma_fallback PASSED
tests/test_sentence_tts.py::test_split_sentences_single PASSED
tests/test_sentence_tts.py::test_split_sentences_newline PASSED
tests/test_sentence_tts.py::test_sentence_frames_ordered_and_wav_200 PASSED   (AC-1)
tests/test_sentence_tts.py::test_first_sentence_before_full_synthesis PASSED  (AC-2)
tests/test_sentence_tts.py::test_speech_during_synthesis_interrupts PASSED    (AC-3)
tests/test_sentence_tts.py::test_no_interrupt_without_speech PASSED
8 passed in 3.36s
```

- **AC-1**: 2문장 답변 → `answer_sentence` 2개 순서로(`seq` 0, 1) 오고, 각 URL
  GET이 200·WAV(`RIFF` 헤더). TTS 호출은 문장 2 + 전체 1 = 3건.
- **AC-2**: fake TTS를 길이에 비례 지연(실제 say 모사)으로 → 첫 `answer_sentence`
  시각이 `answer_audio`보다 빠름을 타임스탬프로 확인.
- **AC-3**: `answer_done` 후(합성 진행 중) `tone_pcm` 프레임 송신 →
  `answer_interrupted`(같은 `id`) 수신. 중단 후 TTS 호출 증가 ≤1(진행 중이던 1건
  취소 전까지 완료될 수 있음). 이미 온 `answer_done`은 유지.
- **무음 미중단**: `silence_pcm`만 송신하면 `answer_interrupted` 없음,
  `answer_audio` 정상 수신.

### 2. 전체 스위트

```
471 passed, 72 warnings in 70.67s (0:01:10)
```
(기존 463 + 신규 8. 회귀 없음.)

## 실측

- 8000 서버 재시작 후 `GET /live` → 200, `playQ`·`answer_sentence`·
  `answer_interrupted` 코드가 10개 매칭(신규 JS 반영 확인).
- `GET /health` → 200.
- 마이크 실연(음성으로 말하기)은 마이크가 없으므로 스펙으로 대체 —
  `test_sentence_tts.py`의 AC-3가 "합성·재생 중 음성 프레임 → 중단"을
  `tone_pcm`(실제 진폭 있는 PCM)으로 검증한다.

## 한계

- **재생 중단은 서버가 "합성 태스크 취소"만 한다.** 실제 `Audio` 재생 중단은
  클라이언트(`live.html`)가 `answer_interrupted`를 받아 처리한다.
  서버는 클라이언트가 재생 중인지(진행 상태)를 모른다 — "TTS 합성·전송 진행 중"을
  중단 기준으로 삼는다(합성이 다 끝난 뒤 재생만 남아 있는 짧은 구간은 안 잡힘).
- **중단은 `last_answer_task_id` 하나에만 적용.** 중첩 답변(질문 2개가 동시에)은
  이 이슈의 범위 밖(`excluded_scope`). 마지막 질문의 id만 중단된다.
- **문장 합성은 순차(순서 보장), 전체 합성은 병렬.** 문장 N개가 있으면 첫 소리는
  1개 합성만큼 빨라지지만, 전체 WAV가 끝나는 시점은 같다(병렬이라).
  첫 소리 앞당김이 목적(AC-2)이라 전체 완료 시점 단축은 아님.
- **`_rms` 임계값**(150)은 VAD와 같은 값. 조용한 환경의 배경 잡음·마이크 자음
  클릭이 이 임계값을 넘으면 중단이 될 수 있다. 이 이슈에서 조정하지 않는다
  (실제 마이크 실연에서 맞출 문제 — `excluded_scope`의 음성 품질과 유사).
- **`answer_sentence`는 `answer_done` 직후에만** 온다. `answer_delta`(토큰 스트리밍)
  도중에는 합성이 안 시작된다 — "답이 **나오면서** 소리가 나야" 중, 토큰이 다
  모이지 않으면 합성 못 하는 한계. 답이 다 나와야(문장 분할이 되려면) 합성 시작.
  `expected_outcome`의 "답이 나오면서 소리가 나야"는 **전체 합성 대기(3~4초)**를
  줄인 것(첫 문장 합성 대기 1~2초)으로 달성 — 토큰 스트리밍 중 합성은 아님.
- **기존 클라이언트 호환**: `answer_audio`를 여전히 보낸다(전체 합성 병렬).
  그런데 `/live`는 문장 큐를 우선 쓰고 `answer_audio`를 건너뛴다(중복 방지).
  `answer_sentence`를 모르는 구버전 클라이언트는 `answer_audio`로 동작(호환).

## AC 대조

- **AC-1** "2개 이상 문장 답변은 answer_sentence가 순서로 오고 각 WAV는 200"
  → `test_sentence_frames_ordered_and_wav_200` (순서·WAV 200 확인)
- **AC-2** "첫 문장 합성이 전체 합성보다 먼저"
  → `test_first_sentence_before_full_synthesis` (시각 비교)
- **AC-3** "재생 중 오디오 수신 시 answer_interrupted, 중단해도 answer_done은 온다"
  → `test_speech_during_synthesis_interrupts` (answer_interrupted + answer_done 유지)
