# Open Core

Cortex is moving from the Business Source License to an **open-core** model:

- **Cortex Core**: everything an engineer needs to run governed agents in production, under the **Apache License 2.0**. Free to use, modify, self-host, and build on, commercially or not.
- **Cortex Enterprise**: hosting, plus the features that matter once many teams across an organization depend on Cortex, under a commercial license.

## The rule we hold ourselves to

**Nothing that is free today becomes paid.** Everything in this repository when the license changes stays in Core. Enterprise is made only of *new* work.

## What goes where

| Cortex Core (Apache 2.0) | Cortex Enterprise (commercial) |
|---|---|
| Agent registry, runtime, scheduling, versioning, recycle bin | **Hosted Cortex**: sign up and go, no servers |
| Consequence-aware authorization and authority profiles | **SAML SSO and SCIM** user provisioning |
| **Trust ladder** | **Agent discovery connectors**: find agents already running in other platforms |
| Human approvals (single-use, replay-proof) | **Compliance evidence packs**: exportable audit reports mapped to common frameworks |
| Tamper-evident attestation and audit log | **Org-wide admin**: policies applied across many workspaces at once |
| RBAC, workspaces, scoped API keys, Google/GitHub sign-in | Support with response-time commitments |
| Adaptive Runtime: fingerprinting, drift, routing, prediction | |
| Observability, SLOs, alerts, usage and budgets | |
| SDK, CLI, MCP server, plugins, integrations | |

## Repository layout after the change

```
cortex/            Apache 2.0 (LICENSE)
cortex/ee/         Commercial (ee/LICENSE); empty until Enterprise features ship
```

Core never imports from `ee/`. Enterprise features plug in through the existing plugin and hook system, so Core runs complete on its own.

## How the change happens

1. **This pull request** ships the trust ladder and cleanup under the current license. No licensing change.
2. **A separate pull request** replaces `LICENSE` with Apache 2.0, adds `NOTICE`, and creates `ee/` with a commercial license placeholder.

Step 2 is kept separate on purpose. Once a version is published under Apache 2.0, that grant cannot be withdrawn for that version, so it gets its own review and its own merge.

## What the current license already allows

Under the BSL's Additional Use Grant, anyone may already run Cortex in production. What they may not do is offer it to others as a hosted service. Each BSL version also converts to Apache 2.0 automatically on its Change Date (2030-08-31). The move to open core brings that date forward to now for Core.
