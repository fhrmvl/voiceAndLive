# 음성전사 사용 안내서

처음 쓰는 사람을 위한 문서입니다. 설치부터 첫 전사, 기능별 사용법, 막혔을 때 확인할 것까지
순서대로 적었습니다. 전체 API 레퍼런스는 [README](../README.md)에 있습니다.

- 30분이면 첫 전사까지 갑니다.
- 돈이 드는 것은 하나도 없습니다(유료 API 키 없음).
- 오디오는 이 컴퓨터 밖으로 나가지 않습니다.

---

## 1. 무엇을 할 수 있나

오디오·영상 파일을 올리면 **글자로 받아 적고**, 그 결과로 이런 것들을 합니다.

| 하고 싶은 것 | 하는 방법 | 준비물 |
|---|---|---|
| 회의 녹음 파일을 글로 | 첫 화면에서 파일 올리기 | 없음 |
| 마이크에 대고 말하면 바로 글로 | `/stream` (WebSocket) | 없음 |
| 영상 파일에서 소리만 뽑아 글로 | mp4·mkv·mov 등도 올리면 됨 | 없음 |
| 누가 말했는지 구분 | 화자 수를 넣거나 자동 추정 | 없음 |
| 일본어·중국어·영어도 | 언어를 고르거나 자동 검출 | 없음 |
| 자막 파일로 내려받기 | SRT·VTT·TXT·JSON | 없음 |
| 다른 언어로 번역 | `POST /jobs/{id}/translate` | `pip install -e '.[translate]'` (첫 실행에 모델 내려받음) |
| 잘못 받아쓴 문장 고치기 | 브라우저 편집기 | 없음 |
| 지난 전사 찾기 | 보관함 검색 | 없음 |
| 회의 내용 요약·할 일 뽑기 | `POST /jobs/{id}/summarize` | Ollama + 소형 모델(무료) |
| 기록에 말로 묻고 답 받기 | `POST /jobs/{id}/ask` (근거 문장 함께) | Ollama + 소형 모델(무료) |
| Obsidian·Notion으로 보내기 | 노트 내보내기 | 없음 |
| 동료에게 읽기 전용 링크로 보내기 | 공유 링크 | 없음 |

---

## 2. 준비물

| 필요한 것 | 확인 명령 | 없으면 |
|---|---|---|
| Python 3.11 이상 | `python3.11 --version` | `brew install python@3.11` |
| ffmpeg / ffprobe | `ffmpeg -version` | `brew install ffmpeg` |
| 디스크 여유 | `df -h .` | 모델·결과물 공간 (수 GB) |

ffmpeg은 **꼭 필요합니다**. 형식 변환·길이 확인·구간 나누기를 모두 ffmpeg으로 합니다.
없으면 전사가 시작조차 되지 않습니다.

---

## 3. 설치

작업 폴더에서 아래를 그대로 실행합니다.

```bash
cd /Users/kyeongdae/voicetotext/voicetotext

python3.11 -m venv .venv
.venv/bin/pip install -e '.[whisper,vad,diarize,dev]'
```

- `whisper` — faster-whisper 엔진(기본)
- `vad` — 무음 구간을 찾는 Silero VAD(torch를 함께 받습니다)
- `diarize` — 화자 구분용 speechbrain(ECAPA 임베딩). **이걸 빼면 화자 구분이 안 됩니다**
- `dev` — 테스트 도구

처음 설치는 몇 분 걸립니다(torch가 큽니다). 번역까지 쓸 사람은 `translate`를 더합니다.

```bash
.venv/bin/pip install -e '.[whisper,vad,diarize,dev,translate]'
```

## 4. 서버 켜기

```bash
.venv/bin/uvicorn voicetotext.main:app --host 127.0.0.1 --port 8000
```

`127.0.0.1`은 **이 컴퓨터에서만** 접속을 받는다는 뜻입니다. 같은 사무실의 다른 기기에서도 쓰려면
`--host 0.0.0.0`으로 바꾸되, 인증이 없다는 점을 먼저 생각하세요(아래 10장).

켜졌는지 확인:

```bash
curl http://127.0.0.1:8000/health
```

**첫 전사 때 모델을 내려받습니다**(Hugging Face, 무료). 기본은 `small`이라 500MB 안팎이고,
받는 동안 조금 기다립니다. 쓰는 동안에는 서버를 켜 둡니다(터미널 창 하나를 그대로 둡니다).

