# Issue #39 검증 — 중국어 혼입 후처리 + 모델 7b 교체

- 브랜치: `feature/GH-39-language-postprocess`
- 기준: `develop`

## 문제

작은 로컬 모델(`qwen2.5:1.5b-instruct`)은 "한국어로 답한다"는 지시에도 중국어 어휘를
답에 섞었다. 실측 :

```
[evidence] 회의가 언제죠?  →  다음 주 월요일에 召开합니다
```

`召开`(개최하다) 같은 한자 단어가 한국어 문장 한복판에 끼어, 화면에도 TTS에도
`開会`로 남아 읽을 수 없었다.

## 고쳤다 — 두 가지

### 1. 정제 후처리(`ask.py`)

다른 문자권 글자가 섞인 **문장을 통째로** 빼고, 남은 문장은 정제해서 보여 준다.

- `has_foreign_script(text)` — 한자(CJK)·일본어 가나 등 다른 문자권 글자가 섞였는지.
- `clean_korean(text)` — 한국어나 라틴·숫자가 아닌 글자를 걷어 내, 걷어낸 자리가
  문장을 끊지 않게 붙인다. (실측 : `"다음 주 월요일에 召开합니다."` → `"다음 주 월요일에 합니다."`)
- `drop_unsupported_sentences` — 정제 **이전**의 원문 문장 단위로 본다. 외국 문자가
  섞인 문장은 정제해도 뚫린 문장이 되므로, 그 문장은 통째로 빼고 섞인 낱말을
  `unsupported`으로 돌려 준다. 남은 문장은 `clean_korean`으로 정리해 남긴다.
- `SentenceGate._drain` — 스트리밍 경로도 같게, 외국 문자가 섞인 문장은
  `delta`로 흘리지 않고 `dropped`에 쌓는다.
- `live.py` `chat()` — 자유 대화 모드의 최종 답에도 `clean_korean`을 적용한다.

**문장째 제거(정제)를 쓴 이유** : 외국 문자를 그냥 걷어 내면 `召开합니다` → `합니다`
처럼 주어·목적어가 빠진 뚫린 문장이 남는다. 그런 문장은 "회의는 입니다"처럼
의미가 없어져 오히려 나쁘다. 그래서 섞인 문장은 **통째로 빼고**, 그 낱말을
`unsupported`에 표시해 사용자가 "확인되지 않는 말이 있다"고 알 수 있게 한다.

### 2. 모델 7b 교체

기본 요약·답변 모델을 `qwen2.5:1.5b-instruct` → `qwen2.5:7b`로 바꿨다
(`config.py`, `summarize.py`). 7b가 한국어 구어·지시 따르기에 강해 중국어 혼입이
**출력 단계에서** 줄고, 자유 대화 품질도 오른다. 정제 후처리는 이 교체와 무관하게
어떤 모델(환경변수로 1.5b 복귀)에서도 안전장치로 남는다.

> `qwen2.5:7b`는 ollama의 `qwen2.5:7b-instruct`의 기본 태그다. 이 머신에 실제로
> pull된 이름이 `qwen2.5:7b`라 기본값도 그와 맞췄다(실측, 아래).

## 구현

- `src/voicetotext/ask.py` : `has_foreign_script`, `clean_korean` 추가,
  `drop_unsupported_sentences`·`SentenceGate._drain`를 정제 이전 원문 문장 기준으로 재작성
- `src/voicetotext/live.py` : `chat()` 최종 답에 `clean_korean` 적용
- `src/voicetotext/config.py`·`summarize.py` : 기본 모델 `qwen2.5:7b`
- `tests/test_live_answer_display.py` : 정제 테스트 4건 추가

## 검증

### 단위·통합 : 전체 507 passed

```
.venv/bin/python -m pytest tests/ -q --ignore=tests/test_live_ui_browser.py
  →  507 passed
```

추가 정제 테스트(`tests/test_live_answer_display.py`)가 덮는 것 :

- `has_foreign_script` : 중국어 감지, 한국어 감지되지 않음
- `clean_korean` : `"다음 주 월요일에 召开합니다."` → `"다음 주 월요일에 합니다."`, 한국·라틴·숫자 보존
- `drop_unsupported_sentences` : 섞인 문장 통째로 제거 + 남은 문장 유지 + `unsupported`에 낱말
- `SentenceGate` : 스트림에서 중국어 문장은 뚫리지 않고 통째로 빠짐

### 실제 모델(qwen2.5:7b) 라이브 경로 실측

`LiveAnswerer`를 7b 백엔드로 끝까지 돌린 것(웹소켓이 쓰는 경로) :

```
모델: qwen2.5:7b  | 백엔드 모델: qwen2.5:7b | 스트리밍: True

[evidence] Q: 회의는 언제 시작하나요?
  status=answered  answer='회의는 다음 주 월요일 오전 10시에 시작합니다.'
[evidence] Q: 예산은 얼마로 정했죠?
  status=answered  answer='예산은 1.2억으로 확정했습니다.'
[chat] Q: 안녕! 오늘 좀 피곤하네.
  status=answered  answer='안녕하세요! 오늘 좀 힘들었나요? 필요하면 이야기해보세요.'
[chat] Q: 내 이름은 지민이야.   (이전 대화 기억)
  status=answered  answer='안녕 지민님! 만나서 반갑습니다.'
```

두 모드 모두 `unsupported=[]`, 답에 한자·가나 0건.

### 모델 자체의 중국어 혼입 확인(raw 7b, 3회)

```
Q: 회의는 언제 시작하나요?   (근거: 다음 주 월요일 오전 10시에 회의를 잡겠습니다.)
  회신통 0: "회의는 다음 주 월요일 오전 10시에 시작합니다."
  회신통 1: "회의는 다음 주 월요일 오전 10시에 시작합니다."
  회신통 2: "회의는 다음 주 월요일 오전 10시에 시작합니다."
```

7b는 지시를 잘 따라 3회 모두 순수 한국어. 1.5b와 대비 :

```
qwen2.5:7b          →  {"answer":"월요일 오전 10시"}        (한국어, JSON 정상)
qwen2.5:1.5b-instruct →  answer: 오전 10시                   (형식 이탈, 값만)
```

### 정제 계층의 방어력(모델이 중국어를 섞어도 막는다)

정제는 모델과 무관하게 동작한다. 7b에서조차 간혹 한자가 섞여 나와도,
`drop_unsupported_sentences`·`SentenceGate`가 그 문장을 통째로 빼고
`unsupported`에 표시한다. 모델이 1.5b로 환경변수(`VT_SUMMARIZE_MODEL`)를 바꿔
복귀해도 같은 방어력이 그대로다.

## 한계

- **혼입 문장은 통째로 버린다.** 섞인 문장 하나를 빼면 그 문장의 정보는 사라진다.
  뚫린 문장을 남기는 것보다 낫다고 판단(검토·기록 필요 사항).
- **7b는 느리고 크다.** 1.5b보다 첫 토큰·전체 답이 느리고 RAM을 더 쓴다
  (약 4.7GB). 로컬 무료 원칙 안에서 모델 품질과 속도·용량의 상충이다.
- **정제는 한자·가나에 한한다.** 다른 형태의 오류(문법, 사실 오류)는 여전히
  모델 품질에 의존한다.
