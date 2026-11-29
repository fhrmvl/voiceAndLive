# 실사용 품질 검증 — 2026-11-29 (반복 환각·힌트 누수·보관함 오염)

사용자가 "전사를 했는데 왜 아무것도 없어?"라고 물은 데서 시작한 조사 기록이다.
원인은 셋이었고, 그중 둘은 버그였다.

- 환경: macOS arm64, Python 3.11, faster-whisper `tiny`, Silero VAD
- 자료: 21분 7초(1,267.5초) 한국어 통화 녹음 `통화 명진이형_261127_135039.m4a`

---

## 1. 증상과 원인

### 증상 A — "아무것도 없다"

전사는 **정상적으로 끝나 있었다**. 기록은 보관함에 있고 세그먼트 186개, 화자 2명, 14,588자였다.
보이지 않은 이유는 **화면이 첫 50건만 부르기 때문**이다.

```
GET /recordings?limit=50  →  total 58건, 화면 50건
통화 명진이형_…  목록에 있나: False
앞 5건: clip.wav, clip.wav, clip.wav, clip.wav, clip.wav
```

그 앞을 막고 있던 57건은 **테스트가 남긴 쓰레기 기록**이었다(`clip.wav`, "테스트 전사문",
`/tmp/voicetotext-data/`에 32KB 테스트 톤 폴더 57개). 테스트를 돌릴 때마다 늘어났다.

### 증상 B — 전사문이 읽을 수 없다

같은 기록의 전사문 22%가 반복이었다.

```
"Cloud Cloud Cloud Cloud Cloud …"            445회   (세그먼트 42개에서)
"Microsoft Teams, Microsoft Teams, …"        308회
"Google Meet"                                293회
```

`Google Meet`·`Microsoft Teams`는 **`DEFAULT_HINTS`에 들어 있던 어휘 힌트**다. 발화에 없던
힌트가 전사문에 그대로 찍혔다.

---

## 2. 고친 것

### (1) 테스트가 실제 보관함에 쓰지 못하게 (#2 요청)

원인이 둘이었다.

1. **`Settings`의 기본값이 import 시점에 고정**되어 있었다. `data_dir: str =
   os.environ.get("VT_DATA_DIR", "/tmp/voicetotext-data")`는 클래스가 정의될 때 한 번만
   평가되므로, 나중에 환경변수를 바꾸거나 테스트가 값을 넘겨도 무시됐다.
   → 필드마다 `default_factory=partial(_env/int/…, 이름, 기본값)`으로 바꿔 **인스턴스를 만들 때**
   읽게 했다.
2. **`tests/conftest.py`의 격리 픽스처에 `@`가 빠져** 있었다(`pytest.fixture(...)`를 데코레이터
   없이 정의). 한 번도 실행되지 않았고, 그동안 모든 테스트가 실제 `data_dir`에 썼다.

지금은 `@pytest.fixture(autouse=True)`로 `VT_DATA_DIR`·`VT_WORK_DIR`을 테스트마다 임시 폴더로
돌린다. `VT_NOTE_DIR`는 건드리지 않는다 — 비우면 `data_dir/notes`로 떨어지므로 data_dir만
돌리면 격리된다.

```bash
ls /tmp/voicetotext-data | wc -l      # 테스트 전
.venv/bin/python -m pytest -q         # 355 passed
ls /tmp/voicetotext-data | wc -l      # 테스트 후 — 같다
```

### (2) 반복 환각 (`src/voicetotext/repeats.py`)

세 겹으로 막는다.

| 층 | 무엇을 | 설정 |
|---|---|---|
| 디코딩 | 탐색 폭을 넓히고(`beam_size` 1→5) 앞 구간 문맥을 끊는다(`condition_on_previous_text` True→False) | `VT_BEAM_SIZE`, `VT_CONDITION_ON_PREVIOUS_TEXT` |
| 구간 재시도 | 반복이면 힌트 없이 엄한 임계값으로 한 번 더 돌려 나은 쪽을 쓴다 | `VT_REPEAT_RETRY_RATIO`(기본 0.5) |
| 문장 정리 | 그래도 남은 고리를 하나로 접는다(문장을 새로 쓰지 않는다) | `VT_STRIP_REPEATS` |

