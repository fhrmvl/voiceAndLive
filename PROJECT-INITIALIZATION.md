# PROJECT INITIALIZATION — qualified Template to new Target Project

This procedure owns the Target-bound initialization handoff between a qualified reusable Template and the existing `BOOTSTRAP.md` procedure. It does not create a lifecycle stage and it does not redefine Bootstrap.

## Terminal boundary

```text
qualified reusable Template
→ Target Project Initialization
→ Initial Project Initialization Issue
→ BOOTSTRAP.md
→ bootstrap-complete
→ STOP
```

Operational Qualification, runtime activation, Release and Deployment are separate work.

## Step 1 — resolve exact identities

Fresh-read the Target repository identity, current Target revision, selected qualified Template identity/revision, platform/variant/consumer selection and current authorization. Do not infer these values from a checkout directory name.

Before mutation, bind an exact rollback revision for the Target.

## Step 2 — resolve exactly one initialization mode

### `copy-into-existing-target`

Use when a qualified Template and a separate new/minimal Target repository both exist.

Requirements:
- reconcile the Target tree before mutation;
- preserve the Target repository's `.git/**` metadata;
- never copy the Template repository's `.git/**` metadata;
- do not use destructive delete as an initialization shortcut;
- unexpected Target-owned files are `conflict|blocked`, not silent overwrite candidates;
- after materialization, workflow-owned Target content must match the qualified Template selection before Bootstrap.

### `template-derived-project`

Use when the Target repository was created directly from a qualified Template by a platform template/import/copy mechanism or equivalent proven derivation.

Requirements:
- prove the exact Template revision/provenance;
- do not recopy Template content;
- validate the already-materialized Target tree before Bootstrap.

Zero or multiple applicable modes is fail-closed.

## Step 3 — create the Initial Project Initialization Issue

Use the installed/platform-projected `project-initialization` Issue template. The Issue must bind:
- Target repository and exact initial revision;
- Template identity and exact qualified revision;
- initialization mode;
- platform, execution variant, consumers, runtime/development/tools selections;
- current authorization;
- rollback revision;
- Bootstrap boundary and verification route.

When the platform is reachable, create and bind this Issue before Target mutation. Issue creation does not itself authorize Target mutation.

## Step 4 — materialize only when required

For `copy-into-existing-target`, materialize the qualified Template content tree into the Target without transferring Template `.git/**`. Reconcile existing files explicitly; never silently delete or overwrite an unexpected Target-owned path.

For `template-derived-project`, no Template copy is performed.

## Step 5 — pre-Bootstrap validation

Before Bootstrap:
- `AGENTS.md`, `PROJECT-INITIALIZATION.md`, `BOOTSTRAP.md` and installed workflow assets are present;
- selected platform/consumer/development/tools/runtime surfaces match the qualified Template selection;
- source `AGENTS-T1.md|AGENTS-T2.md|AGENTS-T3.md` filenames are absent;
- `.agent-workflow/project.yaml` is absent;
- `.agent-workflow/lock.yaml` is absent;
- workflow-owned `product/**`, nested `dist/**`, and `.agent-workflow/development/**` leakage is absent.

Run the installed Target Project Initialization validator when available. A failed, blocked, not-run or validation-failed required validation is not success.

## Step 6 — handoff to BOOTSTRAP

Fresh-read the Target root `BOOTSTRAP.md` and execute it as the sole Bootstrap procedure. Bootstrap must create exactly:
- `.agent-workflow/project.yaml`;
- `.agent-workflow/lock.yaml`.

It must not modify the installed Template seed.

## Step 7 — bootstrap read-back and STOP

Validate DC-6/DC-7 with installed schemas and perform the Bootstrap cross-check required by `BOOTSTRAP.md`.

Only after both are valid may the state be `bootstrap-complete`.

Then STOP. Do not claim Operational Qualification, Release or Deployment.
