# BOOTSTRAP — target-local DC-6/DC-7 generation

이 문서는 Workflow Distribution을 설치한 Target Project에서 **bootstrap**을 수행하기 위한 절차다. Bootstrap은 installed distribution의 identity를 target-local binding/lock으로 resolve하는 sub-procedure이며, DeploymentTransaction → OperationalInstance transition의 sub-step이다.

## 범위와 경계

- Bootstrap은 정확히 두 파일을 생성한다: `.agent-workflow/project.yaml` (DC-6 project binding)과 `.agent-workflow/lock.yaml` (DC-7 resolved project lock).
- Bootstrap은 installed `.agent-workflow/**`의 다른 어떤 파일도 수정하지 않는다.
- Bootstrap은 selected `development/**` 또는 `tools/**` seed를 생성·수정하지 않는다. 이 surface들은 TemplateProvisioningPlan에서 선택되어 설치된 경우 그 상태 그대로 보존된다.
- Installed `development/**`와 `tools/**`는 각각 등록된 Product-owned Target surface에서 온 seed이며, Target Project 생성 이후 project-local governance 아래 수정·확장될 수 있다. 그 수정은 bootstrap transaction과 별개다.
- Bootstrap은 Product semantic authority를 생성하지 않는다. Installed distribution과 이 문서의 절차가 boundary다.
- Bootstrap 완료는 OperationalInstance qualification이 아니다. Read-back과 operational qualification은 서로 다른 상태다.

## 입력 (installed distribution에서 exact read-back)

`distribution-manifest.json`에서 다음을 exact하게 읽는다 (추측 금지):

- `release_version`
- `source_revision`
- `distribution_digest`
- `enabled_consumer_surfaces`
- `project_binding.bootstrap_entry` (이 문서)

값이 missing/invalid이면 fail closed한다.

Template가 `development/**` 또는 `tools/**`를 포함하는지 여부는 Bootstrap 입력이 아니다. 해당 선택은 Bootstrap 전에 수행된 TemplateProvisioningPlan의 독립 selection axis다.

## No-overwrite check

`.agent-workflow/project.yaml` 또는 `.agent-workflow/lock.yaml` 중 이미 존재하는 파일이 있으면 bootstrap을 중단한다 (silent overwrite 금지). 재생성은 explicit human re-bootstrap 결정 후에만 수행한다.

## Step 1 — DC-6 project binding (`.agent-workflow/project.yaml`)

`.agent-workflow/schemas/project-binding.schema.json` (DC-6)을 만족하는 문서를 작성한다.

```json
{
  "binding_type": "project-binding",
  "project_id": "<target-project-id>",
  "sources": [
    {
      "scope_class": "project",
      "source_id": "workflow",
      "selector": {"kind": "manifest-digest", "value": "<distribution_digest>"}
    }
  ],
  "consumers": ["<enabled_consumer_surfaces of the installed manifest, sorted>"]
}
```

- `project_id`는 target identity에서 resolve한 값으로, schema pattern `^[a-z0-9][a-z0-9._-]*$`을 만족해야 한다.
- `selector.value`는 distribution manifest의 exact `distribution_digest`다.
- `consumers`는 manifest의 `enabled_consumer_surfaces` 값이며 각각 pattern `^[a-z0-9][a-z0-9._-]*$`을 만족해야 한다.
- 파일은 `.yaml` 이름으로 저장되되 내용은 strict JSON 문서로 기록한다 (YAML 호환).

`binding_digest`는 이 DC-6 문서의 canonical digest다.

```text
canonical_json(doc) = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
binding_digest = "sha256:" + hexdigest(sha256(canonical_json(doc)))
```

## Step 2 — DC-7 resolved project lock (`.agent-workflow/lock.yaml`)

`.agent-workflow/schemas/resolved-project-lock.schema.json` (DC-7)을 만족하는 문서를 작성한다.

```json
{
  "lock_type": "resolved-project-lock",
  "project_id": "<DC-6과 동일한 project_id>",
  "binding_digest": "<Step 1 binding_digest>",
  "resolver": {"id": "bootstrap", "version": "1.0.0"},
  "sources": [
    {
      "scope_class": "project",
      "source_id": "workflow",
      "release_version": "<release_version>",
      "source_revision": "<source_revision>",
      "manifest_digest": "<distribution_digest>"
    }
  ],
  "resources": []
}
```

`lock_digest`는 `lock_digest` 필드를 제외한 DC-7 문서의 canonical digest다.

```text
lock_digest = "sha256:" + hexdigest(sha256(canonical_json(doc_minus_lock_digest)))
```

계산된 값을 `lock_digest` 필드에 적어서 문서를 완성한다.

## Step 3 — fail-closed schema validation

두 문서를 각 installed schema(`.agent-workflow/schemas/project-binding.schema.json`, `.agent-workflow/schemas/resolved-project-lock.schema.json`)로 검증한다.

- `.agent-workflow/scripts/requirements.txt`의 dependency(`jsonschema`)가 이용 가능하면 JSON Schema 2020-12 검증으로 검증한다.
- dependency가 이용 불가능하면 해당 schema의 required/const/enum/pattern/additionalProperties 규칙을 구조적으로 검증한다.
- 검증 실행 자체가 불가능하거나 검증을 실패하면 fail closed한다. Partial state를 성공으로 보고하지 않는다.

## Step 4 — cross-check

다음이 모두 성립해야 Step 4를 통과하며 상태는 **bootstrap-complete**다.

- DC-6과 DC-7이 모두 존재하며 schema-valid
- DC-7 `binding_digest` == DC-6 문서의 canonical digest
- DC-7 `lock_digest` == `lock_digest` 제외 DC-7 문서의 canonical digest
- DC-7 `sources[0].manifest_digest` == distribution manifest `distribution_digest`
- DC-7 `sources[0].source_revision` == distribution manifest `source_revision`
- DC-7 `sources[0].release_version` == distribution manifest `release_version`
- DC-6과 DC-7의 `project_id`가 일치
- `BOOTSTRAP.md`와 `distribution-manifest.json`이 project root에 존재

하나라도 missing/invalid이면 **bootstrap-required** 상태다. Partial bootstrap(하나만 valid)은 bootstrap-complete가 아니다.

`bootstrap-complete`는 OperationalInstance qualification 또는 operational-ready 판정을 의미하지 않는다. Operational qualification(bootstrap 이후의 installed state read-back·qualification)은 이 절차의 책임이 아니라 별도 lifecycle이다. AGENTS variant selection·Template provisioning·runtime/MCP qualification도 이 절차의 책임이 아니다.

## Prohibitions

- silent overwrite: 기존 DC-6/DC-7 위에 덮어쓰지 않는다.
- inference: manifest 또는 target identity에서 확인되지 않은 identity 값을 발명하지 않는다.
- scope expansion: 두 bootstrap 파일 외의 installed asset을 수정하지 않는다.
- selected surface mutation: bootstrap transaction으로 `development/**`, `tools/**` 또는 그 밖의 installed seed를 수정하지 않는다.
- state conflation: bootstrap 완료를 OperationalInstance qualification, deployment 완료 또는 Product authority로 승격하지 않는다.