---

## 5. 첫 전사 (브라우저)

1. 브라우저에서 <http://127.0.0.1:8000> 을 엽니다.
2. **파일**에서 오디오나 영상을 고릅니다.
3. **언어**는 모르면 `자동 검출`로 둡니다.
4. **화자 수**는 모르면 비워 둡니다(자동 추정).
5. `전사 시작`을 누르면 진행률 막대가 움직입니다.
6. 끝나면 `편집 화면 열기 →`가 나옵니다. 누르면 파형과 문장이 보입니다.

터미널에서 하려면:

```bash
curl -F "file=@meeting.wav" http://127.0.0.1:8000/jobs
curl http://127.0.0.1:8000/jobs/<id>              # state가 done이 될 때까지
curl http://127.0.0.1:8000/jobs/<id>/transcript   # 전사문
```

작업 상태는 `queued → running → done` 또는 `failed`입니다.

---

## 6. 화면 세 개

### 첫 화면 `/` — 올리기

파일·언어·화자 수를 정하고 올립니다. 진행률이 끝나면 편집기로 가는 링크가 나옵니다.
아래쪽 `보관함에서 지난 전사 찾기 →`로 지난 기록을 봅니다.

### 편집기 `/editor/<id>` — 고치기

전사는 100% 맞지 않습니다. 여기서 고치는 것이 정상 사용법입니다.

- **파형·문장·재생선이 같은 시간축**에 있습니다. 문장의 시각을 누르면 그 지점부터 재생됩니다.
- 문장을 클릭해 그 자리에서 고치면 **0.7초 뒤 자동 저장**됩니다(따로 저장 버튼 없음).
- `나누기` — 재생 위치에서 문장을 둘로 가릅니다. 먼저 원하는 곳까지 재생한 뒤 누릅니다.
- `합치기`·`삭제` — 문장 옆 버튼.
- `되돌리기` / `다시하기` — `Ctrl+Z` / `Ctrl+Shift+Z` (macOS는 `⌘Z` / `⌘⇧Z`).
- 새로고침하거나 서버를 껐다 켜도 편집본은 남습니다. 내보내기(자막·노트)도 **고친 문장**을
  씁니다. 번역은 전사 원문을 기준으로 하므로, 문장을 고친 뒤라면 번역을 다시 하세요.

### 보관함 `/library` — 찾기

- 최신순 목록. 누르면 편집기로 갑니다.
- 검색창에 말을 넣으면 **문장 단위**로 찾아 주고, 몇 번째 기록의 몇 초인지 알려 줍니다.
- 결과를 누르면 편집기가 **그 시각부터 재생**하며 열립니다.
- 한국어는 조사가 붙어도 찾습니다(`예산`으로 `예산은`, `예산을`이 검색됨).
- 휴지통(삭제)은 목록과 검색 어디에서도 사라집니다.

---

## 7. 기능별 사용법

### 화자 구분 (누가 말했나)

기본으로 켜져 있습니다(단, 설치할 때 `diarize`를 넣었어야 — 위 3장). 화자 수를 모르면
비워 두세요 — 발화 구간의 목소리 특징을 모아 군집화해 스스로 추정합니다.

```bash
curl -F "file=@meeting.wav" -F "num_speakers=2" http://127.0.0.1:8000/jobs
```

`화자1`, `화자2`로 나온 뒤 실제 이름을 붙일 수 있습니다.

```bash
curl -X PATCH -H "Content-Type: application/json" \
  -d '{"labels": {"화자1": "김민수", "화자2": "박서연"}}' \
  http://127.0.0.1:8000/jobs/<id>/speakers
```

붙인 이름은 이후 전사문·내보내기·번역에 모두 반영됩니다. **유료 토큰은 필요 없습니다**
(기본 경로가 토큰 없이 도는 ECAPA 임베딩입니다).

### 자막·텍스트로 내려받기

```bash
curl -OJ http://127.0.0.1:8000/jobs/<id>/export/srt    # 자막
curl -OJ http://127.0.0.1:8000/jobs/<id>/export/vtt    # 웹 자막
curl -OJ http://127.0.0.1:8000/jobs/<id>/export/txt    # 읽기용
curl -OJ http://127.0.0.1:8000/jobs/<id>/export/json   # 단어 시각까지
```

