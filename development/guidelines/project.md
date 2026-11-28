# Target Project Development Guideline Seed

이 문서는 Target Project의 project-local Development Guideline 시작점이다.

- Product Standard/Profile의 current authority를 silent override하지 않는다.
- Research, Architecture, Design 산출물은 각각 자신의 lifecycle과 adoption state를 유지한다.
- project-specific 기술·구조·검증 규칙은 이 파일 또는 Target가 추가한 guideline에서 명시적으로 관리한다.
- Target가 이 파일을 수정하는 것은 허용되지만 Product canonical source를 변경하지 않는다.
- 미확인 사실과 미실행 검증을 완료·통과로 기록하지 않는다.

## Authoring guides

- Research 산출물 작성을 위해서는 `../guides/research-reporting.md`를 따른다.
- Architecture 산출물 작성을 위해서는 `../guides/architecture-authoring.md`를 따른다.
- Design 산출물 작성을 위해서는 `../guides/design-authoring.md`를 따른다.
- Work Product materialization은 `../registry/work-product-catalog.json`의 applicability/companion disposition에 따라 결정되며, `tools/scaffolding/scaffold-development.py`로 생성한다.
