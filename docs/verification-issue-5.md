# Issue #5 검증 기록 — 실시간 마이크 스트리밍 전사

- 검증 시각: 2026-11-28
- 환경: macOS arm64, Python 3.11.15, faster-whisper 1.2.1(모델 tiny, CPU), silero-vad 6.2.1(torch 2.15)
- 음성 샘플: macOS `say`로 만든 한국어 발화(외부 서비스 없음)

## 단위·API 테스트

```
.venv/bin/python -m pytest -q
28 passed, 2 warnings in 1.82s
```

스트리밍 관련 9건: 발화 분할(에너지·Silero), 확정 전송, 재연결 보존, 부분 전사, 간격 제한, 로컬 전용 확인.

## AC-1 부분·확정 전사 지연 (실제 엔진)

`say`로 "안녕하세요 회의를 시작하겠습니다"를 만들고 0.5초 청크로 흘려보냈다.

```
interim at 0.79s: '안녕하십니까?'
final segment 0.00-2.37 '안녕하세요 회의를 시작하겠습니다.'
```

- 부분 전사문: **0.79초** (목표 1초 이내)
- 확정 전사문: 말이 끝난 직후(침묵 0.4초 설정 시 2.4초 지점) 확정

## AC-2 VAD 발화 분할 (실제 음성)

"첫번째 발화입니다" + 1초 침묵 + "두번째 발화입니다" 입력:

```
energy segments: 2   0.00-2.24 / 2.30-3.52
silero segments: 2   0.00-2.30 / 2.30-3.52
```

두 VAD 모두 발화를 2개 단위로 나눴다.

## AC-3 재연결 보존

WebSocket을 닫고 같은 `session_id`로 다시 붙이면 `ready` 프레임에 이전 확정 세그먼트와 텍스트가 실려 온다(`tests/test_stream.py::test_reconnect_keeps_confirmed_text`). 서버는 `GET /sessions/{id}/transcript`로도 남은 전사문을 준다.

## AC-4 무료·로컬

- 사용한 것: faster-whisper(로컬), Silero VAD( MIT, 로컬 모델 파일), torch(CPU)
- 유료 키·외부 API 호출 없음. `tests/test_stream.py::test_stream_runs_local_engine_only`가 스트리밍 모듈에 외부 서비스 이름·API 키 문자열이 없는지 검사한다.
- VAD가 없으면 에너지 VAD로 내려가므로 torch 없이도 동작한다.
