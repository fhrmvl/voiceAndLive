# Target Design Authoring Guide

이 가이드는 Target Project의 Design 산출물 저술 규칙이다. `design/` 산출물은 Target-local authority이며, Product seed는 저술 표현과 검증 수단만 제공한다.

## 저술 규칙

- Design Specification은 `design/design-specification.template.md` 구조를 사용한다.
- Objective/Inputs · Authority/Proposed Design/Interfaces · Data · Behavior/Risks · Rollback/Verification/State 섹션은 생략하지 않는다.
- Inputs · Authority에는 적용되는 architecture decision, constraints, current source identity를 명시한다.
- Design은 architecture decision을 silent override하지 않는다. conflict가 있으면 design 상태는 blocked가 된다.
- Verification 섹션의 검사가 실행되지 않았다면 State는 final이 될 수 없다.

## 상태 비등가

```text
draft != reviewed != final
final(design) != implementation-authorized
```

- State 값은 `draft | reviewed | final` 중 하나이며, final은 authorized decision에 근거한다.
- Design artifact의 rename/copy/location 변경은 lifecycle state를 변경하지 않는다.
