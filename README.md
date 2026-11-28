# voicetotext

무료·로컬 음성전사 서비스. 유료 API 키 없이 faster-whisper(기본) 또는 whisper.cpp(대체)로
돌며, 오디오·영상 파일을 올리면 전사 작업이 만들어지고 진행률과 함께 텍스트를 받는다.

## 요구 사항

- Python 3.11
- `ffmpeg` / `ffprobe` (형식 변환·길이 확인·구간 분할)

```bash
brew install ffmpeg          # macOS
python3.11 -m venv .venv
.venv/bin/pip install -e '.[whisper,dev]'
```

## 실행

```bash
.venv/bin/uvicorn voicetotext.main:app --host 127.0.0.1 --port 8000
```

```bash
curl -F "file=@meeting.wav" http://127.0.0.1:8000/jobs
curl http://127.0.0.1:8000/jobs/<id>
curl http://127.0.0.1:8000/jobs/<id>/transcript
```

## API

| 메서드 | 경로 | 설명 |
|---|---|---|
| `GET` | `/health` | 상태 확인 |
| `POST` | `/jobs` | 파일 업로드 → 작업 생성 (`202`) |
| `GET` | `/jobs/{id}` | 상태·진행률 조회 |
| `GET` | `/jobs/{id}/transcript` | 완료된 전사문 (`409`면 아직 진행 중/실패) |

작업 상태: `queued → running → done | failed`.

## 지원 형식

- 오디오: `mp3`, `wav`, `m4a`, `flac`, `ogg`, `webm`
- 영상: `mp4`, `mkv`, `mov`, `avi`, `m4v` — 오디오 트랙만 꺼내 전사
- 그 밖의 확장자는 `415`

## 설정 (환경변수)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `VT_ENGINE` | `faster-whisper` | `faster-whisper` 또는 `whisper.cpp` |
| `VT_MODEL_SIZE` | `tiny` | faster-whisper 모델 크기 |
| `VT_WHISPER_CPP_BIN` | `whisper-cli` | whisper.cpp 실행 파일 |
| `VT_WHISPER_CPP_MODEL` | (없음) | whisper.cpp 모델 경로 |
| `VT_CHUNK_SECONDS` | `300` | 구간 분할 길이(초) |
| `VT_MAX_UPLOAD_BYTES` | `2147483648` | 업로드 상한(2 GiB) |
| `VT_WORK_DIR` | `/tmp/voicetotext` | 작업 폴더 상위 경로 |

첫 전사 때 모델을 내려받는다(Hugging Face, 무료). 이후에는 로컬 캐시만 쓴다.

## 검증

```bash
.venv/bin/python -m pytest -q          # 단위·API 테스트 (가짜 엔진, 오디오 합성)
```

실제 엔진 검증은 `docs/verification-issue-4.md`에 결과를 남겼다.

## 범위

이 단계는 파일 전사만 다룬다. 실시간 마이크(#5), 화자 분리(#6), 단어 타임스탬프(#7),
내보내기(#11)는 후속 이슈다.
