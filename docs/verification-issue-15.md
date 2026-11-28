# Issue #15 검증 기록 — 엔진·장치 선택과 로컬 처리

- 검증 시각: 2026-11-28
- 환경: macOS arm64(Apple M 계열), Python 3.11.15, torch 2.15.0(mps 사용 가능), ffmpeg

## AC-1 엔진 3종 전사 성공 + 로그 기록

같은 한국어 샘플(`say`로 만든 "첫번째 발화입니다", 16k 모노 wav)을 엔진별로 전사했다.

| 엔진 | 설치 | device | 결과 |
|---|---|---|---|
| faster-whisper | pip `faster-whisper` | cpu | `첫번째 바로입니다.` |
| openai-whisper | pip `openai-whisper` | cpu | `첫번째 바로입니다.` |
| whisper.cpp | 소스 빌드 `whisper-cli` + `ggml-tiny.bin` | cpu | `And so my fellow Americans ...` (영어 샘플 `jfk.wav` 사용) |

로그(INFO, logger `voicetotext.engine`):
```
INFO voicetotext.engine engine selected
INFO voicetotext.engine engine loaded
```

## AC-2 auto 장치 감지

```
device= mps | reason= auto 감지 → metal (Apple arm64 (torch mps))
```
- 감지 순서: CUDA → Metal(torch mps) → CPU. 이 기계는 CUDA 없음, mps 있음 → `metal`.
- 쓸 수 없는 장치를 콕 집어 요청하면 CPU로 몰래 바꾸지 않고 `ValueError`로 거절한다.

## AC-3 등급 5개 디스크 사용량 표시

`GET /capabilities` 응답:
```
tiers= [('tiny','75.0 MB'), ('base','145.0 MB'), ('small','484.0 MB'),
        ('medium','1.5 GB'), ('large-v3','3.0 GB')]
```
- 이미 받아 둔 등급은 `cached=true`와 실제 캐시 크기를 함께 준다(`models.cached_size_mb`).

## AC-4 외부 네트워크 호출 0건

`socket.socket.connect`를 가로채 루프백 외 연결을 모두 막고 전사했다.

```
faster-whisper: text='첫번째 바로입니다.'  blocked_outbound= 0
openai-whisper: text='첫번째 바로입니다.'  blocked_outbound= 0
```
- 처음에는 faster-whisper가 모델 로딩 때 HuggingFace Hub로 4건 접속했다(허브 갱신 확인).
- 고침: 캐시에 모델이 있으면 `local_files_only=True`로 만들고, 없을 때만 내려받는다.
  `tests/test_offline.py`가 이 동작을 회귀 검사한다(캐시 없으면 skip).

## 테스트

```
39 passed, 2 warnings in 1.82s
```
- `tests/test_devices.py`: 장치 감지·auto 선택·거절, 등급 5개와 크기 표시, 엔진 선택·대체 로그
- `tests/test_offline.py`: 캐시된 모델로 전사할 때 외부 연결 0건
