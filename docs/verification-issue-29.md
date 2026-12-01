# Issue #29 검증 — TTS 보관함 용량 관리

날짜: 2026-11-30 · 기종: Apple Silicon(M3), macOS arm64 ·
설치: Python 3.11(.venv) · TTS: macOS say(로컬)

## 구성

`store_audio`(`src/voicetotext/tts.py`)가 WAV를 `data_dir/tts/`에 저장한 뒤
`_prune`으로 보관함을 정리한다. 상한은 설정 2종(모두 0이면 관리 안 함):

- `tts_max_files` / `VT_TTS_MAX_FILES` — 기본 100개
- `tts_max_mb` / `VT_TTS_MAX_MB` — 기본 64 MiB

정리 규칙: mtime 최신순으로, 방금 저장한 파일(`keep`)과 상한 분까지 남기고
나머지 오래된 WAV부터 지운다. 삭제 실패(`OSError`)는 그 파일만 건너뛴다 —
정리 실패가 합성 실패로 전파되지 않는다.

## AC 검증(테스트: `tests/test_tts.py`, 19 passed)

- **AC-1** (상한 초과 시 오래된 것부터 정리):
  - `test_prune_keeps_newest_under_max_files` — `max_files=3`에 오래된 4개
    + 새 파일 저장 → old1·old2 삭제, old3·old4·새 파일 3개 유지
  - `test_prune_respects_max_mb` — `max_mb=0.001`(≈1048B)에 500B 3개 +
    새 500B → old1·old2 삭제, total ≤ 1048B
- **AC-2** (방금 합성한 파일은 지우지 않음):
  - `test_prune_never_deletes_current_file` — `max_files=2`에 오래된 3개 +
    새 파일 → 새 파일 + 최신 1개 유지, 새 파일 URL 정상 반환
- **AC-3** (삭제 실패해도 합성 완료):
  - `test_prune_delete_failure_keeps_synth` — `Path.unlink`이 old*에서만
    `OSError` → `store_audio`는 URL 반환, 새 파일 존재 확인
- 추가: `test_prune_disabled_when_zero` — 상한 0이면 정리 안 함(기존 동작
  유지, 5개 모두 남음)

## 한계

- 정리는 **새 파일을 저장할 때만** 일어나는 주기(라이트하우스 없음).
  저장 사이에 외부에서 파일을 넣으면 다음 저장 때까지 남는다.
- `data_dir/tts`가 아닌 다른 경로에 WAV가 있다면 관리 대상이 아니다
  (보관함 구조상 이 경로만 쓴다).
- mtime 기준이라, 시스템 시계가 뒤로 가면 "오래된 것" 판정이 어긋날 수
  있다(운영 환경에서 현실적 이슈 가능성 낮음).