### 번역

```bash
curl -X POST http://127.0.0.1:8000/jobs/<id>/translate \
  -H 'content-type: application/json' -d '{"target": "en"}'
```

원문과 번역문이 **문장마다 나란히** 나오고, 타임스탬프는 원문 그대로입니다.
지원 언어는 한국어·영어·일본어·중국어입니다.

### 요약·할 일 뽑기

요약은 로컬 소형 모델을 씁니다. 준비는 한 번만:

```bash
brew install ollama
ollama serve                    # 켜 두기(다른 터미널)
ollama pull qwen2.5:1.5b-instruct   # 약 1GB, 무료
```

그다음:

```bash
curl -X POST http://127.0.0.1:8000/jobs/<id>/summarize
```

돌아오는 것: `summary`(5문장 이내), `topics`, `decisions`, `todos`(근거 문장·시각 포함),
`sentiment`. 할 일의 근거는 모델이 아니라 **원문에서 직접** 골라 붙입니다.

- 60분 회의도 10초 안팎에 끝납니다(Apple Silicon 실측 기준).
- Ollama가 꺼져 있으면 `503`이 납니다. `ollama serve`를 켜 두세요.
- 요약 모델 주소는 **로컬만** 허용합니다. 외부 주소를 넣으면 거절합니다.

### 기록에 묻기 — "그때 예산 얼마로 정했지?"

요약은 회의 전체를 다섯 문장으로 줄이므로, 개별 질문에는 답하지 못합니다. 질문은 다릅니다 —
**전사문에서 관련 문장을 먼저 찾아** 그 문장만 모델에 주고 답을 받습니다.

```bash
# 기록 하나에 묻기
curl -X POST http://127.0.0.1:8000/jobs/<id>/ask \
  -H 'content-type: application/json' -d '{"question": "김 대리는 언제까지 뭘 해야 해?"}'

# 보관함 전체에 묻기(여러 기록에서 찾음)
curl -X POST http://127.0.0.1:8000/ask \
  -H 'content-type: application/json' -d '{"question": "예산 증액률은?"}'
```

돌아오는 것: `answer`(답), `evidence`(근거 문장 — 기록 id·몇 초·화자·문장),
`unsupported`(근거에서 확인되지 않는 숫자·이름), `status`(`answered`|`not_found`).

- **답과 근거를 함께** 줍니다. 답만 믿지 말고 `evidence`의 문장을 보세요 — 그 문장이
  회의에 실제로 있던 말입니다.
- **근거가 없으면 모델을 부르지 않습니다.** `status`가 `not_found`로 오고, 지어낸 답이 나오지
  않습니다. `notes`에 이유가 적힙니다.
- 답에 근거에 없는 숫자·이름이 섞이면 `unsupported`에 표시됩니다("3월 5일" 같은 것).
  `10%`·`10퍼센트`는 같은 값으로 봅니다.
- 준비는 요약과 같습니다(`ollama serve` + 모델). 안내서 9장의 `요약이 503`과 같은 이유입니다.
- 모델 주소는 **로컬만** 허용합니다. 외부 주소나 꺼진 모델이면 아무것도 내보내지 않고 `503`.

### Obsidian·Notion으로 보내기

```bash
curl http://127.0.0.1:8000/jobs/<id>/note -o 회의.md    # Obsidian용 Markdown
curl -X POST http://127.0.0.1:8000/jobs/<id>/integrations/folder
```

`VT_NOTE_DIR`(기본 `/tmp/voicetotext-data/notes`)를 Obsidian vault 안으로 지정하면
자동으로 노트가 쌓입니다. **같은 기록을 다시 내보내도 파일이 늘지 않습니다**(같은 이름 덮어쓰기).

노트 맨 위에 `title`·`date`·`speakers`·`tags`가 붙어 있어 Obsidian에서 골라보기가 됩니다.

### 동료에게 링크로 보내기

```bash
curl -X POST http://127.0.0.1:8000/recordings/<id>/share \
  -H 'content-type: application/json' -d '{"scope": "transcript"}'
```

돌아오는 `path`(예: `/shared/…`)를 `http://127.0.0.1:8000` 뒤에 붙여 열면 읽기만 되는 화면이
나옵니다. 수정·삭제는 **어떤 방법으로도** 되지 않습니다(POST·PUT·PATCH·DELETE 모두 `403`).

