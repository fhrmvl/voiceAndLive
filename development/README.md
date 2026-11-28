# Target Development Surface

이 디렉터리는 Workflow Distribution이 Target Project에 제공하는 **Target-facing development seed**의 canonical Product source다.

## Responsibility

- construction repository의 `development/**`를 복사하지 않는다.
- Distribution에서는 `development/**`로 materialize되며 TemplateProvisioningPlan에서 `development=true`일 때만 Template에 포함된다.
- Template/Target 생성 후 이 namespace의 project-specific 산출물은 Target가 소유하고 수정·확장한다.
- Product가 제공하는 것은 첫 Research/Architecture/Design 작업을 시작할 수 있는 minimum seed다.
- Distribution Presence와 Template Inclusion은 별개다.

## Minimum seed

```text
development/
├── README.md
├── registry/development.yaml
├── registry/work-product-catalog.json
├── profiles/project.yaml
├── guidelines/project.md
├── guides/research-reporting.md
├── guides/architecture-authoring.md
├── guides/design-authoring.md
├── research/research-report.template.md
├── architecture/architecture-decision.template.md
├── architecture/foundation/foundation-document.template.md
├── architecture/invariants/architecture-invariants.template.yaml
├── architecture/traceability/architecture-traceability.template.yaml
├── architecture/views/architecture-view.template.md
└── design/design-specification.template.md
```

빈 디렉터리 또는 README-only 상태는 qualified development surface가 아니다.

## Work Product Catalog

`registry/work-product-catalog.json`은 Target-facing authoring capability의 machine-readable closed-world owner다.

- seed의 전체 required inventory를 소유하며, `target-surface-registry.json`의 `required_files`는 이 catalog required set의 strict subset으로 유지된다.
- 각 Work Product는 exactly-one applicability disposition과 explicit companion disposition을 가진다. silent companion omission은 허용되지 않는다.
- Template/Target 생성 후 이 catalog는 Target-local Development authority 아래 project-specific Work Product로 확장·수정할 수 있다. 이 수정은 Product canonical source를 변경하지 않는다.

## Mutability boundary

Product source와 qualified Distribution은 seed provenance를 소유한다. Template에서 Target Project가 생성된 뒤 `development/**`는 Target-local Development authority 아래 project-specific 내용으로 수정할 수 있다. 이 수정은 Product canonical source를 변경하지 않는다.
