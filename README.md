# voicetotext

무료·로컬 음성전사 서비스. 유료 API 키 없이 faster-whisper(기본)·openai-whisper·whisper.cpp 중
하나로 돌며, 오디오·영상 파일을 올리면 전사 작업이 만들어지고 진행률과 함께 텍스트를 받는다.

**처음 쓰는 사람은 [사용 안내서](docs/guide.md)부터** 보세요(설치→첫 전사→기능별 사용법→문제해결).
이 문서는 API·환경변수 레퍼런스다.

## 한 문장으로

마이크·음성 파일을 이 컴퓨터 안에서 전사하고, 그 결과에 **말/글로 질문해** 근거를 붙여 답까지
주는 로컬 음성전사 도구. 오디오는 이 컴퓨터 밖으로 나가지 않는다.

## 주요 기능

| 기능 | 사용 방법 | 메모 |
|---|---|---|
| 파일 전사 | `POST /jobs` (업로드) | 진행률·분할·언어 지정, 결과 JSON·텍스트·SRT |
| 실시간 전사 | `WS /stream` | 침묵으로 발화 끊기, `final`/`interim` 프레임, 연결 끊겨도 이어줌 |
| 전사 기록 질문 | `POST /jobs/{id}/ask` | 근거 문장만 로컬 LLM에, 근거 없으면 `not_found` (#17) |
| **회의 중 실시간 질문** | `/stream` 에 `ask` | 토큰이 오자마자 스트리밍, 전사 계속됨 (#23) |
| 검색·보관함 | `POST /ask` · `GET /` | 보관함에서 전사문 검색 |
| 요약·할 일 | `POST /jobs/{id}/summarize` (전사 끝나면 자동으로도) | 로컬 LLM, 외부로 안 남 |
| 노트 연동·공유 | `POST /jobs/{id}/notes` · `share` | Markdown 노트로, 읽기 전용 공유 링크 |

모두 로컬 무료: faster-whisper(CPU/Metal) + Ollama 소형 모델. 유료 API·클라우드 전송 없음.

## 30초 시작

```bash
brew install ffmpeg                          # 한 번만
python3.11 -m venv .venv && .venv/bin/pip install -e '.[whisper,vad,dev]'
.venv/bin/uvicorn voicetotext.main:app --host 127.0.0.1 --port 8000
# 브라우저 http://127.0.0.1:8000/ → 파일을 올려 전사
# (질문·요약은 Ollama 가 필요: ollama serve + qwen2.5:7b)
```

웹 화면이 있으면(기본) 브라우저에서 전사·검색·질문까지 할 수 있습니다. API를 직접 쓸 때는
아래 레퍼런스를, 문제가 생기면 [안내서 9장](docs/guide.md)을 보세요.

## 요구 사항

- Python 3.11
- `ffmpeg` / `ffprobe` (형식 변환·길이 확인·구간 분할)

```bash
brew install ffmpeg          # macOS
python3.11 -m venv .venv
.venv/bin/pip install -e '.[whisper,vad,dev]'   # vad: Silero VAD(torch) — 없으면 에너지 VAD
```

## 실행

```bash
.venv/bin/uvicorn voicetotext.main:app --host 127.0.0.1 --port 8000
```

```bash
curl -F "file=@meeting.wav" http://127.0.0.1:8000/jobs
curl -F "file=@meeting.wav" -F "language=ko" http://127.0.0.1:8000/jobs   # 언어 지정
curl http://127.0.0.1:8000/jobs/<id>
curl http://127.0.0.1:8000/jobs/<id>/transcript
```

## API

| 메서드 | 경로 | 설명 |
|---|---|---|
| `GET` | `/health` | 상태 확인 |
| `GET` | `/capabilities` | 엔진·장치·모델 등급별 디스크 사용량·지원 언어 |
| `POST` | `/jobs` | 파일 업로드 → 작업 생성 (`202`). `language` 생략 시 자동 검출, `num_speakers`·`diarize`로 화자 구분 제어 |
| `GET` | `/jobs/{id}` | 상태·진행률 조회 |
| `GET` | `/jobs/{id}/transcript` | 완료된 전사문 + `words` 배열 (`409`면 아직 진행 중/실패) |
| `GET` | `/jobs/{id}/words` | 단어 타임스탬프만 (`[{word, start, end, confidence}]`) |
| `GET` | `/jobs/{id}/language` | 검출·지정 언어와 신뢰도 |
| `GET` | `/jobs/{id}/speakers` | 화자 목록과 표시 이름 |
| `PATCH` | `/jobs/{id}/speakers` | 화자 표시 이름 바꾸기 (`{"labels": {"화자1": "김민수"}}`) |
| `GET` | `/jobs/{id}/export/{fmt}` | 전사 결과 내려받기 — `srt`·`vtt`·`txt`·`json` |
| `POST` | `/jobs/{id}/translate` | 세그먼트 번역 (`{"target": "en"}`) |
| `GET` | `/jobs/{id}/translation/{lang}` | 이미 만든 번역 다시 보기 |
| `GET` | `/jobs/{id}/edit` | 편집 화면용 세그먼트·파형·오디오 URL |
| `POST` | `/jobs/{id}/edit` | 편집 한 단계 — `text`·`split`·`merge`·`delete`·`undo`·`redo` |
| `GET` | `/jobs/{id}/audio` | 재생용 오디오 (`Range` 지원) |
| `GET` | `/editor/{id}` | 브라우저 편집 화면 |
| `POST` | `/jobs/{id}/summarize` | 로컬 모델로 요약 (요약·주제·결정·할 일·감정) |
| `GET` | `/jobs/{id}/summary` | 이미 만든 요약 다시 보기 |
| `POST` | `/recordings/{id}/summarize` | 보관함 기록을 회의 정리로 요약 (이미 있으면 그대로) |
| `GET` | `/recordings/{id}/summary` | 보관함 기록의 회의 정리 다시 보기 |
| `POST` | `/jobs/{id}/ask` | 기록 하나에 자연어로 질문 (`{"question": "…"}`) — 답 + 근거 문장 |
| `POST` | `/ask` | 보관함 전체(또는 `recording`으로 지정한 기록)에 질문 |
| `GET` | `/recordings` | 보관함 — 전사 기록 목록(최신순) |
| `GET` | `/recordings/{id}` | 기록 하나의 메타정보 |
| `DELETE` | `/recordings/{id}` | 기록 삭제 (목록·검색에서도 사라짐) |
| `GET` | `/search` | 전사문 검색 (`?q=`) |
| `GET` | `/library` | 보관함·검색 화면 |
| `GET` | `/jobs/{id}/note` | Obsidian·Notion용 Markdown/JSON (`?fmt=md\|notion`, `?save=true`면 폴더에도 씀) |
| `POST` | `/jobs/{id}/integrations/{folder\|webhook}` | 동기화 실행 — 실패해도 사유만 기록 |
| `GET` | `/jobs/{id}/integrations` | 연동별 마지막 결과·실패 사유·시도 횟수 |
| `POST` | `/recordings/{id}/share` | 읽기 전용 공유 링크 생성 (`{"scope": "transcript"\| "segments"\| "full"}`) |
| `GET` | `/recordings/{id}/share` | 이 기록의 공유 링크 목록(토큰 원문은 생성 때만) |
| `DELETE` | `/recordings/{id}/share/{token}` | 공유 링크 회수 — 이후 404 |
| `GET` | `/shared/{token}` | 공유 화면(`?format=json`이면 JSON). 쓰기 메서드는 403 |
| `WS` | `/stream` | 마이크 오디오 실시간 전사 |
| `GET` | `/sessions/{id}/transcript` | 스트리밍 세션의 확정 전사문 |

작업 상태: `queued → running → done | failed`.

## 언어 (다국어·자동 검출)

`POST /jobs`의 `language`를 생략하면 첫 구간에서 엔진이 언어를 검출하고, 그 언어를 나머지 구간에
고정한다(긴 파일에서 구간마다 언어가 튀는 것을 막는다). `language`를 주면 검출을 건너뛴다.

```json
// GET /jobs/{id}/language
{
  "language": "ko", "language_name": "한국어",
  "detected_language": "ko", "confidence": 0.98,
  "confidence_threshold": 0.5, "low_confidence": false,
  "detected": true, "skipped": false, "supported": true
}
```

- 지원 코드: `ko`·`en`·`ja`·`zh`(지역 표기 `ko-KR`·`en_US`도 받는다). 그 밖의 언어는 `400`.
- `confidence`가 임계값보다 낮으면 `low_confidence`가 참이다(`VT_LANGUAGE_THRESHOLD`).

### 코드 스위칭 표기 유지

Whisper는 한국어 문장 속 영어 단어를 한글 음차로 바꾸는 일이 잦다(`zoom` → `중`). 어휘 힌트
(`hotwords`)를 넣으면 원 표기가 살아나지만, **기본값은 꺼져 있다**. 실사용에서 기본 힌트 목록이
통째로 전사문에 새어 나왔다 — 21분 통화에서 `Microsoft Teams` 308회, `Google Meet` 293회.
같은 구간을 힌트 없이 돌리면 0회이고 고유 단어 비율도 올랐다(0.65 → 0.72).

영어 제품명이 실제로 자주 나오는 회의라면 직접 켠다.

| `VT_HINT_POLICY` | 동작 |
|---|---|
| `off`(기본값 — 힌트 목록이 비어 있으면 자동으로 끔) | 힌트 사용 안 함 |
| `auto` | 힌트 사용, 결과가 힌트로 뒤덮이면 힌트 없이 한 번 더 돌려 나은 쪽 |
| `always` | 항상 힌트 사용 |

힌트 목록은 `VT_LANGUAGE_HINTS="Zoom,Slack,GitHub"`로 준다(`,` 구분, `none`·`-`면 끔).
여러 단어로 된 힌트(`Microsoft Teams`)도 한 덩어리로 센다 — 예전에는 낱말 단위로만 비교해
힌트가 문장을 뒤덮어도 알아채지 못했다.

## 반복 환각 되살리기

작은 모델은 조용하거나 잡음이 많은 구간에서 **같은 말을 수백 번** 되풀이한다. 실제로 21분 통화의
186개 세그먼트 중 42개(22%)가 `"Cloud Cloud Cloud …"`(445회), `"Microsoft Teams, …"`(308회)였다.

세 겹으로 막는다.

1. **디코딩** — `beam_size`(기본 5, 예전 1)와 `condition_on_previous_text=False`(예전 `True`).
   앞 구간 문맥이 반복을 다음 구간으로 번지게 하던 것을 끊는다.
2. **구간 재시도** — 전사 결과가 반복 혈상이면 힌트 없이 엄한 임계값(`compression_ratio`
   `no_speech`)으로 한 번 더 돌려 나은 쪽을 쓴다(`VT_REPEAT_RETRY_RATIO`, `0`이면 끔).
3. **문장 정리** — 그래도 남은 고리는 `clean_repeats`가 하나로 접는다(문장을 새로 쓰지 않는다).

실측(같은 300초 구간): 고유 단어 비율 0.65 → 0.72, 힌트 누수 0회.

## 낱말을 틀리게 듣는 문제 (모델 등급)

반복을 막아도 작은 모델은 **낱말을 틀린다.** 실제로 21분 통화에서

```
tiny  : "잠시 먹었냐? 네, 먹었죠?"        ← 틀림
base  : 프롬프트를 주어야 "점심 먹었냐?"
small : 프롬프트 없이 "점심 먹었냐?"       ← 기본값으로 채택
```

같은 8.5초 구간을 세 모델로 돌려 확인했다. 그래서 **기본 모델을 `small`로 올렸다**.
속도는 60초 오디오에 5.7초(21분 → 약 2분)로 실사용에 충분하다.

- `VT_MODEL_SIZE`: `small`(기본)·`base`·`tiny`(빠르지만 낱말을 틀린다)·`medium`·`large-v3`
- `VT_WHISPER_PROMPT`: 한국어 담화 표지(`네, 여보세요? 그러니까요.` 등)를 `initial_prompt`로 준다.
  21분 통화 60초 비교에서 **새어나오는 문장 0건**이었고 문장이 매끈해졌다. `tiny`·`base`에서
  도움이 되고 `small`은 프롬프트 없이도 같은 결과다. 끄려면 `VT_WHISPER_PROMPT=none`.
- `VT_WHISPER_VAD`: 무음 구간을 걷어낸다(기본 켬). 무음에서 지어내는 출력을 줄인다.

> 정확도가 부족하면 `medium`을 권한다. `small`도 "경민터트" 같은 고유명사는 여전히 틀린다 —
> 이름·제품명은 편집기에서 고치거나 `VT_LANGUAGE_HINTS`로 보강한다.

| 변수 | 기본값 | 설명 |
|---|---|---|
| `VT_BEAM_SIZE` | `5` | 탐색 폭(1이면 빠르지만 반복에 취약) |
| `VT_CONDITION_ON_PREVIOUS_TEXT` | `0` | 앞 구간 문맥을 이어받지 않는다 |
| `VT_COMPRESSION_RATIO_THRESHOLD` | `2.4` | 이보다 압축률이 나쁘면 반복으로 본다 |
| `VT_NO_SPEECH_THRESHOLD` | `0.6` | 이보다 무음 가능성이 높으면 건너뛴다 |
| `VT_REPEAT_RETRY_RATIO` | `0.5` | 반복 혈상 판정 기준(고유율), `0`이면 재시도 끔 |
| `VT_STRIP_REPEATS` | `1` | 문장 정리 단계를 쓸지 |

## 화자 구분

`diarize`(기본 `true`)면 전사가 끝난 뒤 화자를 나눠 문장마다 라벨을 붙인다.

```bash
curl -F "file=@meeting.wav" -F "num_speakers=2" http://127.0.0.1:8000/jobs
curl http://127.0.0.1:8000/jobs/<id>/transcript     # segments[].speaker, text는 "화자1: …" 형태
curl http://127.0.0.1:8000/jobs/<id>/speakers
curl -X PATCH -H "Content-Type: application/json" \
     -d '{"labels": {"화자1": "김민수", "화자2": "박서연"}}' \
     http://127.0.0.1:8000/jobs/<id>/speakers
```

- 기본 경로(`VT_DIARIZATION=embedding`)는 **토큰 없이** 돈다: 발화 구간을 나눠 화자 임베딩
  (speechbrain ECAPA, Apache-2.0)을 뽑고 군집화한다. 화자 수를 주지 않으면 실루엣 점수로 추정한다.
- `pyannote` 경로는 품질이 좋지만 모델 가중치가 Hugging Face 게이트라 **무료 토큰과 약관 동의**가
  필요하다. `VT_HF_TOKEN`이 없으면 실패하지 않고 기본 경로로 내려가며 사유를 `diarization.note`에 남긴다.
- 화자 라벨은 등장 순서대로 `화자1`, `화자2`… 이고, `PATCH`로 붙인 이름은 이후 조회에 그대로 쓰인다.
- 화자 분리가 실패해도 전사는 살린다 — 라벨 없이 끝내고 사유만 남긴다.

## 내보내기 (SRT·WebVTT·TXT·JSON)

`GET /jobs/{id}/export/{fmt}`로 전사 결과를 파일로 받는다. 네 형식 모두 화자 라벨을 쓰고,
라벨을 바꾼 뒤 받으면 바뀐 이름이 나온다.

```bash
curl -OJ http://127.0.0.1:8000/jobs/<id>/export/srt
```

| `fmt` | Content-Type | 내용 |
|---|---|---|
| `srt` | `application/x-subrip` | `HH:MM:SS,mmm` 타임코드, 화자 라벨 접두(`화자1: …`) |
| `vtt` | `text/vtt; charset=utf-8` | `WEBVTT` 헤더, `HH:MM:SS.mmm`(쉼표 아님) |
| `txt` | `text/plain; charset=utf-8` | 화자별 문단, 타임코드 없음 |
| `json` | `application/json` | `segments`·`words`·`speakers`·`language` 포함 |

- 같은 작업·같은 형식은 **같은 바이트**를 준다(내려받은 파일을 그대로 비교할 수 있다).
  `X-Content-SHA256` 헤더로 확인할 수 있다.
- 지원하지 않는 형식은 `415`, 아직 진행 중이면 `409`.
- 시각은 반올림해 3자리까지 쓴다(59.999초 → `00:00:59,999`). 세그먼트가 비었는데 전사문이
  있으면 전사문으로 대체 세그먼트를 만들어 빈 파일을 내보내지 않는다.

## 번역

전사 결과를 다른 언어로 번역해 **세그먼트마다 원문과 번역문을 나란히** 준다. 타임스탬프는
원문 그대로라 자막·편집 기능과 바로 이어진다.

```bash
curl -X POST http://127.0.0.1:8000/jobs/<id>/translate \
  -H 'content-type: application/json' -d '{"target": "en"}'
```

```json
{
  "id": "…", "source_language": "ko", "target_language": "en", "translator": "nllb",
  "segments": [
    {"start": 0.03, "end": 2.14, "text": "안녕하세요…", "translated_text": "Hello…", "speaker_name": "민수"}
  ]
}
```

- `source`를 비우면 전사에서 검출한 언어를 쓴다. 원문 언어를 모르면 `503`으로 거절한다
  (엉뚱한 언어로 번역해 결과를 망치지 않는다).
- 지원 언어는 전사와 같은 **ko·en·ja·zh**다. 그 밖의 언어는 `422`.
- `GET /jobs/{id}/translation/{lang}`으로 이미 만든 번역을 다시 받는다(없으면 `404`).

### 번역기 두 가지 (둘 다 무료)

| `VT_TRANSLATOR` | 방식 | 준비 |
|---|---|---|
| `nllb`(기본) | Meta NLLB-200 `distilled-600M`을 로컬에서 실행 | `pip install -e '.[translate]'`, 첫 실행 때 모델 내려받기 |
| `libretranslate` | 직접 띄운 LibreTranslate에 HTTP로 요청 | `docker run -p 5000:5000 libretranslate/libretranslate --load-only ko,en` |

- 설정만 바꾸면 교체된다(`VT_TRANSLATOR`, `VT_TRANSLATE_MODEL`, `VT_TRANSLATE_URL`).
- `VT_TRANSLATE_OFFLINE=1`이면 모델을 로컬 캐시에서만 읽는다. transformers가 `.bin` 가중치를
  읽을 때 safetensors 변환 PR을 만들려고 백그라운드로 HF에 붙는 것을 함께 막는다
  (`DISABLE_SAFETENSORS_CONVERSION`) — 이걸 빠뜨리면 "외부 연결 0건"이 깨진다.
- 같은 언어를 원문·대상으로 주면 모델을 돌리지 않고 `409`로 알린다.
- 상세 검증: `docs/verification-issue-9.md`.

## 편집기

브라우저에서 파형을 보면서 문장을 고친다. `http://127.0.0.1:8000/editor/<id>` (첫 화면 `/`에서도 들어간다).

- 파형·문장 구간·재생선이 **같은 시간축**에 놓인다. 문장 시각을 누르면 그 지점부터 재생된다
  (키보드 `Tab` + `Enter`도 된다).
- 문장은 그 자리에서 고치면 자동 저장된다(0.6초 뒤). `나누기`는 재생 위치에서, `합치기`·`삭제`는
  문장 옆 버튼으로 한다.
- `되돌리기`·`다시하기`(`Ctrl+Z` / `Ctrl+Shift+Z`)가 동작한다.
- 저장된 편집본은 새로고침·서버 재시작 뒤에도 남고, 내보내기·번역도 **편집한 문장**을 쓴다.

```bash
curl http://127.0.0.1:8000/jobs/<id>/edit          # 세그먼트·파형·can_undo
curl -X POST http://127.0.0.1:8000/jobs/<id>/edit -H 'content-type: application/json' \
  -d '{"operation": "text", "index": 0, "text": "고친 문장"}'
```

| `operation` | 본문 |
|---|---|
| `text` | `index`, `text` |
| `split` | `index`, `at`(초). 재생 위치를 넘기지 않으면 `422` |
| `merge` | `index` — 다음 문장과 합친다 |
| `delete` | `index` |
| `undo` / `redo` | 없음 |

편집 결과와 재생용 오디오는 작업 폴더와 별개인 `VT_DATA_DIR/<job_id>/`에 둔다(작업 폴더는
전사가 끝나면 지워진다). 상세 검증: `docs/verification-issue-10.md`.

## 보관함과 검색

전사 기록을 모아 두고 문구로 찾는다. 화면은 `/library`(첫 화면 `/`에서도 들어간다).

```bash
curl 'http://127.0.0.1:8000/recordings?limit=20'      # 최신순 목록
curl 'http://127.0.0.1:8000/search?q=예산'             # 전문 검색
curl -X DELETE http://127.0.0.1:8000/recordings/<id>   # 삭제
```

- 색인은 SQLite **FTS5**다. 따로 띄울 서버가 없다.
- 한국어는 **음절 bigram**으로 토큰화한다. 형태소 분석기 없이도 조사가 붙은 형태를 찾는다
  (`예산` → `예산은`, `예산을`).
- 검색 결과는 문장 단위로 나오고, 어느 기록의 **몇 초**인지 함께 준다. 화면에서 결과를 누르면
  편집기가 그 시각부터 재생한다(`/editor/<id>?t=12.5`).
- 편집한 문장은 저장할 때 색인도 같이 갱신한다(고친 문장으로 찾힌다).
- 기록 100건에서 검색 300ms 이내.
- 상세 검증: `docs/verification-issue-12.md`.

## 요약

전사문을 **로컬 소형 언어모델**로 요약한다. 유료 API를 부르지 않는다.

```bash
curl -X POST http://127.0.0.1:8000/jobs/<id>/summarize
curl http://127.0.0.1:8000/jobs/<id>/summary     # 이미 만든 요약

### 전사가 끝나면 자동으로

업로드에 `auto_summary=1`을 붙이면 **전사가 끝나는 순간** 정리를 만든다 —
요약 버튼을 안 눌러도 `summary.json`이 생긴다(웹 화면의 "전사가 끝나면 회의 정리 자동으로"
확인란). 모델이 안 뜨거나 실패해도 전사 결과는 `done`이고, 사유는 작업의
`summary_error`로 남는다.

보관함의 기록도 정리할 수 있다:

curl -X POST http://127.0.0.1:8000/recordings/<id>/summarize   # 만든 적이 없으면 모델로

curl http://127.0.0.1:8000/recordings/<id>/summary             # 만든 정리를 다시 보기

이미 만든 정리가 있으면 모델을 다시 부르지 않고 그대로 돌려준다(모델 호출 0회).
```

```json
{
  "summary": "예산을 10퍼센트 증액하기로 결정하고, 보고서는 다음 주 금요일까지 제출합니다.",
  "topics": ["예산", "보고서", "백업"],
  "decisions": ["예산 10퍼센트 증액 결정"],
  "todos": [
    {"text": "보고서 제출", "evidence": "김 대리님이 다음 주 금요일까지 보고서를 제출해 주세요.",
     "start": 62.5, "speaker": "화자1", "speaker_name": "박 팀장"}
  ],
  "sentiment": "긍정적",
  "model": "qwen2.5:7b", "backend": "ollama",
  "chunks": 1, "budget_seconds": 3600.0, "within_budget": true,
  "notes": []
}
```

### 준비 (둘 다 무료·오픈 가중치)

| `VT_SUMMARIZER` | 방식 | 준비 |
|---|---|---|
| `ollama`(기본) | Ollama 로컬 서버(`127.0.0.1:11434`) | `brew install ollama && ollama pull qwen2.5:7b` |
| `llamacpp` | llama.cpp 서버(`127.0.0.1:8080`, OpenAI 호환) | `llama-server -m <모델.gguf> --port 8080` |
| `none` | 끔 — 요약 API가 `503` | — |

- 주소는 **로컬만** 받는다. 외부 주소를 주면 `SummaryError`로 거절한다(요약문이 밖으로 나가지 않는다).
- 모델 응답은 `format: json`으로 강제한다. 이게 없으면 작은 모델이 지시문을 값으로 베낀다.

### 동작 방식

- 전사문이 길면 `VT_SUMMARIZE_CHUNK_CHARS`(기본 2,500자)로 나눠 요약하고 **코드로 합친다**.
  합치기를 모델에 맡기면 형식을 잃기 쉬웠다.
- 작은 모델이 긴 입력에서 스키마를 잃으면 **구간을 반으로 나눠 다시 묻는다**(최대 3단계).
- 요약문의 고유명사·숫자는 원문에 있는 것만 남긴다. 없는 것은 문장째로 뺀다.
  `10%`·`10 %`·`10퍼센트`는 같은 숫자로 본다(ASR 표기 차이).
- 할 일의 **근거는 모델이 아니라 코드가** 원문 세그먼트에서 고른다. 근거를 못 찾으면 숨기지 않고
  `evidence: null`과 사유를 남긴다.
- 처리가 전사 길이의 2배를 넘었는지 `within_budget`으로 알려 준다.
- 상세 검증: `docs/verification-issue-13.md`.

## 질문 — 전사 기록에 묻기

요약은 회의 전체를 5문장으로 줄이지만, "예산은 얼마로 정했지?" 같은 개별 질문에는 답하지
못한다. 검색은 문장을 찾아 주지만 그 문장을 읽고 판단하는 일은 사람 몫이었다. 질문 API는
**검색으로 근거를 먼저 고른 뒤 그 근거만** 로컬 소형 모델에 준다(전사문 전체를 넣지 않는다).

```bash
curl -X POST http://127.0.0.1:8000/jobs/<id>/ask \
  -H 'content-type: application/json' -d '{"question": "김 대리는 언제까지 뭘 해야 해?"}'
curl -X POST http://127.0.0.1:8000/ask \
  -H 'content-type: application/json' -d '{"question": "예산 증액률은?"}'   # 보관함 전체
```

```json
{
  "question": "김 대리는 언제까지 뭘 해야 해?",
  "answer": "김 대리는 다음 주 금요일까지 보고서를 제출해 주세요.",
  "status": "answered",
  "evidence": [
    {"recording_id": "550911d4…", "filename": "예산회의.wav", "index": 4,
     "start": 31.5, "end": 38.0, "speaker": "화자1", "speaker_name": "박 팀장",
     "text": "김 대리님이 다음 주 금요일까지 보고서를 제출해 주세요.", "highlights": []}
  ],
  "unsupported": [],
  "model": "qwen2.5:7b", "backend": "ollama", "model_called": true,
  "notes": []
}
```

- **검색이 먼저다.** 질문에서 핵심 낱말을 뽑아 #12 색인으로 근거 세그먼트를 고른다. 한국어는
  조사·어미를 떼고 앞 두 음절을 찾으므로 `예산은`으로 질문해도 `예산을`·`예산`을 찾는다.
- **근거가 없으면 모델을 부르지 않는다.** `status: "not_found"`, `model_called: false`,
  `evidence: []`로 답한다. 부르면 그럴듯한 추측이 나오고, 사용자는 그것이 회의에 없던 말인지
  알 수 없다.
- **근거 밖 내용 표시.** 답에 나온 숫자·영문 이름·인용부호 안의 말이 근거 문장에 없으면
  `unsupported`에 넣고 `notes`로 알린다. #13의 인용 검사를 그대로 쓴다(`10%`·`10퍼센트`는 같은 값).
- 모델이 스스로 "근거에서 찾지 못했습니다"라고 답하면 `status`가 `not_found`로 내려간다 —
  근거는 있었지만 답은 없었다는 뜻이다(`model_called: true`).
- `evidence`의 시각·화자는 **편집한 문장**(#10) 기준이다. 기록 id를 주면 그 기록의 편집본에서,
  `/ask`는 색인에서 고른다.
- 답변 모델은 요약과 같은 로컬 경로다(`VT_SUMMARIZER`). `VT_ASK_MODEL`로 모델만 바꿀 수 있다.
  모델이 꺼져 있거나 주소가 로컬이 아니면 **아무것도 보내지 않고** `503` — 사유를 함께 준다.
  `not_found`(근거 없음)는 모델 서버가 꺼져 있어도 같은 응답이다.
- `limit`(기본 `VT_ASK_EVIDENCE_LIMIT`=5, 최대 12)으로 근거 문장 수를 바꾼다.
- 상세 검증: `docs/verification-issue-17.md`.

### 회의 중 묻기 (실시간 세션)

#17은 **끝난 기록**에 답한다. `/stream` 세션이 진행 중인 동안에도 같은 방식으로 답한다 —
마이크를 켜둔 채 `ask` 메시지를 보내면 **토큰이 도착하는 대로** `answer_delta`로 돌아온다.

```js
ws.send(JSON.stringify({ type: "ask", question: "아까 예산 얼마로 정했지?" }));
// answer_evidence (근거, 모델 호출 전에) → answer_delta (토큰) → answer_done (최종)
```

- 근거는 **세션이 확정한 세그먼트**에서 골라 준다(세션은 색인에 아직 안 들어감) — 말하는
  중인 부분 전사는 근거로 안 들어간다. 근거가 없으면 모델을 부르지 않고 `not_found`.
- 답변을 만드는 동안에도 오디오 수신·부분 전사가 계속된다(전사가 스레드에 있는 #22가
  전제). 실측 첫 토큰 1.48초(1.5B 모델), 근거 없는 질문은 0초에 `not_found`.
- `id`(태스크)로 구분해 여러 질문을 동시에 던져도 섞이지 않는다.
- **자유 대화 모드**에서 침묵 감지 자동 질문은 **질문 형식**이 있는 발화만 질문으로
  만든다(#47). 옆 사람이 "아 맞다"라고 말해도 자동 질문이 되지 않는다 —
  의문어·요청 어미·시세/뉴스 질문(규칙, 모델 아님). 질문 문장은 세션 전체 전사가
  아니라 **마지막 확정 발화**다. 근거 모드와 화면의 명시적 `ask`는 이 게이트를
  거치지 않는다.
- 상세 검증: `docs/verification-issue-23.md`, `docs/verification-issue-47.md`.

### 웹 검색 (날씨·환율·주가·뉴스·사실 질문)

로컬 모델은 실시간 값과 학습 이후 사실을 모른다. 검색을 켜면 자유 대화에서만
**키 없이** 열려 있는 공개 API를 묻는다(Issue #43·#44) — **기본은 꺼짐**.

| 물음 | 어디서 | 무엇을 |
|---|---|---|
| 날씨 | Open-Meteo | 현재 기온·습도·바람·하늘 상태 |
| 환율 | ExchangeRate-API (실패 시 ECB Frankfurter) | 달러·엔(100엔)·유로·위안·파운드의 원화 값 |
| 주가·지수 | 네이버 금융 폴링 | 국내 30개·미국 7개 종목, 코스피·코스닥·나스닥·다우·S&P500 |
| 뉴스 | 연합뉴스 섹션 RSS + BBC 코리아 | 종합·정치·경제·산업·사회·세계·문화·스포츠·건강·지역, 나라별(미국·일본·중국…) |
| 그 밖의 사실 | 한국어 위키백과 | 문서 요약 |

- **무엇이 나가는가**: 질문에서 뽑은 **지명·종목 코드·섹션 이름**뿐이다. 오디오·전사문·대화 기록은 보내지 않는다.
- **시세·뉴스는 모델을 거치지 않는다.** 값이 이미 숫자·제목으로 정해져 있어서 7b에 맡기면
  숫자를 다듬고 제목을 이어 붙여 문장을 깼다(실측: `...검거오세훈 시장, 적십자사...`).
- **목록에 없는 종목은 지어내지 않는다.** 국내 30개·미국 7개만 알고 나머지는 "모른다"고 답한다.
- **알림 글은 뉴스로 읽지 않는다.** 연합뉴스 피드에는 `[부고]`·`[인사]`·`[게시판]`·
  `[연합뉴스 이 시각 헤드라인]` 같은 안내·모음 글이 섞여 있다. 읽어 주면 뉴스가 아니라
  부고 소식이 나간다(실측: `경제 뉴스` → `최병확…씨 부친상`). 이런 제목은 후보에서 뺀다.
- **나라 한자 약어는 국가 이름으로 편다.** `佛대선`을 그대로 두면 TTS가 `불대선`으로
  읽는다. 美→미국, 中→중국, 佛→프랑스처럼 펴고, `中企`처럼 나라 말이 아닌 약어가
  붙은 제목은 건너뛴다. `韓`은 `한총리`(한덕수 총리)처럼 사람 이름에도 쓰여 조사가
  붙을 때만(`韓과` → `한국과`) 편다.
- **영어 뉴스 피드는 넣지 않았다.** BBC World·NPR·NYT는 접속되지만 7b가 영어 제목을 받으면
  중국어로 답했다(실측: `오늘的世界新闻来了…`). 연합뉴스 세계 피드가 미국·일본·중국 소식을
  한국어로 올려 주므로 "미국 뉴스"도 그 안에서 골라 준다.
- **언제 부르는가**: 날씨·환율·시세·뉴스·사실 질문만. "오늘 기분 어때?" 같은 잡담에는 부르지 않는다
  (실측: 기분 질문에 위키가 '복면가왕'을 물어 왔다).
- **지명**은 질문에서 뽑고 없으면 `VT_WEB_SEARCH_PLACE`(기본 `서울`). 시간은
  `VT_WEB_SEARCH_TIMEOUT`(기본 3초) — 넘으면 검색 없이 답한다. 검색이 실패해도 답변은 그대로 나간다.
- 답변 아래에 출처를 적는다(`연합뉴스`, `네이버 금융`, `Open-Meteo` 등), 화면 위에
  `웹검색 켜짐`을 밝힌다.
- 근거 모드(회의 전사)는 **검색하지 않는다** — 근거 밖 사실을 섞으면 회의 답변이 흐려진다.

```bash
VT_WEB_SEARCH=1 VT_WEB_SEARCH_PLACE=부산 \
  .venv/bin/uvicorn voicetotext.main:app --host 127.0.0.1 --port 8000
```

실측(7b, 같은 질문):

| 질문 | 검색 꺼짐 | 검색 켬 |
|---|---|---|
| 오늘 날씨 어때? | "날씨는 참 좋네요. 맑고 따뜻해요" (지어냄) | "서울 7.4도, 구름 조금, 습도 46%" |
| 세종대왕은 누구야? | "조선의 20대 왕" (틀림) | "조선의 제4대 국왕" |
| 달러 환율 얼마야? | "정확한 환율은 은행 앱을…" (값 없음) | "지금 1달러는 1,327.18원입니다. 12월 2일 00:02 UTC 기준입니다." |
| 삼성전자 주가 | 모름 | "삼성전자는 지금 194,500원이고, 전날보다 0.67% 올랐습니다. 장중입니다." |
| 오늘 뉴스 알려줘 | 모름 | "지금 주요 소식은 이렇습니다. …" (헤드라인 3건) |

상세 검증: `docs/verification-issue-43.md`, `docs/verification-issue-44.md`,
`docs/verification-issue-45.md`, `docs/verification-issue-46.md`,
`docs/verification-issue-47.md`.

## 노트 연동·공유 (Obsidian·Notion)

전사 결과를 노트 도구가 바로 읽는 형식으로 내보내고, 동료에게 읽기 전용 링크로 보낸다.

```bash
curl http://127.0.0.1:8000/jobs/<id>/note -o 회의.md          # Obsidian Markdown
curl http://127.0.0.1:8000/jobs/<id>/note?fmt=notion         # Notion 블록 JSON
curl -X POST http://127.0.0.1:8000/jobs/<id>/integrations/folder
curl -X POST http://127.0.0.1:8000/recordings/<id>/share -H 'content-type: application/json' \
  -d '{"scope": "full"}'
```

### 내보내는 형식

- **Obsidian**: YAML frontmatter(`title`·`date`·`source`·`job`·`language`·`duration`·`speakers`·`tags`)와
  본문(제목·머리 정보·`## 전사`)을 담는다. 세그먼트마다 `- \`[mm:ss]\` **화자**: 문장`으로 적는다.
  frontmatter가 있어 Obsidian에서 속성·태그로 골라볼 수 있고, Dataview 없이도 동작한다.
- **Notion**: `page` 객체와 `heading_1`·`bulleted_list_item`·`paragraph` 블록으로 만든다. Notion 화면의
  "Markdown 가져오기"로 두 형식 모두 받는다 — API 키·유료 애드온이 필요 없다.
- 파일 이름은 `YYYY-MM-DD-<제목>-<id8>.md`로 **결정적**이다. 그래서 두 번 내보내도 새 파일이 생기지
  않는다(같은 파일을 덮어쓴다). 쓰기는 임시 파일 → `os.replace`라 도중에 죽어도 반쯤 쓴 노트가 남지 않는다.

### 연동과 재시도

| `kind` | 하는 일 | 준비 |
|---|---|---|
| `folder` | `VT_NOTE_DIR`(기본 `VT_DATA_DIR/notes`)에 `.md`와 `.notion.json`을 쓴다 | 폴더 지정만 |
| `webhook` | Markdown 본문을 `VT_WEBHOOK_URL`로 POST 한다 | 받는 쪽 서버(자체 호스팅·무료) |

- 실패해도 예외를 올리지 않고 **사유를 남긴다**(`integrations.json`). `GET /jobs/{id}/integrations`가
  `ok`·`attempts`·`failures`·`error`를 준다. 같은 경로를 다시 부르면 재시도이고 `attempts`가 는다.
- 웹훅 주소는 `http(s)://`만 받고 `user:pass@` 자격 증명이 붙은 주소는 거절한다(주소가 기록에 남는다).

### 공유 링크

- 토큰은 `secrets.token_urlsafe(24)`로 만들고 **해시만 저장**한다. 파일이 새도 링크를 그대로 쓸 수는
  없다. 그래서 토큰 원문은 **만들 때 한 번만** 돌아오고, 목록에는 나오지 않는다.
- 범위는 `transcript`(기본)·`segments`·`full`. 좁은 쪽을 기본으로 둔다.
- 공유 링크는 읽기 전용이다 — `GET`은 200(화면) 또는 `?format=json`, `PUT`·`POST`·`PATCH`·`DELETE`는
  403. 없는 토큰과 회수한 토큰은 똑같이 404다(살아 있는지 알려 주지 않는다).
- 상세 검증: `docs/verification-issue-14.md`.

## 단어 타임스탬프

`/jobs/{id}/transcript`는 `text`와 함께 `words`를 준다. 시각은 초 단위이고 파일 시작 기준이다.

```json
{
  "text": "the quick brown fox",
  "words": [
    {"word": "the", "start": 0.0, "end": 0.34, "confidence": 0.3281},
    {"word": "quick", "start": 0.832, "end": 1.22, "confidence": 0.6887}
  ]
}
```

- 시간순이고 겹치지 않는다(`end ≤ 다음 start`). 파일 길이를 넘는 시각은 잘라 낸다.
- Whisper의 단어 시각은 단어 사이 침묵을 다음 단어에 붙여 이르다. 그래서 VAD(무료 Silero,
  없으면 에너지 VAD)로 발화 구간을 찾아 단어 시작을 실제 발화 지점으로 옮긴다.
  실측 평균 오차 23ms·최대 101ms(보정 전 362ms·최대 720ms).
- `whisper.cpp` 엔진은 단어 시각을 주지 않는다. 이때 `words`는 빈 배열이고 `text`만 나온다.


## 실시간 전사 (`/stream`)

16 kHz 모노 PCM16 바이트를 WebSocket으로 보낸다. 연결하면 먼저 세션을 연다.

```js
const ws = new WebSocket("ws://127.0.0.1:8000/stream");
ws.onopen = () => ws.send(JSON.stringify({ session_id: null }));
ws.onmessage = (e) => {
  const m = JSON.parse(e.data);
  if (m.type === "ready") sessionId = m.session_id;   // 재연결 때 이 값을 다시 보낸다
  if (m.type === "interim") show(m.text);             // 말하는 중 부분 전사문
  if (m.type === "final") append(m.segment, m.text);  // 발화 확정
};
// 마이크 → AudioWorklet/ScriptProcessor 로 16k PCM16 을 만들어 ws.send(buffer)
```

- `{"type":"ready", session_id, segments, text}` — 세션 열림(재연결이면 이전 확정문 포함)
- `{"type":"interim", text, session_text}` — 부분 전사문(0.5초 간격 제한)
- `{"type":"final", segment:{segment_id,start,end,text}, text}` — 발화 확정
- `{"type":"dropped", chunks}` — 서버가 처리를 따라가지 못해 오래된 오디오를 버렸다(그만큼 텍스트가 빠진다)
- `{"type":"answer_evidence"|"answer_delta"|"answer_done", id, …}` — 세션 질문. 토큰이 도착하는
  대로 `answer_delta`로 온다(상세는 아래 "회의 중 묻기")
- 텍스트 `stop`을 보내면 남은 발화를 확정하고 `{"type":"closed", text}`로 닫는다

전사는 **스레드**에서 돌고 수신은 계속 흐른다 — 전사 중에도 `/health` 같은 다른 요청이 응답한다.
부분 전사는 매번 끝 구간(`VT_STREAM_INTERIM_WINDOW_S`, 기본 3초)만 다시 전사하므로 발화가
길어져도 한 번의 비용이 늘지 않는다. 지연이 중요한 기기라면 `VT_STREAM_MODEL_SIZE=base`로
스트리밍 모델만 낮춘다(파일 전사는 `VT_MODEL_SIZE` 그대로).

VAD는 침묵 1초에서 발화를 끊는다(`VT_STREAM_SILENCE_MS`). 연결이 끊겨도 확정문은 서버에 남고,
같은 `session_id`로 다시 붙으면 `ready`에 실려 온다. 실측(17.6초 발화, small 모델): 실시간 대비
1.09배, 전사 중 `/health` 응답 최대 41ms — 상세는 `docs/verification-issue-22.md`.

## 지원 형식

- 오디오: `mp3`, `wav`, `m4a`, `flac`, `ogg`, `webm`
- 영상: `mp4`, `mkv`, `mov`, `avi`, `m4v` — 오디오 트랙만 꺼내 전사
- 그 밖의 확장자는 `415`

## 설정 (환경변수)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `VT_ENGINE` | `faster-whisper` | `faster-whisper`·`openai-whisper`·`whisper.cpp` |
| `VT_DEVICE` | `auto` | `auto`·`cpu`·`cuda`·`metal`·`vulkan` |
| `VT_MODEL_SIZE` | `small` | 모델 등급(`tiny`·`base`·`small`·`medium`·`large-v3`) |
| `VT_WHISPER_CPP_BIN` | `whisper-cli` | whisper.cpp 실행 파일 |
| `VT_WHISPER_CPP_MODEL` | (없음) | whisper.cpp 모델 경로 |
| `VT_CHUNK_SECONDS` | `300` | 구간 분할 길이(초) |
| `VT_MAX_UPLOAD_BYTES` | `2147483648` | 업로드 상한(2 GiB) |
| `VT_WORK_DIR` | `/tmp/voicetotext` | 작업 폴더 상위 경로 |
| `VT_DATA_DIR` | `/tmp/voicetotext-data` | 편집 결과·재생용 오디오를 남기는 곳(지우지 않음) |
| `VT_TRANSLATOR` | `nllb` | `nllb`·`libretranslate` |
| `VT_TRANSLATE_MODEL` | `facebook/nllb-200-distilled-600M` | NLLB 모델 이름·경로 |
| `VT_TRANSLATE_URL` | `http://127.0.0.1:5000` | LibreTranslate 주소 |
| `VT_TRANSLATE_OFFLINE` | `1` | 로컬 캐시만 쓰고 외부 연결을 하지 않는다 |
| `VT_VAD` | `silero` | `silero` 또는 `energy`(의존성 없음) |
| `VT_STREAM_SILENCE_MS` | `1000` | 이만큼 조용하면 발화를 확정한다 |
| `VT_STREAM_INTERIM_WINDOW_S` | `3.0` | 부분 전사가 매번 다시 전사하는 끝 구간(초) |
| `VT_STREAM_MODEL_SIZE` | (없음) | 스트리밍 전용 모델 등급. 비우면 `VT_MODEL_SIZE` |
| `VT_STREAM_QUEUE_CHUNKS` | `100` | 수신 큐 상한(0.1초 청크). 넘으면 오래된 청크를 버린다 |
| `VT_LANGUAGE_THRESHOLD` | `0.5` | 검출 신뢰도가 이보다 낮으면 `low_confidence` |
| `VT_LANGUAGE_HINTS` | `none`(끔) | 코드 스위칭용 어휘 힌트(`,` 구분, `none`·`-`면 끔) |
| `VT_HINT_POLICY` | `auto` | `auto`·`always`·`off` |
| `VT_BEAM_SIZE` | `5` | 디코딩 탐색 폭 |
| `VT_CONDITION_ON_PREVIOUS_TEXT` | `0` | `0`이면 반복 번짐을 끊는다 |
| `VT_REPEAT_RETRY_RATIO` | `0.5` | 반복 환각 재시도 기준(0이면 끔) |
| `VT_STRIP_REPEATS` | `1` | 문장 반복 정리 |
| `VT_WHISPER_VAD` | `1` | 무음 구간을 VAD로 걷어낸다(무음 할루시네이션 감소) |
| `VT_WHISPER_PROMPT` | (한국어 담화 표지) | `initial_prompt` 맥락 — 비우면 안 씀 |
| `VT_DIARIZATION` | `embedding` | `embedding`(토큰 불필요)·`pyannote`(무료 HF 토큰) |
| `VT_HF_TOKEN` | (없음) | pyannote 경로에만 필요. 비우면 자동으로 embedding |
| `VT_MAX_SPEAKERS` | `8` | 자동 추정 상한 |
| `VT_SUMMARIZER` | `ollama` | `ollama`·`llamacpp`·`none` |
| `VT_SUMMARIZE_MODEL` | `qwen2.5:7b` | 로컬 모델 이름 |
| `VT_SUMMARIZE_URL` | `http://127.0.0.1:11434` | Ollama 주소(로컬만) |
| `VT_SUMMARIZE_LLAMACPP_URL` | `http://127.0.0.1:8080` | llama.cpp 주소(로컬만) |
| `VT_SUMMARIZE_CHUNK_CHARS` | `2500` | 나눠 요약하는 글자 수 |
| `VT_SUMMARIZE_TIMEOUT` | `300` | 모델 응답 제한(초) |
| `VT_ASK_MODEL` | (요약 모델) | 질문 답변에 쓸 로컬 모델 이름(비우면 `VT_SUMMARIZE_MODEL`) |
| `VT_ASK_EVIDENCE_LIMIT` | `5` | 질문 한 번에 모델에 주는 근거 문장 수(최대 12) |
| `VT_WEB_SEARCH` | `0` | 자유 대화의 날씨·사실 질문에 웹검색을 쓸지(`1`=켬, 기본 꺼짐) |
| `VT_WEB_SEARCH_PLACE` | `서울` | 지명을 말하지 않은 날씨 질문의 기본 위치 |
| `VT_WEB_SEARCH_TIMEOUT` | `3` | 웹검색 제한(초) — 넘으면 검색 없이 답한다 |
| `VT_NOTE_DIR` | `VT_DATA_DIR/notes` | Obsidian vault·Notion 가져오기 폴더 |
| `VT_WEBHOOK_URL` | (없음) | 웹훅을 받을 주소(비우면 웹훅 연동 꺼짐) |
| `VT_WEBHOOK_TIMEOUT` | `5` | 웹훅 응답 제한(초) |

첫 전사 때 모델을 내려받는다(Hugging Face, 무료). 이후에는 로컬 캐시만 쓴다.

## 검증

```bash
.venv/bin/python -m pytest -q          # 단위·API 테스트 (가짜 엔진, 오디오 합성)
```

변경을 마치면 `docs/verification-issue-<번호>.md`를 같은 MR에 남긴다. 이슈 계약 파일을
언제 커밋하는지는 [docs/issue-conventions.md](docs/issue-conventions.md)에 정리했다.

실제 엔진 검증은 `docs/verification-issue-4.md`(파일 전사), `docs/verification-issue-5.md`(실시간),
`docs/verification-issue-15.md`(엔진 3종·장치 감지·오프라인), `docs/verification-issue-7.md`
(단어 타임스탬프·경계 보정), `docs/verification-issue-8.md`(다국어·언어 검출),
`docs/verification-issue-6.md`(화자 구분), `docs/verification-issue-11.md`(내보내기),
`docs/verification-issue-9.md`(번역), `docs/verification-issue-10.md`(편집기),
`docs/verification-issue-12.md`(검색·보관함), `docs/verification-issue-13.md`(요약),
`docs/verification-issue-14.md`(노트 연동·공유), `docs/verification-issue-17.md`(질문),
`docs/verification-quality-2026-11-29.md`(반복 환각·힌트 누수·보관함 오염),
`docs/verification-issue-22.md`(실시간 전사 서버 멈춤),
`docs/verification-issue-23.md`(회의 중 실시간 질문),
`docs/verification-auto-summary-2026-11-29.md`(전사 끝나면 자동 회의 정리),
`docs/research-realtime-llm-2026-11-29.md`(실시간 LLM 대화 구현 조사)에 결과를 남겼다.
편집기는 실제 Chromium으로 화면까지 확인한다(파형 픽셀 검사, 클릭 → 재생 위치, 되돌리기).

## 범위

이 단계는 파일 전사(#4), 실시간 마이크(#5), 엔진·장치 선택(#15), 단어 타임스탬프(#7),
다국어·언어 자동 검출(#8), 화자 구분(#6), 내보내기(#11), 번역(#9), 편집기(#10),
검색·보관함(#12), 요약(#13), 노트 연동·공유(#14), 전사 기록에 질문하기(#17),
회의 중 실시간 LLM 대화(#23)를 다룬다.
