# Issue #6 검증 기록 — 화자 구분

- 검증 시각: 2026-11-28
- 환경: macOS arm64, Python 3.11.15, faster-whisper 1.2.1(model=base), speechbrain 1.1.2
- 샘플: `/tmp/two-speaker.wav` — 화자 A(한국어 음성, Yuna)·B(영어 음성, Samantha)가 0.7초 틈을
  두고 번갈아 말하는 16초 파일. 각 조각의 실제 길이로 정답 구간을 계산해 두었다(`/tmp/two-speaker-truth.json`).

## 경로 선택 — 무료 조건

| 경로 | 모델 | 토큰 | 확인 |
|---|---|---|---|
| `embedding`(기본) | speechbrain `spkrec-ecapa-voxceleb`(Apache-2.0) | 불필요 | 내려받기·실행 성공 |
| `pyannote` | `pyannote/speaker-diarization-community-1` | **필요**(게이트, 401) | `https://huggingface.co/pyannote/...` → 401 |

pyannote 가중치는 Hugging Face 게이트라 무료 토큰과 약관 동의가 필요하다. 그래서 기본 경로는
토큰 없이 도는 ECAPA 임베딩 경로로 두고, pyannote는 토큰이 있을 때만 쓰도록 했다. 토큰이 없으면
실패하지 않고 기본 경로로 내려가며 사유를 `diarization.note`에 남긴다.

## AC-1 — 화자를 나누고 문장마다 라벨

`diarize_embeddings` 실측(`/tmp/dia_eval.py`):

```
정답 A [0.00-2.60] → 화자1     정답 B [3.36-5.28] → 화자2
정답 A [6.10-8.04] → 화자1     정답 B [8.74-10.72] → 화자2
정답 A [11.42-13.63] → 화자1   정답 B [14.33-15.73] → 화자2
분리 성공: True (6/6)
```

화자 수를 주지 않았는데 **2명으로 추정**했고, 6개 발화가 모두 정확히 갈렸다(미배정 0).

API 전 구간(`POST /jobs` → 완료 → `GET /jobs/{id}/transcript`) 확인:

```
화자1: 안녕하세요, 오늘 회의 시작하겠습니다. | 화자2: Yes, I will share the document first. |
화자1: 예산 부분은 어떻게 됐나요? | 화자2: It increased a little since last week. |
화자1: 그럼 다음 주에 다시 확인하죠. | 화자2: Sounds good see you then.
```

## AC-2 — 화자 수 지정

`num_speakers=2`로 같은 파일을 처리 → `speakers: 2`, 6개 발화 모두 기대 화자와 일치.
지정값은 자동 추정보다 우선한다(추정 함수를 호출하지 않는다).

## AC-3 — 화자 라벨 이름 바꾸기·유지

```
PATCH /jobs/{id}/speakers {"labels": {"화자1": "김민수"}} → 200
[{"speaker":"화자1","label":"김민수","segments":3},
 {"speaker":"화자2","label":"화자2","segments":3}]
재조회 유지: True
읽기 텍스트: "김민수: 안녕하세요, …  | 화자2: Yes, …  | 김민수: 예산 부분은 …"
```

붙인 이름은 `GET /jobs/{id}/transcript`의 `text`와 `GET /jobs/{id}/speakers`에 함께 반영된다.

## AC-4 — 무료·로컬

- 기본 경로는 무료 모델(speechbrain ECAPA, Apache-2.0)만 쓴다. 유료 API 호출 없음.
- 모델은 처음 한 번 내려받고 이후 로컬 캐시(`/tmp/voicetotext/models/…`)에서 읽는다.
- pyannote는 무료 등급 토큰으로만 동작하며, 토큰이 없으면 자동으로 기본 경로로 내려간다.

## 한 화자 오디오를 나누지 않는지

한 사람이 12초 말한 파일(`/tmp/one.wav`) → `speakers: 1`, `note: 발화 구간이 하나뿐이라 화자를
나누지 않았습니다.` 거리 분포가 고를 때 실루엣이 임의로 2를 고르는 문제를 막으려고 평균 코사인
거리 하한(`SAME_SPEAKER_DISTANCE`)과 실루엣 하한(`MIN_SILHOUETTE`)을 두었다.

## 회귀 검사

`tests/test_diarize.py` 14개 — 세그먼트 묶기(침묵 경계·최대 길이·word_ids), 겹침 기준 화자 배정,
먼 구간 미배정, 라벨 순서, 읽기 텍스트, 군집화, 화자 수 추정(2명/1명), 경로 선택(모르는 방식 거부·
토큰 없음 폴백·기본 경로 무토큰). 전체 93 passed.

실제 모델 정확도는 위 실측으로 확인하며, 테스트는 모델을 부르지 않는다(CI에서 내려받지 않도록).
