# 자동 회의 정리 검증 기록 (2026-11-29)

사용자 요청: "회의 내용을 정리해 주는 기능 + 전사가 끝나면 바로 함께 진행",
"보관함의 내용으로도 회의 정리를 만들어 달라".

- 검증 시각: 2026-11-29
- 환경: macOS arm64, Python 3.11.15, faster-whisper(small) + Ollama qwen2.5:1.5b-instruct
- 음성: macOS `say` 한국어 발화 3.7초. 외부 서비스 없음

## 만든 것

1. **전사 끝나면 자동** — 업로드에 `auto_summary=1`을 붙이면(첫 화면 확인란)
   `run_job`이 `done`으로 끝나기 전에 정리를 만든다. 실패해도 전사 결과는 `done`이고
   사유만 `summary_error`로 남는다.
2. **보관함 기록 정리** — `POST /recordings/{id}/summarize`. 색인의 세그먼트를
   직접 써서 **서버 재시작 후의 기록**도 정리할 수 있다. `GET /recordings/{id}/summary`
   로 다시 본다. 이미 만든 정리가 있으면 모델을 다시 부르지 않는다(호출 0회).
3. **보관함 UI** — 목록의 `회의 정리` 버튼(만든 정리가 있으면 바로 열람).
4. `Summary.source_kind`(`job`|`recording`)·`source` — 어떤 원문에서 만들었는지
   저장 기록에 남는다.

## 테스트 — `tests/test_auto_summary.py` 10건

| 검증 | 결과 |
|---|---|
| `auto_summary=1` → 요약 버튼 없이 `summary.json` 생성, `summary_saved_at` 표시 | 통과 |
| 자동 정리 기본 꺼짐 → 요약 0회 | 통과 |
| 모델 실패 → 전사 `done` 유지, `summary_error`에만 남음 | 통과 |
| 보관함 정리 200 + `source_kind=recording` + 재사용 시 모델 호출 0회 | 통과 |
| 없는 기록 404 | 통과 |
| `GET /recordings/{id}/summary` 저장분 반환, 없으면 404 | 통과 |
| 첫 화면에 `auto_summary` 확인란, 보관함에 `회의 정리` 버튼 | 통과 |

전체 스위트: **382 passed**.

## 실측 (실제 모델)

```
upload auto_summary=1 → done, summary_saved_at 생김(전사 직후 4초 내)
GET /jobs/{id}/summary
  summary: "화자1이 회의를 시작하며 예산 검토에 대한 회의를 설명합니다."
  topics: [예산 검토, 회의] | sentiment: 조용 | elapsed: 2.2s
POST /recordings/{id}/summarize (2회)
  1회: 모델 2.2초 | 2회: 모델 호출 0회(재사용)
```
