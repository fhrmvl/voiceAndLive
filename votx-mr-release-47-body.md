## 범위

`develop` → `main`. 이번 릴리즈에 들어가는 것 :

- **#47** — 자유대화(챗)에서 질문 형식이 있는 발화만 자동 질문으로(질문 게이트, 마지막 확정 발화만 질문으로). MR !58

#43·#44·#45·#46는 지난 릴리즈(!53, main 8b1dcdd)에 이미 들어 있습니다.

## 검증

- develop 파이프라인 #954 success(voice:text-api, workflow:issue-validation)
- 전체 테스트 612 passed
- 실서버 wss 확인 : 환율·경제 뉴스 명시 ask 정상, 옆 사람 말('아 맞다')은 자동 질문이 되지 않음

상세 : `docs/verification-issue-47.md`
