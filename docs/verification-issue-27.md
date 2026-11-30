# Issue #27 검증 — 회의 중 질문에 음성으로 답하기(로컬 TTS)

날짜: 2026-11-30 · 기종: Apple Silicon(M3) · 환경: macOS arm64, Python 3.11.15 ·
전사: faster-whisper(small) + Ollama `qwen2.5:1.5b-instruct`(Q4_K_M) ·
TTS: macOS `say`(한국어 음성 `Yuna`) + `afconvert`. 외부 서비스 없음.

## 구성

- `src/voicetotext/tts.py`(신규) — 로컬 TTS.
  - `synthesize_say`: macOS `say` + `afconvert`로 **WAV(16kHz 모노 PCM16)**
    생성(브라우저 재생을 단순화).
  - `build_tts`: `VT_TTS_URL`이 있으면 그 서버(POST JSON `{text}` → WAV),
    없으면 `say`. `VT_TTS_VOICE`로 음성 지정.
  - `check_tts_url`: 주소가 이 컴퓨터(`127.0.0.1`·`localhost`·`::1`·`0.0.0.0`)
    가 아니라면 **요청 전에** `TTSError` — 응답 본문이 밖으로 안 나간다(AC-3).
  - `store_audio`: 합성 WAV를 `data_dir/tts/<id>.wav`(work_dir과 달리 지우지
    않는 보관함)에 두고 `/files/tts/<id>.wav` URL 반환.
- `src/voicetotext/api.py` —
  - WS `/stream`의 `answer_done` 직후 `answer_audio` 프레임(`{url}`)을 보낸다.
    합성(`say` 프로세스)은 `asyncio.to_thread`로 돌려 이벤트 루프를 막지 않는다.
    실패 시 `tts_error` 프레임 — `answer_done`은 이미 **이전**에 왔으니 텍스트
    답변은 보존된다(AC-2).
  - `POST /tts`: 텍스트(`AskRequest.question`)를 WAV로 합성해 `{url}` 반환.
  - `GET /files/tts/{name}`: 보관함 WAV를 `FileResponse`로(경로 탈출은 404).
- `src/voicetotext/config.py` — `tts`(기본 True), `tts_url`(기본 공백=say),
  `tts_voice`(기본 공백=시스템 기본).
- `tests/test_tts.py`(신규) — 8종. 로컬 가짜 TTS 서버(127.0.0.1)로
  `answer_audio` 프레임·WAV 전달, TTS 죽음/꺼짐/외부 주소 거절을 확인.

## 설계 결정

- **음성도 로컬**: `say`는 macOS에 내장된 로컬 TTS(무료·외부 통신 0).
  `VT_TTS_URL`로 이 컴퓨터의 TTS 서버만 허용 — 원격 주소는 합성 **전**에 거절.
- **fallback 우선태**: TTS는 강화이지 필수 경로가 아니다. `answer_done`이
  먼저 오고 그 다음 합성해서, 실패해도 텍스트는 이미 도착해 있다(AC-2).
- **재생은 URL로**: WS 바이너리 음성을 흐르지 않고, 합성한 WAV를 보관함에 두고
  URL을 준다. 브라우저는 `GET /files/tts/<id>`로 받아 `Audio`로 재생한다.
  (합성 WAV가 수백 KB~수 MB라 WS JSON 바이너리로 흘리기보다 파일이 단순하다.)

## AC-1 — 답이 끝나면 음성이 재생 가능한 URL로 온다

실측(실제 Ollama + `say` Yuna, WS `/stream`):

```
1. ready
2. final: '안녕하세요, 오늘 회의는 예산 검토로 시작하겠습니다.'
3. answer_done 1.84s  status=answered  answer='회의를 예산 검토로 시작했습니다.'
4. answer_audio  2.42s url=/files/tts/a6786da1e6b644bc8129bc828c6f9035.wav
5. GET /files/tts/a6786da1e6b644bc8129bc828c6f9035.wav
   -> 200  82688 bytes  RIFF=True   (WAV 헤더 확인)
```

- `answer_done` 1.84s → `answer_audio` 2.42s(합성 0.58s).
- 그 URL을 브라우저처럼 `GET`하면 WAV(82688바이트, RIFF)가 온다 — 재생 가능.
- `tests/test_tts.py::test_answer_audio_frame_after_done`이 로컬 가짜 TTS로
  같은 경로를 재확인(프레임 → URL → WAV).

## AC-2 — TTS가 없거나 실패해도 텍스트 답변은 온다

- `test_tts_failure_keeps_text_answer`: TTS 서버가 answer_done **직후**에
  죽어도 `answer_done`(텍스트)은 정상, `tts_error` 또는 `answer_audio` 없음.
- `test_tts_off_keeps_text_answer`: `VT_TTS=0`이면 합성 자체를 안 함 —
  `answer_done`만.
- `test_answer_done_without_tts_server`: TTS 경로(주소·say)가 없어도
  `answer_done` 정상.
- 구조적으로 `answer_audio`/`tts_error`는 `answer_done` **이후**에만 보내므로
  텍스트 답변이 먼저 도착하는 것이 보장된다.

## AC-3 — 로컬이 아닌 주소는 합성 전에 거절한다

- `test_non_local_tts_url_rejected_before_request`: `VT_TTS_URL`을 TEST-NET
  (`203.0.113.7`)으로 두면 —
  - `POST /tts`: 합성 요청 **전**에 404, detail에 "이 컴퓨터 주소" 포함.
  - WS: `answer_done`(텍스트)은 오고, `answer_audio`는 **안** 온다(요청 0건).
- `test_build_tts_rejects_remote_url`: `build_tts`가 원격 주소를 생성 단계에서
  `TTSError`(합성 함수조차 안 생성).
- `check_tts_url`이 요약기 `check_local_url`과 같은 로컬-호스트 화이트리스트
  (`127.0.0.1`·`localhost`·`::1`·`0.0.0.0`)를 쓴다.

## 실측 한계 요약

- `say`는 macOS 전용이라 **이 플랫폼에서** 확인했다. 다른 OS는
  `VT_TTS_URL`(로컬 TTS 서버)로 대체 — 경로·거절 로직은 동일하고
  `synthesize_say`만 그 플랫폼에서 안 쓸 뿐이다(`tts_available`가 `say`가 없으면
  꺼진다고 보고, AC-2의 fallback으로 동작).
- `say` 한국어 음성은 기종·설치에 따라 달라진다 — 이 기종에서 `Eddy`·`Sandy`·
  `Shelley`가 0바이트 AIFF를 만들었고 `Yuna`가 정상이라 실측은 `Yuna`로 했다.
  `VT_TTS_VOICE`로 음성을 지정할 수 있다.
- 합성 WAV는 `data_dir/tts/`에 쌓인다(지우지 않는 보관함). 대용량 답변·고빈도
  호출 시 용량 관리는 이 이슈 범위 밖(계약 excluded_scope: 합성 화질·화자
  최적화, 그리고 보관 정리).
