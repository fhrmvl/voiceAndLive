# Research Report — 음성전사 웹 서비스·논문 기능 구성과 무료 구현 후보

- Issue: #3 `[Research] docs: 음성전사 웹 서비스와 논문의 기능 구성을 조사해 무료 구현 후보를 정한다`
- Report identity: `voice-to-text-platform-survey@r1`
- 확인 시점(freshness): 2026-11-28 (웹 검색 결과와 각 저장소 README 기준)
- 무료 제약: 유료 API·유료 SaaS·유료 애드온을 후보에서 제외한다. 후보는 오픈소스 라이선스 또는 무료 등급만.

## Question

음성전사(voice-to-text) 웹 서비스와 학술 논문이 공통으로 갖는 기능 축은 무엇이며, 각 축을 유료 API 없이 오픈소스·무료 등급만으로 구현할 때 쓸 수 있는 후보 모델·라이브러리와 제약은 무엇인가?

## Scope

### Included

- 웹·오픈소스 서비스 5건의 기능 목록 비교: Speakr, Whisper-WebUI, AnySub(구 Whishper), Soniox Web SDK, PolyScript
- 화자 분리·STT 계열 보조 자료: WhisperX, Reverb, pyannote-audio 정리 글, Whisper 계열 GUI 비교 글, WhisperX 온라인
- 학술 자료 4건: E2E ASR Survey(IEEE/ACM TASLP 2023), webASR 2(Interspeech 2016), Turkish web ASR platform(ICHORA 2020), Informatics 2025 ASR 통합 리뷰
- 기능 축 12개 도출, 축별 무료 구현 후보와 제약, 후속 기능 이슈 매핑

### Excluded

- 유료 API·유료 SaaS의 성능 비교와 도입 판단(Soniox API 과금, Deepgram, AssemblyAI, OpenAI Audio/Chat API, DeepL·Google Translate API, 유료 협업 SaaS 구독)
- 제품 코드 구현과 아키텍처 확정
- WER 재현 벤치마크 등 성능 직접 측정

## Method

1. 웹 검색 4회로 서비스·도구 9건의 README와 기능 목록을 수집했다(음성 인식 웹 서비스 기능 구성 / 오픈소스 STT 기능 목록 / 화자 분리·STT 오픈소스 정리 / Whisper 계열 GUI 비교).
2. 학술 자료 4건의 초록과 구조 절을 읽어 서비스 기능이 어떤 기술 층에 대응하는지 교차 확인했다.
3. 수집한 기능 문장을 공통 축으로 묶어 12개 축을 만들고, 각 축에 대해 라이선스가 오픈소스이거나 무료 등급이 명확한 후보만 남겼다.
4. 유료 전용 후보는 「제외한 유료 후보」 절에 사유와 함께만 기록했다.
5. 각 축을 후속 기능 이슈 #4~#15에 1:1로 매핑했다.

## Evidence

| # | 출처 | 유형 | 핵심 근거 | 확인 |
| --- | --- | --- | --- | --- |
| 1 | https://github.com/murtaza-nasir/speakr | 서비스(AGPL-3.0) | 마이크·시스템·브라우저 탭 녹음, 파일 드래그, 전사→정리·검색·공유 노트, 완전 로컬 | 2026-11-28 |
| 2 | https://github.com/jhj0517/Whisper-WebUI | 도구(Apache-2.0) | 파일·유튜브·마이크 입력, SRT/VTT/txt, NLLB 번역, 화자 분리, Silero VAD, 엔진 선택(openai/whisper·faster-whisper·insanely-fast-whisper) | 2026-11-28 |
| 3 | https://github.com/pluja/anysub | 도구(AGPL-3.0) | 파형 타임라인 편집기·undo·자동저장, SRT/WebVTT/LRC/txt/JSON 내보내기, 재개 업로드, 검색 라이브러리, LibreTranslate/LLM 번역 | 2026-11-28 |
| 4 | https://github.com/soniox/speech-to-text-web | SDK(MIT, 아카이브됨) | 브라우저 마이크 캡처·실시간 스트리밍, 언어 식별·화자 분리·컨텍스트·엔드포인트 감지 구조 | 2026-11-28 |
| 5 | https://github.com/ConceptCodes/poly-script | 서비스(MIT) | 세그먼트 타임스탬프, SSE 진행률, 비동기 job·재시도, 번역 결합, 팀 접근제어 | 2026-11-28 |
| 6 | https://42jerrykim.github.io/post/2026-03-12-speaker-diarization-stt-open-source/ | 2차 정리 | Reverb(WeNet+pyannote), WhisperX(단어 타임스탬프+pyannote), pyannote-audio는 화자 분리 전용 툴킷 | 2026-11-28 |
| 7 | https://sablate.com/ko/blog/whisper-gui | 비교 글 | 엔진 차이(openai/whisper, faster-whisper, whisper.cpp), 가속(CUDA·Vulkan·Metal) | 2026-11-28 |
| 8 | https://doi.org/10.1109/taslp.2023.3328283 | 논문 | End-to-End ASR Survey: 완전 신경망 E2E 모델이 주류, 데이터 의존성 증가 | 2026-11-28 |
| 9 | https://www.isca-archive.org/interspeech_2016/hain16_interspeech.pdf | 논문 | webASR 2: RESTful 웹 ASR, 입력 메타데이터 활용, 전사·화자분리·정렬·번역으로 확장 | 2026-11-28 |
| 10 | https://doi.org/10.1109/hora49412.2020.9152920 | 논문 | 웹 서비스 기반 ASR 플랫폼: 마이크로서비스+REST+Docker, 브라우저/API 접근 | 2026-11-28 |
| 11 | https://doi.org/10.3390/informatics12040107 | 논문 | HMM→GMM→RNN→Transformer/Wav2Vec 2.0 진화, 의료·교육·기업 적용 | 2026-11-28 |
| 12 | https://developer.mozilla.org/ko/docs/Web/API/Web_Speech_API | 표준 문서 | 브라우저 내 SpeechRecognition(비동기 인식) 무료 사용 경로 | 2026-11-28 |

