# Issue #4 검증 기록 — 파일 업로드 전사

- 검증 시각: 2026-11-28
- 환경: macOS arm64, Python 3.11.15, ffmpeg(Homebrew), faster-whisper 1.2.1, 모델 `tiny`(CPU)
- 명령: 프로젝트 루트에서 `.venv/bin/python` 으로 실행

## 단위·API 테스트

```
$ .venv/bin/python -m pytest -q
18 passed in 0.87s
```

`tests/test_api.py`(API 흐름), `tests/test_jobs.py`(구간 처리·실패 경로), `tests/test_media.py`(형식·구간 계산)를 포함한다.
가짜 엔진으로 돌므로 네트워크·모델 다운로드 없이 실행된다.

## AC-1 — 1분 이내 파일 업로드 시 queued→running→done

실제 faster-whisper 엔진(`build_engine`)으로 3초 wav를 처리:

```
engine: faster-whisper
state: done progress: 100 duration: 3.0 err: (없음)
```

상태 전이는 `JobStore.update`가 `running`(진행률 0) → 구간 완료마다 진행률 갱신 → `done`(100)으로 기록한다.
`tests/test_api.py::test_upload_wav_transitions_queued_running_done`이 생성 직후 상태가
`queued`/`running`이고 최종이 `done`·`progress=100`임을 확인한다.

## AC-2 — 지원 6형식 성공, 미지원 415

실제 엔진으로 2초 합성 오디오를 형식별로 업로드:

```
('wav',  202, 'done', 100)
('mp3',  202, 'done', 100)
('m4a',  202, 'done', 100)
('flac', 202, 'done', 100)
('ogg',  202, 'done', 100)
('webm', 202, 'done', 100)
('txt',  415, '-',    '-')
```

## AC-3 — 30분 파일 구간 분할, 진행률 100

1800초(30분) wav, `chunk_seconds=300` (6구간):

```
duration 1800.0 chunks [(0.0,300.0),(300.0,300.0),(600.0,300.0),(900.0,300.0),(1200.0,300.0),(1500.0,300.0)]
state done progress 100 duration 1800.0 elapsed 6.1
progress samples [0, 15, 31, 47, 63, 79] ... [47, 63, 79]
```

진행률이 구간마다 갱신되고 마지막에 100이 된다. 합성 사인파에는 말이 없어 전사문 길이는 0이다
(전사문 길이 > 0 조건은 실제 발화 오디오에서만 성립하며, 파이프라인 자체는 `tests/test_jobs.py`에서
가짜 엔진이 구간마다 텍스트를 붙여 확인한다).

## AC-4 — 유료 API 키 없이 동작

위 세 검증 모두 환경변수에 어떤 API 키도 두지 않고 실행했다. 엔진은 Hugging Face의 공개 모델
(`tiny`)만 내려받아 로컬에서 돌고, 전사 요청은 외부 과금 서비스로 나가지 않는다.
