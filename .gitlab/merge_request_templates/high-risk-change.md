# Canonical High-risk Change Merge Request Template

## Primary Issue and Change Control
- Primary Issue: `#N`
- Effective Issue Contract revision: `<rN>`
- Issue binding freshness: `<current | stale | revalidate-required>`
- Change Control Record: `<canonical HCA ref>`
- Approval policy: `<inherited>`

## Authority Context
- Authority principal: `Human`
- Exercise mode: `<direct-human | human-delegated-agent | protected-service>`
- Decision actor: `<identity | none>`
- Human Change Authorization: `<ref>`
- Authorized Target Envelope: `<ref>`
- Target Resolution Evidence: `<ref>`
- Continuous Execution Envelope: `<ref>`
- Human Delegation / Decision Evidence: `<refs | none>`
- Authority freshness: `<current | stale | revalidate-required>`

A delegated actor exercises a Human-owned decision only inside the current delegation and exact target envelope. Validation, IV, Approval, Merge Authorization and Merge remain distinct.

## Lifecycle and Revision Binding
- MR revision: `<positive integer>`
- Source Head SHA / target_sha: `<40-hex SHA>`
- Base / merge-base SHA: `<40-hex SHA>`
- Review iteration: `<non-negative integer>`
- Lifecycle freshness: `<current | stale | revalidate-required>`
- Integration candidate SHA: `<40-hex SHA | none>`

## Classification and Inheritance
- Issue Type / Primary Component / Components: `<inherited>`
- Risk level: `high | critical`
- Override requested: `no | yes`
- Override reason / Human review: `<required when yes>`

## Change Summary
- Current state:
- Target state:
- Changed assets:
- Blast radius:
- Excluded scope:
- Compatibility impact:

## Acceptance Criteria Traceability
| Acceptance Criterion | Implementation | Verification | Evidence |
|---|---|---|---|
| AC-1 |  |  |  |

## Risk Assessment
- Failure modes:
- Security / authorization impact:
- Data integrity / availability impact:
- Residual risk after controls:

## Validation
| Check | Binding | Owner | Command or method | Result | Evidence |
|---|---|---|---|---|---|
| Focused validation | source-head |  |  | pending |  |
| Contract/body parity | body-contract |  |  | pending |  |
| Linked Issue freshness | issue-binding |  |  | pending |  |
| Security validation | source-head |  |  | pending |  |
| Rollback rehearsal | source-head |  |  | pending |  |
| Independent Verification | source-head | independent context |  | pending |  |
| Integration candidate validation | integration-candidate |  |  | not-run |  |

`not-run`, `blocked`, `stale`, `failed` and `passed` are preserved exactly. Aggregate success never substitutes for a required focused check.

## Review and Freshness
- Review state: `<not-started | in-review | changes-requested | approved | rejected | stale>`
- Review / approval basis SHA:
- Stale bindings / required revalidation:

## Deployment Plan
A repository change plan does not authorize Release or Deployment.
- Preconditions / ordered steps / abort conditions:

## Rollback and Recovery Plan
- Rollback trigger / steps:
- Recovery verification:
- Responsible owner:

## Evidence
- Exact-Head validation Evidence:
- Independent Verification Evidence:
- Rollback Evidence:
- CI / external verification:

## Canonical PR Contract
New or materially re-authored PR/MR snapshots use `pr-contract-v1.3.0`; v1.2.0 is historical-read compatibility only.

<!-- agent-workflow-contract:v1:start
{
  "schema_version": "1.3.0",
  "template_profile": "high-risk-change",
  "linked_issue": "<issue-id>",
  "authority_context": {
    "authority_principal": "human",
    "exercise_mode": "direct-human",
    "decision_actor": null,
    "hca_ref": "pending",
    "target_envelope_ref": "pending",
    "target_resolution_ref": "pending",
    "execution_envelope_ref": "pending",
    "delegation_ref": null,
    "decision_evidence_ref": null,
    "migration_authorization_ref": null,
    "upstream_authority_binding_ref": null,
    "freshness": "current"
  },
  "issue_binding": {"effective_semantic_revision": "r1", "freshness": "current"},
  "lifecycle_binding": {"pr_revision": 1, "predecessor_revision": null, "revision_kind": "baseline", "source_head_sha": "0000000000000000000000000000000000000000", "base_sha": "0000000000000000000000000000000000000000", "review_iteration": 0, "freshness": "current"},
  "target_sha": "0000000000000000000000000000000000000000",
  "change_targets": ["path/to/changed/file"],
  "inheritance": {"issue_type": "change", "primary_component": "core", "components": ["core"], "override_requested": false, "human_review": "not-required"},
  "acceptance_traceability": [{"criterion_id": "AC-1", "implementation": "implementation location", "verification": "verification method", "evidence": ["evidence reference"]}],
  "validation": [{"name": "focused validation", "binding": "source-head", "command": null, "result": "pending", "evidence": []}],
  "evidence": ["evidence reference or planned evidence"],
  "review": {"iteration": 0, "state": "not-started", "basis_sha": "0000000000000000000000000000000000000000", "approval_basis_sha": null},
  "risk": {"level": "high", "change_control": true, "deployment_plan": "repository materialization plan; no Deployment Authorization", "rollback_plan": "revert exact Head or merge commit", "recovery_plan": "restore prior qualified revision and revalidate", "independent_verification": "pending"},
  "merge": {"authorization": "pending", "authorization_basis_sha": null, "candidate_sha": null, "execution": "not-run", "merge_commit_sha": null},
  "reconciliation": {"state": "pending", "issue_completion_claimed": false},
  "human_decision": "pending"
}
agent-workflow-contract:v1:end -->

## Merge and Reconciliation
- Merge Authorization / basis SHA: `pending`
- Merge Execution: `not-run`
- Post-merge reconciliation: `pending`
- Issue completion claimed: `false`

## Human Decisions
- Authority principal: `Human`
- Exercise mode / actor:
- Delegation / Decision Evidence:
- Final decision: `pending`

Release/Deployment and production/runtime/UI activation are not implied by repository merge.

## Authoring Sufficiency
Applicable content must satisfy Presence, Specificity, Verifiability, Traceability, Completeness and Consistency. `non-empty != sufficient`.