- 토큰 원문은 **만들 때 한 번만** 보입니다(서버는 해시만 저장). 잃어버리면 그 링크는 다시
  보여 줄 수 없으니, 같은 범위로 다시 요청하면 `existing: true`만 오고 새 링크는 만들어지지
  않습니다. 필요하면 범위를 바꿔 새로 만드세요.
- 범위: `transcript`(전사문만, 기본) · `segments`(+시각·화자) · `full`(+파일 이름·요약)

### 실시간 받아쓰기 (마이크)

브라우저에서 마이크를 쓰려면 `ws://127.0.0.1:8000/stream`에 16kHz 모노 PCM16을 보냅니다.
말하는 중에는 `interim`(부분 전사문), 잠깐 멈추면 `final`(확정)이 옵니다.
연결이 끊겨도 확정된 문장은 서버에 남고, 같은 `session_id`로 다시 붙으면 이어집니다.
다 보낸 뒤에는 글자 `stop`(또는 `close`)을 보내 남은 발화를 확정시키고 닫습니다.

- 전사가 도는 동안에도 서버는 다른 요청에 답합니다(전사를 별도 스레드에서 합니다).
- 오디오를 너무 빨리 보내 서버가 따라가지 못하면 `dropped`가 옵니다 — 그 구간의 글자는
  빠지므로, 마이크는 **실시간 속도로** 보내세요.
- 느린 기기에서 부분 전사가 밀리면 `VT_STREAM_MODEL_SIZE=base`로 스트리밍만 낮춥니다.

---

## 8. 정확도를 올리는 방법

| 상황 | 방법 |
|---|---|
| 그냥 부정확함 | `VT_MODEL_SIZE=medium`(기본은 `small`) — 느려지지만 정확해집니다 |
| 전문 용어를 못 알아들음 | `VT_LANGUAGE_HINTS="Zoom,Slack,GitHub"` |
| 영어 단어가 한글로 바뀜 | 위 힌트 (기본 `auto` 정책이 알아서 처리합니다) |
| 화자 구분이 엉킴 | `-F "num_speakers=2"`처럼 **사람 수를 직접** 넣기 |
| 시각이 어긋남 | 원본을 자르지 말고 통째로 올리기(구간 경계에서 흔들립니다) |
| 긴 파일이 느림 | `brew install whisper-cpp` 후 `VT_ENGINE=whisper.cpp` + `VT_WHISPER_CPP_MODEL=<모델 파일 경로>` |

```bash
VT_MODEL_SIZE=small .venv/bin/uvicorn voicetotext.main:app --port 8000
```

모델을 키우면 첫 실행 때 내려받는 양도 늘어납니다(`small` 약 500MB, `medium` 약 1.5GB).

---

## 9. 막혔을 때

| 증상 | 원인과 해결 |
|---|---|
| `415` | 지원하지 않는 확장자. mp3·wav·m4a·flac·ogg·webm·mp4·mkv·mov·avi·m4v만 됩니다 |
| `409` (전사문 요청) | 아직 전사 중입니다. `/jobs/{id}`의 `state`가 `done`인지 확인 |
| 전사가 `failed` | `/jobs/{id}`의 `error`를 보세요. 대개 ffmpeg 없음·손상된 파일 |
| 요약이 `503` | `ollama serve`가 꺼져 있거나 모델이 없습니다. `ollama list`로 확인 |
| 요약이 느림 | `VT_SUMMARIZE_MODEL`에 더 작은 모델을 지정하세요(기본값이 `qwen2.5:1.5b-instruct`) |
| 질문에 "찾지 못했습니다"만 옴 | 기록에 그 낱말이 없거나(정상 동작 — 지어내지 않습니다) 조사·어미가 다른 형태입니다. 기록 하나에 묻는 대신 `/ask`로 보관함 전체에 물어 보세요 |
| 질문이 `503` | 요약과 같은 이유입니다. `ollama serve`가 꺼졌거나 주소가 로컬이 아닙니다 |
| `413` | 파일이 상한(기본 2GB)을 넘었습니다. `VT_MAX_UPLOAD_BYTES`로 올리거나 나눠 올리세요 |
| `422` | `num_speakers`가 1~8 밖이거나, 언어 이름이 `ko`·`en`·`ja`·`zh`가 아닙니다 |
| `400` | 빈 파일입니다 |
| 번역이 `503` | 원문 언어를 몰라 거절한 경우입니다. `{"target": "en", "source": "ko"}`처럼 `source`를 주거나 `POST /jobs`에 `language=ko`를 주세요 |
| 번역이 `422` | 지원하지 않는 언어이거나 원문과 대상이 같습니다(`ko`·`en`·`ja`·`zh`만 됩니다) |
| 번역 첫 호출이 느림 | NLLB 모델(약 2.4GB)을 내려받는 중입니다. 한 번만 기다리면 됩니다 |
| 화자 구분이 라벨 없이 끝남 | `/jobs/{id}/transcript` 응답의 `diarization.error`에 사유가 있습니다. `diarize`를 안 깔았거나 첫 실행에 모델을 못 받은 경우입니다. 전사 자체는 살아 있습니다 |
| 편집기에서 소리가 안 남 | `/jobs/{id}/audio`가 200인지 확인. 결과 폴더를 지웠다면 다시 전사해야 합니다 |
| 검색이 안 걸림 | 색인이 음절 두 글자 단위라 **두 글자 이상**이 가장 정확합니다(한 글자는 훑기 방식이라 느리고 넓게 걸립니다). 조사가 붙은 말(`예산`→`예산은`)은 그대로 찾습니다 |

