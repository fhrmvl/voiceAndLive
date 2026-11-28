# Issue #9 검증 기록 — 전사문 번역(NLLB-200·LibreTranslate)

- 검증 시각: 2026-11-28
- 환경: macOS arm64, Python 3.11.15, faster-whisper 1.2.1(base, cpu), transformers 5.24.1,
  torch 2.15.0, Docker 29.4.3(LibreTranslate latest, `--load-only ko,en`)
- 모델: `facebook/nllb-200-distilled-600M`(CC-BY-NC, 로컬 실행), LibreTranslate(AGPL, 자체 호스팅)
- 샘플: `/tmp/ko-meeting.wav`(한국어 4문장, `say` Yuna), `/tmp/two-speaker.wav`(영어 6발화, 두 화자)

## 검증 항목과 결과

| AC | 내용 | 결과 |
|---|---|---|
| AC-1 | 세그먼트 수 유지·`translated_text` 존재 | 통과 (1개·6개 모두 원문과 수가 같고 빈 번역 0건) |
| AC-2 | 번역 후 `start`·`end`가 원문과 동일 | 통과 (6세그먼트 비교, 차이 0건) |
| AC-3 | NLLB ↔ LibreTranslate 설정만으로 교체 | 통과 (`translator` 값과 결과가 함께 바뀜) |
| AC-4 | 유료 API 없이 동작 (외부 연결 0건) | 통과 (전사·번역 전체에서 외부 연결 시도 0건) |

## AC-1·AC-2 실측 (영어 6발화 → 한국어, 화자 라벨 포함)

```
[0.03~2.14] 민수   Hello, today's video is about to start.        → 안녕하세요, 오늘 비디오가 시작될 것입니다.
[3.36~5.30] 지영   Yes, I will share the document first.          → 네, 먼저 문서를 공유해 드리겠습니다.
[6.11~7.94] 민수   What happened to the present?                  → 현재가 어떻게 되었을까요?
[8.74~10.48] 지영  It increased a little since last week.         → 지난주부터 조금씩 증가했습니다.
[11.42~13.30] 민수 Then, let's check it out again.                → 그럼 다시 확인해 보죠
[14.34~15.58] 지영 Sounds good to see you then.                   → 그럼 만나서 반가워요

세그먼트 수 유지 True, 시각 유지 True, 화자 이름 True, 번역문 모두 있음 True
```

`start`·`end`는 번역 과정에서 손대지 않고 원문 세그먼트 값을 그대로 옮긴다. 그래서
자막(`export/srt`)과 편집 기능이 같은 시각을 본다.

## AC-3 번역기 교체

같은 한국어 전사문(1세그먼트)을 두 번역기로 처리했다. 설정만 바꿨다
(`VT_TRANSLATOR=nllb` → `VT_TRANSLATOR=libretranslate`).

| 번역기 | 준비 | 응답 시간 | 결과 |
|---|---|---|---|
| `nllb` | 로컬 모델(첫 호출에 로딩 ~185s, 이후 0.8s) | 5.3~5.9s(로딩 포함) | `translator: "nllb"` |
| `libretranslate` | `docker run … --load-only ko,en` | 0.2~0.6s | `translator: "libretranslate"` |

```
ko:    안녕하세요. 오늘 회의를 시작하겠습니다. 내 자료 먼저 공유 드릴게요. …
nllb:  Hello. I'm going to start the meeting today, and I'm going to share my data first, …
libre: Hello. We will start meeting today. I will share my data first. …
```

두 번역기 모두 세그먼트 수와 시각을 유지했다. 품질은 NLLB가 문장 연결이 자연스럽고,
LibreTranslate는 문장을 따로 끊어 옮기는 경향이 있었다(둘 다 뜻은 전달).

## AC-4 로컬·무료

전사·번역 전체에서 `socket.socket.connect`를 가로채 외부 주소 연결 시도를 셌다.

```
외부 연결 시도 0건 (모델 캐시만 사용): 통과
```

### 검증 중 찾은 결함 — 오프라인 보장이 깨져 있었다

`local_files_only=True`만 주면 된다고 보고 첫 e2e를 돌렸는데 **외부 연결 1건**이 잡혔다.
스택을 따라가 보니 `transformers`가 `.bin` 가중치를 읽은 뒤 **백그라운드 스레드**에서
safetensors 변환 PR을 만들려고 `huggingface_hub.model_info` → HF API(443)를 호출하고 있었다
(`transformers/safetensors_conversion.py: auto_conversion`). 이 스레드는 실패해도 조용히
넘어가므로 결과만 보면 알 수 없다.

`HF_HUB_OFFLINE=1`만으로는 부족했다. `huggingface_hub`가 이 값을 **모듈을 불러올 때**
상수(`HF_HUB_OFFLINE`)로 굳히기 때문에, 이미 import된 뒤에 세팅하면 늦다.
그래서 `enable_offline_mode()`가 세 스위치를 함께 세운다.

- `HF_HUB_OFFLINE=1` — HTTP 세션이 요청 전에 거절
- `TRANSFORMERS_OFFLINE=1` — 같은 뜻의 transformers 쪽 이름
- `DISABLE_SAFETENSORS_CONVERSION=1` — 변환 스레드를 **호출할 때** 확인하는 스위치라
  import 순서와 무관하게 막힌다

고친 뒤 같은 측정에서 **0건**이 됐다. 이 동작은 `tests/test_translate.py`의
`test_offline_mode_sets_hub_switches`가 고정한다.

## 세그먼트가 없는 작업

단어 시각이 없어 `segments`가 빈 작업(전사문만 있는 경우)은 전사문 전체를 한 항목으로
번역한다. 빈 번역 결과를 주지 않는다.

## 실패 처리

| 상황 | 응답 |
|---|---|
| 지원하지 않는 언어(`fr`) | `422` |
| `target` 누락 | `422` |
| 원문과 대상이 같음 | `422` (모델을 돌리지 않는다) |
| 원문 언어를 알 수 없음(검출값 없음) | `503` — `source`를 지정하라고 안내 |
| 모델·서버 없음 | `503` |
| 아직 전사 중 / 실패한 작업 | `409` |

## 회귀 테스트

```
154 passed
```

`tests/test_translate.py`(32개)가 AC-1(수 유지·`translated_text`·배치 분할)·AC-2(시각 동일)·
AC-3(설정 교체·LibreTranslate 요청 본문·응답 형태)·AC-4(오프라인 스위치)를 가짜 번역기로
검사하고, 실제 모델 검증은 이 문서의 e2e 결과로 남겼다.
