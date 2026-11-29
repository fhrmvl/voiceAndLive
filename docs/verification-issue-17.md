# Issue #17 검증 — 전사 기록에 자연어로 질문하기

검증일: 2026-11-29 · 환경: macOS arm64, Python 3.11, Ollama `qwen2.5:1.5b-instruct`

이 문서는 **실제 로컬 모델**로 이슈 #17을 끝까지 돌린 기록이다. 단위·API 테스트는
`tests/test_ask.py`(35건)에 있고, 여기서는 AC-1~AC-5를 실제 기록으로 확인한다.

## 준비

Ollama 로컬 서버와 모델(둘 다 무료):

```bash
brew install ollama && ollama serve          # 한 터미널에 켜 둠
ollama pull qwen2.5:1.5b-instruct            # 약 1GB
```

검증 스크립트는 회의 6문장(화자 2명, 44초, 예산 심의)을 전사 결과로 꽂고 실제 HTTP 엔드포인트를
호출한다. 엔진·모델 추론 시간은 Ollama 것이고, 나머지는 코드 경로 그대로다.

## AC-1 · AC-2 — 답과 근거가 함께 온다

```
### POST /jobs/550911/ask — "예산은 얼마로 증액하기로 했어?"  HTTP 200
answer     : 10퍼센트 증액
status     : answered | model: qwen2.5:1.5b-instruct | called: True
unsupported: []
notes      : []
evidence   :
   - 550911d4 22.8s 박 팀장: 그럼 예산은 10퍼센트 증액으로 결정하겠습니다.
   - 550911d4 0.0s 박 팀장: 자, 오늘 예산 심의 회의 시작하겠습니다.

### POST /jobs/550911/ask — "김 대리는 언제까지 뭘 해야 해?"  HTTP 200
answer     : 김 대리는 다음 주 금요일까지 보고서를 제출해 주세요.
status     : answered | model: qwen2.5:1.5b-instruct | called: True
evidence   :
   - 550911d4 31.5s 박 팀장: 김 대리님이 다음 주 금요일까지 보고서를 제출해 주세요.
```

- `evidence`의 시각·화자·문장이 원본 세그먼트와 일치한다. 화자 표시 이름(`박 팀장`)은
  `PATCH /jobs/{id}/speakers`로 붙인 이름 그대로다.
- 근거는 **질문 낱말(`예산`)으로 고른 두 문장**이다. 전사문 전체(44초 6문장)를 넣지 않았다.

## AC-2 보충 — 보관함 전체(`/ask`)도 색인을 쓴다

```
### POST /ask — "집행률은 얼마였어?"  HTTP 200
answer     : 78퍼센트
status     : answered | model: qwen2.5:1.5b-instruct | called: True
evidence   :
   - 550911d4 6.5s 화자2: 저희 팀은 신규 장비 구매가 밀려서 집행률이 78퍼센트 정도였습니다.
```

문장형 질문(`집행률은 얼마였어?`)에서 조사 `은`/`었어`를 떼어 `집행`으로 찾았다. 낱말을
그대로 AND로 넣었다면 `집행률은`·`률은얼`… 이 되어 아무것도 못 찾았을 질문이다.

## AC-3 — 근거 밖 수치·날짜가 표시된다

```
### "예산 증액률과 회의 날짜(3월 5일)를 알려줘"  HTTP 200
answer     : 증액률: 10퍼센트, 회의 날짜: 3월 5일
unsupported: ['3월', '5일']
notes      : ['근거에서 확인되지 않는 말이 있습니다: 3월, 5일']
```

모델이 질문에 끌려 근거에 없는 날짜를 답에 넣었고, 코드가 그것을 잡아 표시했다. 사용자는
`10퍼센트`(근거 있음)와 `3월 5일`(없음)을 구분할 수 있다.

근거만으로 답할 수 없을 때 모델이 스스로 물러서는 경우도 확인했다:

```
Q: "예산을 30퍼센트 증액으로 결정했다면서?"
answer     : 근거에서 찾지 못했습니다
status     : not_found | called: True
notes      : ['모델이 근거에서 답을 찾지 못했다고 했습니다']
```

## AC-4 — 모델이 없거나 주소가 로컬이 아니면 외부 전송 없음

비로컬 주소를 넣고 **소켓 연결을 가로채** 시도를 세었다:

```
=== AC-4: 주소가 로컬이 아니면 연결 시도 없이 503
HTTP 503 detail: 요약 서버는 이 컴퓨터 주소여야 합니다: https://api.example.com
                 — 전사문을 외부로 보내지 않습니다
연결 시도: []
```

모델을 끈 경우(`VT_SUMMARIZER=none`)도 503이고 `detail`에 사유가 온다. `tests/test_ask.py`의
`test_remote_model_url_is_refused_before_any_request`가 같은 검사를 단위 테스트로 고정한다.

## AC-5 — 근거가 없으면 모델을 부르지 않는다

```
### POST /jobs/550911/ask — "터키 여행 계획은 어떻게 됐어?"  HTTP 200
answer     : 근거에서 찾지 못했습니다.
status     : not_found | model: | called: False
evidence   : []
notes      : ['질문한 낱말이 기록에 없어 모델을 부르지 않았습니다']
```

`model`이 비어 있고 `model_called: false` — 모델을 부르지 않았다는 사실이 응답에 남는다.
`test_no_evidence_means_no_model_call`·`test_ask_endpoint_without_evidence_does_not_call_model`이
같은 규칙을 지킨다.

## 테스트

```bash
.venv/bin/python -m pytest tests/test_ask.py -q     # 35 passed
.venv/bin/python -m pytest -q                      # 342 passed
```

## 검증 중 고친 것

| 증상 | 원인 | 고침 |
|---|---|---|
| 문장형 질문에서 근거를 못 찾음 | `예산은`을 bigram AND로 찾아 `예산을`을 놓침 | 조사·어미(`_SUFFIX`·`_ENDING`)를 떼고 앞 두 음절로 찾음 |
| `정했`·`어땠` 같은 용언이 검색어로 남음 | 어미만 떼고 어간을 남김 | `_VERB_ENDING`으로 용언 어간을 버림 |
| `얼마로`가 값 질문인데 첫 근거가 인사말 | 겹친 낱말 수만 셈 | 값 질문(`_VALUE_QUESTION`)이면 숫자가 든 문장을 앞에 둠 |
| `not_found` 답이 `answered`로 옴 | 모델이 물러선 답을 상태에 반영하지 않음 | `_says_not_found`면 `status`를 `not_found`로 |
| 503이 근거 없음에도 나감 | 근거 검사가 모델 생성 뒤 | 근거 검사를 먼저 — 근거 없음은 모델 서버 상태와 무관 |

## 남은 범위

계약의 `exclude`대로 웹 채팅 화면은 이번 범위가 아니다. 화면은 후속 이슈에서 붙인다 —
API가 `answer`·`evidence`·`unsupported`·`status`를 모두 주므로 화면은 표시만 하면 된다.
