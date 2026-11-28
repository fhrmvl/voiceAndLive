# Target Research Reporting Guide

이 가이드는 Target Project의 Research 산출물 저술 규칙이다. `research/` 산출물은 Target-local authority이며, Product seed는 첫 작업을 시작할 수 있는 표현과 검증 수단만 제공한다.

## 배치

- Issue와 연결된 Research의 working/source 산출물은 `development/research/GH-<이슈 번호>-<슬러그>/` 아래에 둔다(예: `sources/`, `working/`).
- integrated Final Research Report는 `development/research/reports/GH-<이슈 번호>-<슬러그>-final.md`에 쓴다.
- Issue 번호가 없는 Research는 위 두 규칙을 적용하지 않고 `development/research/**` 아래에 둔다.

## 저술 규칙

- Research Report는 `development/research/research-report.template.md` 구조를 사용한다.
- Question/Scope/Method/Evidence/Findings/Decision Output/Limitations/Downstream Work 섹션은 생략하지 않는다.
- Evidence에는 source identity와 freshness(확인 시점)를 함께 기록한다.
- 확인되지 않은 사실은 `unverified`로, 실행하지 않은 검사는 `not-run`으로 구분한다. completed/passed로 기록하지 않는다.
- Research completed는 adoption을 자동 생성하지 않는다. Decision Output은 downstream work에 전달되는 제안일 뿐 authority가 아니다.

## 상태 비등가

```text
Research completed != reviewed != adopted != implementation-authorized
```

- Research 결과의 adoption은 Target의 별도 decision record가 필요하다.
- Research artifact의 rename/copy/location 변경은 lifecycle state를 변경하지 않는다.