문장 정리는 **구(句) 단위 반복을 먼저** 접고 토큰 단위를 나중에 접는다. 순서를 바꾸면
`"Microsoft Teams"` 반복이 `"Microsoft"`만 남아 어중간한 꼬리가 생긴다. 한 번에 수렴하지
않는 경우가 있어 바뀌지 않을 때까지 되풀이한다(최대 4회).

실측 — 망가진 전사문(19,050자)에 그대로 적용:

| | 정리 전 | 정리 후 |
|---|---|---|
| 글자 수 | 19,050 | 4,414 |
| 반복 세그먼트(고유 토큰 비율 < 0.35) | 48 / 193 | **0 / 193** |

### (3) 힌트 누수 (`src/voicetotext/hints.py`·`hintpolicy.py`·`config.py`)

- **여러 단어 힌트를 못 잡던 버그**: `hint_dominated`가 토큰을 낱말 단위로 쪼개 힌트 문자열과
  비교했다. `"Microsoft Teams"`를 토큰 `"Microsoft"`·`"Teams"`와 비교하니 절대 일치하지 않았고,
  힌트가 문장을 100% 덮어도 "잠식 아님"으로 판정돼 재시도를 건너뛰었다.
  → 발화 토큰과 **힌트 구(句) 전체**를 비교하고, 낱말 단위 비율도 함께 본다(둘 중 하나면 잠식).
- **`pick`이 더 긴 쪽을 골랐다**: 망가진 힌트 결과가 더 길어서 그쪽이 선택됐다.
  → 힌트에 끌린 후보는 무조건 탈락시킨다.
- **기본 힌트 목록을 껐다**(`VT_LANGUAGE_HINTS` 기본값 `none`). 실사용에서 목록이 통째로 새어
  나왔기 때문이다. 영어 제품명이 실제로 자주 나오는 회의면 직접 켠다.

실측 — 같은 300초 구간(첫 구간, 깨끗한 대화), 옛 설정 vs 새 설정:

| | 옛(tiny·beam1·cond_prev·힌트) | 새(beam5·cond_prev 끔·힌트 없음) |
|---|---|---|
| 고유 토큰 비율 | 0.65 | **0.72** |
| `Microsoft Teams`/`Google Meet` | 0 / 0 | 0 / 0 |

힌트 제거 효과는 망가진 기록에서 더 분명하다(정리 후 잔존: `Microsoft Teams` 308 → 39회,
`Google Meet` 293 → 35회). 나머지는 문장 중간에 박힌 것이라 문장 정리로는 못 걷어낸다 —
그래서 **애초에 힌트를 넣지 않게** 기본값을 바꿨다.

### (4) 보관함 정리 (#1 요청)

테스트가 남긴 57건을 색인에서 지우고 폴더도 지웠다. **실제 기록 1건(`ec84912e…`)은 남겼다** —
파일명이 `clip.wav`가 아니고 세그먼트·화자·길이가 실제 통화로 확인됐다.

---

## 3. 남은 한계 (숨기지 않는다)

- **tiny 모델의 정확도 자체**는 이 작업으로 오르지 않았다. 같은 300초에서 고유율은 올랐지만
  받아쓰기 오류는 여전하다(`"경민터트"`, `"심리운 공개"`, `"수윤의 공유에만"`).
  정확도가 중요하면 `VT_MODEL_SIZE=small` 이상을 권한다 — 이번 범위에는 넣지 않았다.
- **화자 분리**는 `화자1`/`화자2`가 문장마다 뒤바뀌는 구간이 있다(첫 300초에서 `화자2`가 한 번만
  나오고 곧 `화자1`로 돌아감). embedding 경로의 군집화 한계이고 별도 과제다.
- **보관함 페이징**: 화면이 첫 50건만 부른다. 51번째부터는 화면에서 볼 수단이 없다 —
  이번에 고치지 않았다(이슈로 올릴 후보).
- **원본 m4a가 없다**: 재전사 검증은 남아 있던 `audio.wav`(40MB, 21분)로 했다.

## 4. 검증 명령

```bash
.venv/bin/python -m pytest -q                    # 355 passed
.venv/bin/python -m pytest tests/test_repeats.py -q
```
