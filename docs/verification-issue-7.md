# Issue #7 검증 기록 — 단어 단위 타임스탬프

- 검증 시각: 2026-11-28
- 환경: macOS arm64(Apple M 계열), Python 3.11.15, faster-whisper 1.2.1, torch 2.15.0, ffmpeg
- 샘플: `say`로 단어를 하나씩 합성하고 사이에 무음(0.4·0.6초)을 넣어 이어 붙인 파일.
  각 단어의 실제 발화 시작·끝은 `ffmpeg silencedetect`(noise=-45dB)로 쟀다 → 정답 시각.

## AC-1 응답 JSON words 배열에 word·start·end가 모두 있다

실제 서버(`TestClient`)에 실제 엔진(tiny)으로 업로드해 응답을 그대로 JSON 파싱했다.

```
upload: 202 queued
text: the quick brown fox jumps over lazy dog again today.
words: 10
   {'word': 'the', 'start': 0.0, 'end': 0.34, 'confidence': 0.3281} → str/float/float/float
   {'word': 'quick', 'start': 0.832, 'end': 1.22, 'confidence': 0.6887}
   {'word': 'brown', 'start': 1.6, 'end': 2.14, 'confidence': 0.4845}
all have word/start/end: True
```

- `GET /jobs/{id}/transcript` → `{id, state, text, words[]}`
- `GET /jobs/{id}/words` → `{id, state, words[]}` (자막·편집기용 별도 경로)
- 엔진이 준 `confidence`는 numpy 스칼라라 그대로 두면 JSON 직렬화가 깨진다. `float()`로 바꿔 내보낸다.
- `whisper.cpp` 엔진은 단어 시각을 주지 않으므로 `words`가 빈 배열이고 `text`만 나온다(의도된 대체 경로).

## AC-2 시간순·비중복 위반 0건

```
words 10 / beyond end [] / violations {'words': 10, 'out_of_order': 0, 'missing': 0}
```

1초 구간으로 잘라 처리한 파일(4.1초, 발화-무음-발화)에서도 구간 오프셋을 더한 뒤
시간축이 이어진다:

```
state done duration 4.101 words 10
sample [{'첫번째', 0.0, 0.54}, {'바루에', 0.54, 0.92}] … [{'바로입니다.', 3.28, 3.98}]
beyond end: []  violations out_of_order 0
```

구간 경계를 넘는 시각은 `clamp_words`가 파일 길이로 자르고, 겹치면 앞 단어 끝에 붙인다.

## AC-3 단어 시작 시각 오차 300ms 이내

**보정 전(Whisper 원본)** — 단어 사이 침묵이 다음 단어에 붙어 시작이 이르다:

| 모델 | 평균 오차 | 최대 오차 |
|---|---|---|
| tiny | 362 ms | 451 ms |
| base | 522 ms | 720 ms |

**보정 후** — VAD 발화 경계에 단어를 시간순으로 짝지어 시작을 실제 발화 지점으로 옮긴다:

| 샘플 | 모델 | 짝지은 단어 | 평균 오차 | 최대 오차 |
|---|---|---|---|---|
| 영어 10단어 | tiny | 10 | 23 ms | 101 ms |
| 영어 10단어 | base | 10 | 23 ms | 101 ms |
| 한국어 5단어 | base | 4 | 35 ms | 64 ms |

영어 샘플 상세(tiny):

| # | 정답 단어 | 정답 시작 | 인식 단어 | 인식 시작 | 오차 |
|---|---|---|---|---|---|
| 1 | the | 0.000 | the | 0.000 | +0 ms |
| 2 | quick | 0.778 | quick | 0.832 | +54 ms |
| 3 | brown | 1.574 | brown | 1.600 | +26 ms |
| 4 | fox | 2.427 | fox | 2.528 | +101 ms |
| 5 | jumps | 3.420 | jumps | 3.424 | +4 ms |
| 6 | over | 4.391 | over | 4.384 | -7 ms |
| 7 | lazy | 5.179 | lazy | 5.184 | +5 ms |
| 8 | dog | 6.071 | dog | 6.080 | +9 ms |
| 9 | again | 6.826 | again | 6.848 | +22 ms |
| 10 | today | 7.710 | today. | 7.712 | +2 ms |

