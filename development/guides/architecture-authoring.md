# Target Architecture Authoring Guide

이 가이드는 Target Project의 Architecture family(decision / foundation / invariants / traceability / view) 저술 규칙이다. Product가 제공하는 것은 구조적 표현(templates)과 검증 수단이며, architecture content는 Target이 소유한다.

## 저술 규칙

- Architecture Decision은 `architecture/architecture-decision.template.md` 구조를 사용하며 `architecture/decisions/`에 기록한다.
- Decision record가 없으면 foundation materialization을 시작하지 않는다.
- Foundation document는 `architecture/foundation/foundation-document.template.md` 구조를 사용하며 `architecture/foundation/`에 기록한다. foundation은 current coherent baseline의 projection이다.
- Invariants는 `architecture/invariants/architecture-invariants.template.yaml` 구조를 사용한다. invariant는 machine-checkable한 closed set이어야 한다(id, statement, check, closure).
- Traceability는 `architecture/traceability/architecture-traceability.template.yaml` 구조를 사용하며 decision → foundation → downstream realization 방향의 lineage를 기록한다.
- View는 `architecture/views/architecture-view.template.md` 구조를 사용하며 목적/audience-specific projection이다. view는 foundation을 대체하지 않는다.

## 상태 비등가

```text
decision recorded != foundation materialized != downstream realized
```

- Decision의 adoption state는 decision record 안의 Authority / Adoption State 섹션에서 명시한다.
- Invariant 위반 발견 시 affected lane을 fail-closed하고 silent reconciliation하지 않는다.
- 이 가이드와 templates는 authority가 아니다. architecture semantic authority는 Target의 decision record가 가진다.