로그를 보고 싶으면 서버를 켠 터미널을 보세요. 오류는 대부분 그 창에 사유와 함께 찍힙니다.

---

## 10. 데이터가 어디에 쌓이나

| 무엇 | 어디 | 지워도 되나 |
|---|---|---|
| 업로드·변환 중 임시 파일 | `/tmp/voicetotext/` | 전사가 끝나면 자동 정리. 직접 지워도 됨 |
| 편집본·재생용 오디오·색인·노트 | `/tmp/voicetotext-data/` | 지우면 편집본과 보관함이 사라짐 |

`/tmp`는 재부팅하면 지워질 수 있습니다. 오래 보관할 전사라면 `VT_DATA_DIR`을 홈 폴더 쪽으로
바꿔 두세요.

```bash
VT_DATA_DIR="$HOME/voicetotext-data" .venv/bin/uvicorn voicetotext.main:app --port 8000
```

**인증이 없습니다.** 기본 실행(`127.0.0.1`)은 이 컴퓨터에서만 접속되므로 안전하지만,
`--host 0.0.0.0`으로 열면 같은 네트워크의 누구나 전사문을 보고 지울 수 있습니다.
그렇게 쓸 일이 있으면 앞단에 인증을 두세요.

---

## 11. "무료"가 뜻하는 것

이 서비스는 **유료 API를 부르지 않습니다**.

- 전사: faster-whisper(오픈소스, MIT) — 모델은 Hugging Face에서 한 번 받고 끝
- 화자 구분: speechbrain ECAPA(무료, 토큰 불필요)
- 번역: Meta NLLB-200(오픈 가중치, 무료)
- 요약: Ollama로 돌리는 오픈 가중치 모델(qwen2.5 등)
- 질문 답변: 같은 로컬 모델(요약 모델을 그대로 씁니다)
- 검색: SQLite FTS5(Python에 이미 들어 있음)

선택 기능 중 **pyannote 화자 구분**만 Hugging Face 무료 토큰과 약관 동의가 필요합니다.
토큰이 없으면 알아서 기본 경로로 내려가고, 전사는 정상적으로 끝납니다.

오디오와 전사문은 이 컴퓨터 안에서만 처리됩니다. 요약 모델 주소도 로컬만 받습니다.

---

## 12. 더 알아보기

| 문서 | 내용 |
|---|---|
| [README](../README.md) | 전체 API·환경변수 레퍼런스 |
| `docs/verification-issue-*.md` | 기능별 실제 검증 기록(어떤 문제를 어떻게 잡았는지) |
| `/capabilities` | 이 컴퓨터에서 쓸 수 있는 엔진·장치·모델 목록 |

```bash
curl http://127.0.0.1:8000/capabilities
```

테스트를 돌려 보려면:

```bash
.venv/bin/python -m pytest -q     # 가짜 엔진으로 도는 단위·API 테스트
```