한국어 샘플(base, `say -v Yuna`) — tiny/base가 두 단어를 합치거나 잘못 알아들어
짝이 없는 단어가 있지만, 시각은 짝지은 단어 모두 300ms 안이다:

| # | 정답 단어 | 정답 시작 | 인식 단어 | 인식 시작 | 오차 |
|---|---|---|---|---|---|
| 1 | 첫번째 | 0.000 | 첫 (알아듣기 실패) | 0.064 | +64 ms |
| 2 | 발화입니다 | 1.177 | 바로아입니다. (알아듣기 실패) | 1.184 | +7 ms |
| 3 | 여기는 | 2.374 | 여기는 | 2.368 | -6 ms |
| 4 | 테스트 | 3.329 | 테스트입니다. | 3.392 | +63 ms |
| 5 | 입니다 | 4.298 | (못 찾음 — 앞 단어에 합쳐짐) | — | — |

첫 시도에서 최대 오차가 451ms로 남았던 원인은 짝짓기 방식이었다. 가장 가까운 경계를
따로 고르면 앞 단어의 발화 시작에 뒤 단어가 붙는다. 단어와 발화 구간을 **시간순으로만**
짝짓도록(구간을 한 번만 쓰도록) 고친 뒤 위 수치가 나왔다.

## AC-4 무료 모델만으로 정렬이 동작한다

유료 키를 모두 비우고(`OPENAI_API_KEY`·`HF_TOKEN`·`DEEPL_API_KEY`) 소켓을 가로채
루프백 외 연결을 막은 뒤, 전사·단어 시각·VAD 보정까지 실행했다.

```
engine: faster-whisper device: cpu
engine words: 10 first: {'word': 'the', 'start': 0.0, 'end': 0.34, ...}
vad intervals: 10 first: (0.0, 0.576)
refined: 10
blocked_outbound: 0
keys set: []
```

- 쓰는 모델: Whisper(faster-whisper/openai-whisper, MIT) + Silero VAD(MIT). 둘 다 로컬 추론이다.
- Silero가 없으면 표준 라이브러리만 쓰는 에너지 VAD로 내려간다(`VT_VAD=energy`).
- wav2vec2 정렬은 쓰지 않았다. torchaudio가 없고, 모델을 추가로 받아야 하며, VAD 경계
  보정만으로 AC-3(300ms)을 만족했기 때문이다. 이슈 계약의 `include`에 적힌 방식과 다르므로
  아래에 남긴다.

### 계약과 달라진 점

계약 `scope.include`는 "wav2vec2 정렬로 세그먼트 경계 보정"을 적었다. 실제 구현은
**VAD 발화 구간 기반 경계 보정**이다. 이유:

1. wav2vec2 정렬(WhisperX 방식)은 별도 정렬 모델을 받아야 하고 torchaudio에 의존한다.
   이 환경에는 torchaudio가 없고, 새 의존성을 넣으면 설치 부담이 늘어난다.
2. 측정 결과 VAD 경계 보정만으로 평균 23ms·최대 101ms로 AC-3(300ms)을 넉넉히 만족했다.
3. AC-4(무료·로컬) 조건은 두 방식 모두 만족하지만, VAD 쪽이 의존성이 적다.

## 테스트

```
61 passed, 2 warnings in 2.18s
```

- `tests/test_words.py`(18): `Word` dict 형태(AC-1), 시간순·비중복 검사(AC-2), 구간 오프셋,
  파일 길이 초과 자르기, VAD 구간 나누기, 경계 보정(순서 보존·먼 경계는 그대로·실제 오디오)
- `tests/test_api.py`(+3): 응답의 `words` 스키마(AC-1), 1초 구간 파일에서 시간축 이어짐(AC-2),
  없는 작업 404
- 기존 40개는 그대로 통과한다.
