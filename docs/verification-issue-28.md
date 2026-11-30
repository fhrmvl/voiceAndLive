# Issue #28 검증 — say 음성이 소리를 못 내면 다른 음성을 쓴다

날짜: 2026-11-30 · 기종: Apple Silicon(M3), macOS arm64 ·
의존성: 시스템 say·afconvert(로컬, 무료)

## 구성

`src/voicetotext/tts.py`에 say **음성 탐지**를 넣는다(#27이 `VT_TTS_VOICE`를
직접 맞춰야 했던 한계를 해결).

- `VoiceProbe` — 언어별로 동작하는 say 음성을 **한 번만** 찾아 기억한다.
  - `list_say_voices(lang)`: `say -v ?`에서 언어 코드(`ko_`/`en_`)로 후보를 뽑는다.
  - `_probe_voice`: 후보마다 짧은 문장("안녕하세요. 음성 확인입니다.")을
    합성해 결과가 **16kHz WAV 8000바이트(약 0.25초) 이상**이면 "소리가 난다"고
    본다. 이 기종 실측: 고장 난 say 한국어 음성은 4800바이트(약 0.15초 침묵),
    정상은 수만 바이트(82688바이트). 임계 8000은 이 둘을 분명히 구분한다.
  - 성공(음성)은 무기한, 실패(모두 침묵)는 `PROBE_FAIL_TTL_S`(300초)만 기억.
    — 모든 음성이 침묵인 기종에서 매 합성마다 수 초씩 재탐지하지 않으면서도,
    나중에 음성 파일이 설치·수정되면 다시 시도한다.
- `build_tts`의 say 경로: `VT_TTS_VOICE`가 **있으면 그대로 쓰고(탐지 0건)**,
  없으면 `VoiceProbe.pick(텍스트 언어)`로 음성을 골라 합성한다.
  텍스트 언어는 한글 포함이면 `ko`, 아니면 `en`.
- 탐지 실패(어떤 음성도 침묵)는 기존과 같이 `TTSError` → 호출 경로(WS ask,
  REST /tts)가 `tts_error`로 떨어지고 **텍스트 답변(answer_done)은 유지**한다
  (#27 AC-2).

## AC 검증

### AC-1 — 지정한 음성이 빈 소리를 내면 다른 음성을 자동 시도

- 단위: `test_probe_picks_working_voice` — Eddy·Sandy가 침묵(4800바이트),
  Yuna가 정상(40000바이트)이면 `pick("ko") == "Yuna"`.
- **실측(실제 say, 이 기종)**: `VoiceProbe().pick("ko")` → **Yuna를 0.9초 만에
  고름**. `say -v ?`의 ko 후보는 9개이고 앞의 8개(Eddy, Flo, Grandma, Grandpa,
  Reed, Rocko, Sandy, Shelley)가 4800바이트 침묵이라 순서대로 건너뛰고 Yuna
  (9번째)에서 성공. 골라진 음성으로 "회의를 예산 검토로 시작했습니다." 합성
  → **82688바이트, RIFF=True**.

### AC-2 — VT_TTS_VOICE로 명시한 것은 탐지로 바꾸지 않음

- `test_probe_skips_when_voice_set` — `tts_voice="Eddy"`이면 탐지 경로에 안
  들어가고 Eddy만으로 합성(호출 1회, `calls == ["Eddy"]`). 침묵 여부와 무관하게
  운영자 선택을 그대로 따른다.

### AC-3 — 탐지는 한 번만, 실패는 기존 예외 경로로

- `test_probe_single_probe_cached` — 3회 합성에서 say 호출이
  `["Eddy", "Yuna", "Yuna", "Yuna", "Yuna"]`: 탐지 2회(Eddy→Yuna) + 본문 3회.
  두 번째·세 번째 합성에서 **재탐지 0건**.
- `test_probe_retry_after_fail_ttl` — 실패 후 TTL(0.01초) 안의 재시도는 바로
  실패(재탐지 0), TTL 만료 + 새 음성 "설치" 뒤에는 재탐지해서 찾는다.
- `test_probe_all_silence_fails_to_text` — 모든 음성이 침묵이면 `TTSError`
  (호출 경로가 텍스트 답변을 유지).
- 실측: 캐시된 `pick("ko")` 두 번째 호출 **0.0000초**(재탐지 0).

## 전체 테스트

`448 passed`(신규 6종: picks_working, skips_when_set, cached, all_silence,
fail_ttl, lang_from_text).

## 한계(숨기지 않음)

- **탐지는 "소리가 나면"까지** 시도한다 — 음질 판단은 안 한다. 침묵이 아닌
  작거나 나쁜 음성은 후보가 될 수 있다(화질 최적화는 #27·#28 공통 excluded).
- 첫 합성(탐지 실패 기종 제외)에 탐색 비용이 한 번 든다 — 이 기종 ko 기준
  8개 침묵 음성을 건너뛰는 데 0.9초(짧은 문장 합성 8회). 이후 합성은 0.
  다른 기종에서 동작하는 음성이 앞자리에 있으면 몇 분의 1초.
- `say`는 macOS 전용이라 이 플랫폼에서 검증했다 — 다른 OS는 `VT_TTS_URL`
  (로컬 TTS 서버) 경로를 쓴다(#27 설계, 탐지는 say 전용이라 영향 없음).
- 언어 판별은 한글 포함 여부 1단계다 — 한국어 답변이 영어 음성으로 합성될
  일은 없고, 반대로(영어 문장에 한국어 음성을 쓰는) 자연스러움은 #28 범위 밖.
