# develop → main 통합 (2026-11-30)

develop의 26개 커밋(이슈 #17~#27)을 main으로 통합한다.

## 포함된 기능
- **#17** 전사 기록 자연어 질문(근거와 함께 답)
- **#18/#19** 품질 — 반복 환각·힌트 누수 차단, 기본 모델 small
- **#22** 실시간 전사(WS 스트리밍)
- **#23** 회의 중 실시간 LLM 대화(토큰 스트리밍)
- **auto-summary** 전사 완료 시 회의 정리 자동 생성
- **#20** 짧은 턴 화자 다수결 보정
- **#21** 고유명사 사전(등록·전사 반영·에코 누수 차단)
- **#25** 도입부 flip-flop 임베딩 판정 보정
- **#26** 발화 약한 고유명사 구제(후보 창 재전사)
- **#27** 회의 중 질문에 로컬 TTS 음성 답변

## 검증
- 테스트 `442 passed`(develop tip f4318ea)
- 이슈별 실측 문서: `docs/verification-issue-{17,20,21,23,25,26,27}.md`,
  `verification-auto-summary-2026-11-29.md`
- CI: develop 병합 시마다 `voice:text-api` + `workflow:issue-validation` 통과
