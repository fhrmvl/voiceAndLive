# New Target Project Initialization

## Target
- repository: `{{target_repository}}`
- initial revision: `{{target_initial_revision}}`

## Qualified Template
- template id: `{{template_id}}`
- exact revision: `{{template_revision}}`

## Initialization mode
`{{initialization_mode}}`

Allowed values:
- `copy-into-existing-target`
- `template-derived-project`

## Selection
- platform: `{{platform}}`
- execution variant: `{{execution_variant}}`
- consumers: `{{consumers}}`
- runtime: `{{runtime}}`
- development: `{{development}}`
- tools: `{{tools}}`

## Authorization
`{{authorization}}`

## Rollback
- rollback revision: `{{rollback_revision}}`

## Bootstrap boundary
Target initialization hands off to the installed root `BOOTSTRAP.md`. Bootstrap may create only `.agent-workflow/project.yaml` and `.agent-workflow/lock.yaml`. Operational Qualification, Release and Deployment are not implied.

## Verification
`{{verification}}`

## Completion
Initialization is complete only when Target materialization/provenance validation passes, the Bootstrap procedure completes with valid DC-6/DC-7, and post-Bootstrap read-back passes. Then STOP before Operational Qualification.