## Findings

### A. 논문이 말하는 구조 (서비스 기능의 기술 층)

- E2E ASR이 주류가 되면서 전사 엔진은 "음향+언어 모델 분리"보다 단일 신경망 모델로 통합됐고, 그 결과 **엔진 선택·모델 등급 선택**이 서비스 품질을 좌우하는 인터페이스가 된다(출처 8, 11).
- webASR 계열 연구는 웹 서비스의 기본 골격을 **REST API + 브라우저 UI + 비동기 job**으로 잡고, 여기에 **화자분리·정렬·번역**을 단계적으로 붙였다(출처 9). 이는 상용 도구들이 가진 기능 묶음과 같은 순서다.
- webASR 2는 사용자가 주는 **메타데이터(주제·화자 수 등)로 인식 성능을 높인다**고 보고한다(출처 9). 화자 수를 지정할 수 있게 하는 UI가 성능 항목이기도 하다는 근거다(→ #6).
- 웹 배포 구조는 마이크로서비스+REST+Docker가 표준적 선택으로 보고된다(출처 10). 다만 무료 제약에서는 이 구조를 로컬 컨테이너로 한정한다.

### B. 웹 서비스가 공통으로 갖는 기능 축 12개와 무료 후보

| # | 기능 축 | 서비스 근거 | 무료 후보(라이선스) | 제약 | 이슈 |
| --- | --- | --- | --- | --- | --- |
| 1 | 파일 업로드 전사 | 2, 3, 5 | faster-whisper(MIT), whisper.cpp(MIT), openai/whisper(MIT) | 모델 등급별 40MB~3GB 디스크, 긴 파일은 구간 분할 필요 | #4 |
| 2 | 실시간 마이크 스트리밍 | 2, 4 | faster-whisper 스트리밍, Silero VAD(MIT), Web Speech API(브라우저 기본) | Web Speech API는 브라우저·OS 구현에 의존하고 한국어 품질이 균일하지 않음 | #5 |
| 3 | 화자 다이어리제이션 | 4, 6 | pyannote-audio Community-1(MIT 코드, 모델 사용 조건 별도) | 무료 Hugging Face 토큰 필요, 겹침 발화에서 오류 증가 | #6 |
| 4 | 단어·구간 타임스탬프 | 2, 3, 6 | faster-whisper word_timestamps, wav2vec2 정렬(MIT/Apache-2.0) | 정렬 단계가 추가 시간·메모리를 씀 | #7 |
| 5 | 다국어·언어 자동검출 | 2, 4 | Whisper 다국어 가중치(MIT) | 저자원 언어 정확도 낮음, 혼합 발화 표기 흔들림 | #8 |
| 6 | 번역 | 2, 3 | NLLB-200(CC-BY-NC-4.0), LibreTranslate(AGPL-3.0, 자체 호스팅) | NLLB는 비상업 라이선스라 상업 배포 시 교체 필요, 자체 호스팅은 메모리 요구 | #9 |
| 7 | 전사 편집기 | 3, 6 | 자체 UI 구현(파형은 wavesurfer.js, MIT) | 자동 저장·undo·분할/병합 상태 모델을 직접 관리해야 함 | #10 |
| 8 | 다형식 내보내기 | 2, 3 | 자체 포맷터(SRT·VTT·TXT·JSON) | 형식별 타임스탬프 규칙과 인코딩 회귀 테스트 필요 | #11 |
| 9 | 라이브러리·검색 | 1, 3, 5 | SQLite FTS5(퍼블릭 도메인) | 한국어 형태소 처리 없이는 부분 일치 위주, 외부 검색엔진은 무료 제약에서 제외 | #12 |
| 10 | AI 요약·메타정보 | 1, 5 | llama.cpp(MIT), Ollama(MIT) + 소형 오픈 가중치 모델 | 요약 품질이 모델 크기에 종속, 60분 이상은 map-reduce 필요 | #13 |
| 11 | 저장소 연동·공유 | 1, 5 | Markdown/JSON 파일 export, 로컬 폴더·웹훅 | 유료 SaaS 구독·유료 애드온은 제외, 읽기 전용 공유는 자체 토큰 구현 | #14 |
| 12 | 엔진·장치 선택, 로컬 처리 | 2, 7 | faster-whisper·whisper.cpp·openai/whisper, CUDA/Metal/Vulkan | 장치별 빌드 차이, 첫 모델 다운로드만은 네트워크 필요 | #15 |

### C. 공통 축에서 빠진 것 (서비스마다 선택적인 기능)

- 유튜브 URL 직접 입력(yt-dlp, 무료)은 서비스 2·3에 있으나 핵심 축이 아니라 #4의 범위에서 제외했다.
- 배경음악 제거·음성만 분리(Whisper-WebUI의 submodel)는 #5·#6의 전처리 후보로 남겨 두고 별도 이슈화하지 않았다.
- 다중 사용자 과금·요금제(PolyScript)는 무료 제약과 충돌해 제외했다.

### D. 제외한 유료 후보

| 후보 | 제외 사유 |
| --- | --- |
| Soniox API(과금), Deepgram, AssemblyAI | 전사 API 호출이 계량 과금 |
| OpenAI Audio/Realtime API | 유료 API |
| OpenAI·Anthropic·Google Chat API | 요약(#13)에서 유료 호출 |
| DeepL, Google Translate API | 번역(#9)에서 유료 호출 |
| Notion API 유료 애드온·유료 협업 SaaS | #14의 무료 연동 경로로 대체 |
| 유료 GPU 임대·추론 서비스 | #15에서 로컬 장치만 사용 |

## Decision Output

1. 기능 축은 **12개**로 확정한다(위 표 B).
2. 후속 기능 이슈 매핑은 1:1이다: #4 파일 업로드, #5 실시간 마이크, #6 화자 분리, #7 타임스탬프, #8 다국어, #9 번역, #10 편집기, #11 내보내기, #12 라이브러리·검색, #13 요약, #14 저장소 연동, #15 엔진·장치 선택.
3. 각 이슈의 수용 기준에 "유료 키 없이 동작" 검증 항목을 넣는 방식으로 무료 제약을 강제한다.
4. 무료 후보의 기본값은 **faster-whisper(전사) + Silero VAD(구간) + pyannote Community-1(화자) + wav2vec2 정렬(타임스탬프)**로 제안한다. 이 제안은 채택 결정이 아니다.

## Limitations / Unverified

- WER·속도 수치는 각 저장소의 자기 보고이며 이 조사에서 재측정하지 않았다(`not-run`).
- NLLB-200의 CC-BY-NC-4.0은 비상업 조건이라 상업 배포 시 라이선스 재검토가 필요하다(확인 필요, `unverified`).
- pyannote 모델 가중치의 사용 조건은 코드 라이선스와 별개이며 Hugging Face 페이지 조건 확인이 필요하다(`unverified`).
- 한국어 검색 품질은 FTS5 토큰 처리 방식에 따라 크게 달라지며 실측하지 않았다(`not-run`).
- 웹 검색 결과 스니펫 기준으로 기능을 정리했으므로, 각 저장소의 최신 릴리스에서 기능이 바뀌었을 수 있다.

## Downstream Work

- 작업 단위: 기능 이슈 #4~#15 (각 이슈 계약의 AC가 검증 기준)
- 선행 조건: 이 보고서가 `develop`에 병합되고 Issue #3의 AC-1이 충족되면 #4부터 착수 가능
- 권한 경계: 이 보고서는 후보와 근거만 제공한다. 채택·구현 착수·릴리스 결정은 사람이 한다. Research 완료는 구현 권한이나 병합 권한을 만들지 않는다.
