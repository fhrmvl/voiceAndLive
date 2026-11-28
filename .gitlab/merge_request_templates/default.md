# Canonical Standard Merge Request Template

## Primary Issue
- Primary Issue: `#N`
- Effective Issue Contract revision: `<rN>`
- Issue binding freshness: `<current | stale | revalidate-required>`

## Authority Context
- Authority principal: `Human`
- Exercise mode: `<direct-human | human-delegated-agent | protected-service>`
- Decision actor: `<identity | none>`
- Human Change Authorization: `<ref>`
- Authorized Target Envelope: `<ref>`
- Target Resolution Evidence: `<ref | none>`
- Continuous Execution Envelope: `<ref>`
- Human Delegation / Decision Evidence: `<refs | none>`
- Authority freshness: `<current | stale | revalidate-required>`

Ownership, Change Authorization, Approval, Merge Authorization and Merge are not inherited from the Issue. Delegation preserves Human principal and must cover the exact decision class, repository, scope and current revision.

## Lifecycle and Revision Binding
- MR revision: `<positive integer>`
- Source Head SHA / target_sha: `<40-hex SHA>`
- Base SHA: `<40-hex SHA>`
- Merge-base SHA: `<40-hex SHA | unavailable>`
- Review iteration: `<non-negative integer>`
- Lifecycle freshness: `<current | stale | revalidate-required>`
- Integration candidate SHA: `<40-hex SHA | none>`

## Classification
- Issue Type: `<inherited>`
- Primary Component: `<inherited>`
- Components: `<inherited list>`
- Override requested: `no | yes`
- Override reason / Human review: `<required when yes>`

## Change Summary
- Current state:
- Target state:
- Changed assets:
- Excluded scope:
- Compatibility impact:

## Acceptance Criteria Traceability
| Acceptance Criterion | Implementation | Verification | Evidence |
|---|---|---|---|
| AC-1 |  |  |  |

## Validation
| Check | Binding | Command or method | Result | Evidence |
|---|---|---|---|---|
| Focused validation | source-head |  | pending |  |
| Contract/body parity | body-contract |  | pending |  |
| Linked Issue freshness | issue-binding |  | pending |  |
| Independent Verification, when required | source-head |  | pending |  |
| Integration candidate validation | integration-candidate |  | not-run |  |

Report exact `passed | failed | blocked | not-run | stale` states. Aggregate success never replaces an applicable focused validator.

## Review and Freshness
- Review state: `<not-started | in-review | changes-requested | approved | rejected | stale>`
- Review basis Head SHA: `<40-hex SHA>`
- Approval basis Head SHA: `<40-hex SHA | none>`
- Stale bindings / revalidation:

## Risk and Compatibility
- Risk level: `<inherited>`
- Change Control required: `<true | false>`
- Security / operational / compatibility impact:

## Recovery
- Revert or recovery method:
- Preconditions:
- Recovery verification:

## Evidence
- Exact-Head Evidence:
- CI / external verification:
- Independent Verification, when required:

## Canonical PR Contract
New or materially re-authored PR/MR snapshots use `pr-contract-v1.3.0`. Version `1.2.0` is historical-read compatibility only.

<!-- agent-workflow-contract:v1:start
{
  "schema_version": "1.3.0",
  "template_profile": "standard",
  "linked_issue": "<issue-id>",
  "authority_context": {
    "authority_principal": "human",
    "exercise_mode": "direct-human",
    "decision_actor": null,
    "hca_ref": "pending",
    "target_envelope_ref": "pending",
    "target_resolution_ref": null,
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
  "inheritance": {"issue_type": "docs", "primary_component": "docs", "components": ["docs"], "override_requested": false, "human_review": "not-required"},
  "acceptance_traceability": [{"criterion_id": "AC-1", "implementation": "implementation location", "verification": "verification method", "evidence": ["evidence reference"]}],
  "validation": [{"name": "focused validation", "binding": "source-head", "command": null, "result": "pending", "evidence": []}],
  "evidence": ["evidence reference or planned evidence"],
  "review": {"iteration": 0, "state": "not-started", "basis_sha": "0000000000000000000000000000000000000000", "approval_basis_sha": null},
  "risk": {"level": "medium", "change_control": true},
  "merge": {"authorization": "pending", "authorization_basis_sha": null, "candidate_sha": null, "execution": "not-run", "merge_commit_sha": null},
  "reconciliation": {"state": "pending", "issue_completion_claimed": false},
  "human_decision": "pending"
}
agent-workflow-contract:v1:end -->

## Merge and Reconciliation
- Merge Authorization: `pending`
- Authorization basis SHA: `<40-hex SHA | none>`
- Merge Execution: `not-run`
- Post-merge reconciliation: `pending`
- Issue completion claimed: `false`

## Human Decisions
- Authority principal: `Human`
- Exercise mode / decision actor:
- Delegation / Decision Evidence:
- State: `pending`

CI, Validation, IV, Review, Approval, Merge Authorization, Merge and Issue completion are distinct lifecycle states. Release/Deployment is not implied.

## Authoring Sufficiency
Applicable content must satisfy Presence, Specificity, Verifiability, Traceability, Completeness and Consistency. `non-empty != sufficient`.
