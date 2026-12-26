# #244: Upgrade temporalio/server and admin-tools 1.32.0 → 1.32.3 (security fixes)

**Design:** drafting

## Description

The engine's own Temporal runs `temporalio/server` and `temporalio/admin-tools` at 1.32.0 (`engine/infra/docker-compose.yml`,
three image lines). 1.32.1 to 1.32.3 are patch releases with security dependency fixes, Nexus completion request ID
validation and matching/backlog fixes. Both images are listed as `risky` in `.factory.toml` `[upgrade]`, so the
upgrade run never opens a PR for them. The change moves the three tags together to 1.32.3.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/infra/docker-compose.yml` | Modify | `temporal-schema`, `temporal` and `temporal-setup` images: 1.32.0 → 1.32.3 |

No rules file changes: `.factory.toml` keeps `risky`, so later minor/major moves still go through a person.

## Technical Design

Server and admin-tools must stay on one version: the one-shot `temporal-schema` service applies the schema the
admin-tools image ships, and the server expects it. Changing all three lines together keeps that true.

| Decision | Choice | Rationale |
|---|---|---|
| Target | 1.32.3, all three lines | The newest patch of the line in use; patch releases only. |
| Schema | No migration step | The one-shot schema service is idempotent and runs on every `up`; if 1.32.3 ships a newer schema version it applies it. The check below confirms none is expected. |
| Config / flow changes | None | `ValidateWorkerDeploymentVersionComputeConfig` (1.32.2) now needs namespace Write access; the engine does not call it (confirm with a grep of `runtime/` and `engine/`, below). Legacy Worker Versioning removal is 1.33, outside this change. |
| Risky list | Unchanged | The rule is about minors and migrations; this patch is checked by hand once, not by changing the rule. |

Build-time checks (the build agent reports each result in the PR):
1. `git diff v1.32.0...v1.32.3 -- schema/` in temporalio/temporal is empty (no new schema version directory). If it is
   not, stop and report: the upgrade then needs the backup and rollback plan of a schema change.
2. A grep of `runtime/` and `engine/` for `ValidateWorkerDeploymentVersionComputeConfig` and worker-deployment calls finds
   none that run without namespace Write access.
3. The three tags are identical after the edit.

Rollout (the person or the engine's machine, after merge; not part of the build): back up the `temporal-db` volume
(`pg_dumpall`), run `factory engine install`, check `temporal operator cluster health`, the UI and one flow run.
Rollback: restore the three tags and run `factory engine install` again (patch releases do not change the schema
incompatibly).

## Code Examples

```yaml
# engine/infra/docker-compose.yml  (three lines change; the rest of the file stays as is)
  temporal-schema:
    image: temporalio/admin-tools:1.32.3
  temporal:
    image: temporalio/server:1.32.3
  temporal-setup:
    image: temporalio/admin-tools:1.32.3
```

## Principles

- principles.reuse: the existing compose file and `factory engine install` path are reused; nothing new is built.
- principles.a-flow: the rollout is `factory engine install` (the engine's own path); no face changes state.
- principles.generic: a pin in the engine's compose file; no project domain named.
- principles.root-cause: the cause is outdated pins missing security fixes; the pin moves, no workaround.
- principles.simple: three tag edits in one file, no new code or test.
- principles.prior-art: the upstream release notes 1.32.1 to 1.32.3 and the `schema/` diff between the tags.
- principles.scales: no code path or load change; a patch release of the same server.
- principles.a-setting: no setting added; the image tag is a pin, not a behaviour value.
- principles.one-owner: the version lives only in `docker-compose.yml`; grep found no other owner.
- principles.one-pattern: the three Temporal images keep one version, as before.
- principles.decision-first: REVIEW.md opens with the verdict; no decision is needed from the principal.
- principles.no-magic-values: the tag is a chosen pin with its reason (security fixes, same line, schema diff check); the schema version is applied by the image.
- principles.code-over-agent: no agent step; the checks are a diff and a grep.

## Constraints & Verification

- Change only the three image tags; do not touch `postgres:16-alpine` or `temporalio/ui:2.60.1`.
- Do not edit `.factory.toml`.
- If the schema diff in check 1 is not empty, do not proceed: record it in the PR and report blocked.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | Compose pins agree | `tests/test_sfactory.py` | existing | Run the existing suite's compose-reading tests (`python3 -m unittest tests.test_sfactory`) to show the file still parses and is read as before. |

No new test: a version pin is data, and a test that restates the number would be a second owner of it. Proof of the
running server is the rollout check above, on the engine's machine.

## Implementation Checklist

1. Run the three build-time checks (schema diff, grep, tag equality) and note each result.
2. Modify `engine/infra/docker-compose.yml`: set the three Temporal images to 1.32.3.
3. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [ ] `engine/infra/docker-compose.yml` has `temporalio/server:1.32.3` and `temporalio/admin-tools:1.32.3` on all three lines, and no 1.32.0 remains.
- [ ] The PR states the result of the `schema/` diff between v1.32.0 and v1.32.3 (empty).
- [ ] `tests.test_sfactory` passes.

## Open Questions

- [ ] The release notes give no advisory IDs. Recommended: go on; the patch line carries only fixes and the notes name security fixes, so the pin is worth moving without IDs.
- [ ] Should the engine's rollout (backup, install, health, one flow run) be a flow step? Recommended: no, it is the existing `factory engine install` path; do it once after merge.
