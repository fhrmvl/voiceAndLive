# Issue #38 검증 — 회의 근거 모드 / 자유 대화 모드 분리

- 브랜치: `feature/GH-38-conversation-mode`
- 기준: `develop`

## 무엇을 나눴나

| | 회의 근거 모드 (`evidence`, 기본) | 자유 대화 모드 (`chat`) |
|---|---|---|
| 근거 | 세션 전사에서 질문과 겹치는 문장 | 없음 |
| 근거 없을 때 | 모델을 부르지 않고 "말해지지 않았습니다" | 그냥 대화로 답함 |
| 지어낸 수치 검사 | 함(문장째 삭제, #37) | 하지 않음 |
| 앞뒤 말 기억 | 없음(근거만) | 최근 8마디를 프롬프트에 넣음 |
| 발화 → 질문 | 침묵 감지 시 전사를 질문으로 삼음 | 같음(말을 마치면 대화 턴) |

모드는 `hello.mode`로 정하고, 이후 `{"type":"mode","mode":"chat"}`으로 바꿀 수 있다. 모르는 값·빈 값은 `evidence`다 — 모드를 안 보내는 예전 클라이언트가 지금까지대로 동작한다.

## 왜 나눴나

지금까지 라이브는 **회의 근거 전용**이었다. 일상 대화를 하면 근거가 없어 "회의에서 그 내용은 말해지지 않았으니 답할 수 없습니다"만 나왔다. 반대로 대화 모드로 통일하면 회의에서 "기록에 있는 말만"이라는 보장이 사라지고, 지어낸 수치 검사(#37)도 의미가 없어진다. 그래서 **같은 화면, 두 모드**로 나눴다.

## 구현

- `src/voicetotext/live.py` : `MODE_EVIDENCE` / `MODE_CHAT`, `normalize_mode`, `CHAT_SYSTEM`·`CHAT_PROMPT`, `LiveAnswerer.answer(mode=...)` → `chat()`
  - 기존 근거 경로는 `_answer_from_evidence()`로 옮기고 동작은 그대로
- `src/voicetotext/api.py` : `hello.mode` 해석, `ready`에 `mode` 회신, `{"type":"mode"}` 프레임 처리, 대화 모드에서 사용자·답변 턴을 `chat_history`에 쌓음
- `src/voicetotext/web/live.html` : 상단 `회의 근거 / 자유 대화` 선택, 선택을 `localStorage`에 기억, 바꾸면 서버로 `{"type":"mode"}` 전송, 안내 문구·빈 화면 설명 갱신
- `tests/test_live_modes.py` 신규 11건

## 검증

### 단위·통합 : 전체 506 passed

```
.venv/bin/python -m pytest tests/ -q     →  506 passed
```

`tests/test_live_modes.py` 11건이 덮는 것 : 모드 정규화(기본값 포함), 근거 모드의 근거 없음 거절, 대화 모드의 근거 없이 답변, 대화 모드에서 숫자를 지우지 않음, 앞뒤 말 기억, 토큰 스트리밍, 빈 질문 거절, `ready`의 모드 회신, `mode` 프레임 전환.

### 실제 모델(qwen2.5:1.5b) 실측

```
[chat] 안녕! 오늘 좀 피곤한데 뭐가 좋을까?
  → status=answered  '음, 저도 피곤하네요. 오늘은 무엇을 해보시겠어요?'
[chat] 내 이름은 지민이야.
  → status=answered  '네, 지민이예요.'
[evidence] 회의는 몇 시에 시작하나요?   (전사 비어 있음)
  → status=not_found  '회의에서 그 내용은 말해지지 않았으니 답할 수 없습니다.'
```

### 실제 화면(Chromium) 실측

```
mode options: ['evidence', 'chat']
default mode: evidence
sent: {"session_id":null,"mode":"evidence"}   ← 연결 시 hello
sent: {"type":"mode","mode":"chat"}           ← 모드 전환
status after switch: 회의 근거 — 전사에서만 답합니다
```

## 한계

- **대화 모드는 지어낸 사실을 막지 않는다.** 근거가 없으니 검사할 대상이 없다. 1.5b 모델이라 없는 사실을 말할 수 있다. 화면에 "자유 대화"라고 표시해 회의 기록의 근거 보장과 구분한다.
- **기억은 최근 8마디**만. 길게 이어 가면 앞부분을 잊는다.
- **모드별로 세션 전사를 공유**한다. 회의 근거 모드로 돌아가면 그 사이 자유 대화로 한 말도 전사에 들어 있어 근거 후보가 된다. 발화는 계속 전사되므로 의도된 동작이지만, 대화 잡담이 근거로 잡힐 수 있다.
- 대화 모드도 침묵 감지(기본 3초)로 턴을 끊는다. 길게 생각하는 말은 중간에 끊겨 답할 수 있다.
