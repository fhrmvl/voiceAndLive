# Issue #14 검증 기록 — 노트 연동·공유

- 검증 시각: 2026-11-28
- 환경: macOS arm64, Python 3.11.15, faster-whisper 1.2.1(base, cpu), 실제 uvicorn 서버
- 샘플: `/tmp/ko-sum13.wav`(`say -v Yuna`로 만든 한국어 20초)
- 원칙: **무료 경로만** — Obsidian·Notion 가져오기 형식, 로컬 폴더, 자체 웹훅. 유료 구독·API 없음

## 무엇을 확인했나

| AC | 내용 | 결과 |
|---|---|---|
| AC-1 | Markdown에 제목·날짜·화자·세그먼트 포함 | 통과 |
| AC-2 | 같은 기록 재내보내기에 중복 파일 없음 | 통과 |
| AC-3 | 공유 링크 GET 200 · PUT 403 | 통과 |
| AC-4 | 연동 실패 사유 기록과 재시도 성공 | 통과 |

## AC-1 — Markdown

```
GET /jobs/<id>/note?fmt=md → 200, text/markdown; charset=utf-8
```

```markdown
---
title: "회의14"
date: 2026-11-28
source: "회의14.wav"
job: a3c5478ceabd45f78311eae2b9dbf154
language: ko
duration: 00:20
speakers: ["김 팀장"]
tags: [transcript]
---

# 회의14

- 날짜: 2026-11-28 22:31
- 파일: 회의14.wav
- 길이: 00:20
- 언어: ko
- 화자: 김 팀장

## 전사

- `[00:00]` **김 팀장**: 안녕하세요? …
```

검사 결과: `frontmatter: True, 제목: True, 날짜: True, 화자: True, 세그먼트 시각: True`

- 화자 이름은 `PATCH /jobs/{id}/speakers`에서 붙인 라벨이 그대로 나온다(`화자1` → `김 팀장`).
- 제목에 쌍따옴표가 들어가도 frontmatter가 깨지지 않게 이스케이프한다(단위 테스트로 고정).

## AC-2 — 재내보내기 중복 없음

```
POST /jobs/<id>/integrations/folder → ok=True, files=2
POST /jobs/<id>/integrations/folder → ok=True, files=2   (attempts=2)
폴더: ['2026-11-28-회의14-a3c5478c.md', '2026-11-28-회의14-a3c5478c.notion.json']
같은 파일 목록인가: True
```

- 파일 이름이 결정적(`YYYY-MM-DD-<제목>-<id8>`)이라 두 번째 내보내기는 같은 파일을 덮어쓴다.
- 쓰기는 임시 파일 → `os.replace`. 반쯤 쓴 노트가 남지 않는다(단위 테스트 `test_atomic_write_leaves_no_partial_file`).

## AC-3 — 공유 링크 읽기 전용

```
POST /recordings/<id>/share {"scope": "full"} → path=/shared/<token>
GET  /shared/<token>?format=json → 200 (id 일치)
PUT  /shared/<token>             → 403
GET  /shared/<token>             → 200 text/html; charset=utf-8 (공유 화면)
GET  /shared/<모르는 토큰>        → 404
DELETE도 403 (단위 테스트에서 put/post/patch/delete 네 가지 모두 확인)
```

- 토큰 원문은 저장하지 않는다(해시만). `shares.json`에 원문이 남지 않는 것을 단위 테스트로 확인.
- 범위별 노출: `transcript`는 전사문만, `segments`는 세그먼트까지, `full`은 요약·메타까지.
- 없는 토큰과 회수한 토큰이 같은 404다 — 링크가 살아 있는지 밖에서 알 수 없다.

## AC-4 — 실패 사유 기록과 재시도

웹훅 수신기를 로컬(127.0.0.1:8195)에 띄우고 `VT_WEBHOOK_URL`로 지정했다가 500을 돌려주게 했다.

```
POST /jobs/<id>/integrations/webhook → ok=False, error="대상이 500로 거절했습니다", failures=1
(수신기 상태를 200으로 복구)
POST /jobs/<id>/integrations/webhook → ok=True, attempts=2, 수신 본문 2건
GET  /jobs/<id>/integrations
  folder  ok=True  attempts=2
  webhook ok=True  attempts=2
```

- 실패해도 HTTP 200과 기록을 준다(화면이 사유와 재시도를 보여 줄 수 있어야 한다).
- 사유는 `data_dir/integrations.json`에 기록별·대상별로 남는다. 재시도는 같은 경로를 다시 부르는 것이다.
- 연결 자체가 안 되는 경우(`127.0.0.1:9`)도 사유가 남는 것을 단위 테스트로 확인.

## 단위·API 테스트

```
.venv/bin/python -m pytest -q  →  307 passed
```

`tests/test_notes.py` 42개가 이 이슈를 덮는다: 형식(제목·frontmatter 이스케이프·시각 표기),
파일 이름 결정성·원자적 쓰기, 공유 토큰 해시·범위·회수, 웹훅 실패/재시도(실제 로컬 HTTP 서버 사용).

## 검증 중 고친 실제 결함

| 결함 | 증상 | 수정 |
|---|---|---|
| 공유 토큰 원문을 파일에 저장 | `shares.json`이 새면 링크를 그대로 쓸 수 있다 | 해시만 저장, 원문은 생성 응답에 한 번만 |
| 같은 링크 재요청 시 주소를 다시 만들어 줌 | 저장하지 않는 토큰을 화면에 보여 주려다 틀린 주소가 나감 | `existing: true`와 `null` 주소로 알리고 새 링크를 만들게 함 |
| YAML 문자열 이스케이프 없음 | 제목에 `"`가 들어가면 frontmatter가 깨진다 | `_yaml_string`으로 `\\`·`"` 이스케이프 |
| 공유 JSON이 HTML로 나감 | `?format=json`이 문자열로 반환돼 `text/html` | `JSONResponse`로 반환 |
