# Cortex Memory Foundations v1

Cortex is a developer-first memory API for agents and AI applications. This preview adds version history, rollback and manual snapshots to the Experience v1 backend.

## Get started

Use the feature branch (depends on feat/experience-v1 and PR #5):

    cd ~/cortex
    git fetch origin
    git switch feat/memory-foundations-v1
    source .venv/bin/activate
    python -m pip install -r requirements.txt
    python migrate.py
    python cortex.py

Open http://localhost:3000/experience with your existing Cortex login. In Memory, click History on an entry to view revisions and roll back. Use Snapshots in the sidebar for named restore points.

## Authenticated API

Every route uses the existing Cortex Experience API key and owner-scoped records.

| Method | Route | Scope | Purpose |
| --- | --- | --- | --- |
| GET | /api/v1/experience/memories/{id}/history | experience:read | Inspect memory revisions |
| POST | /api/v1/experience/memories/{id}/restore | experience:write | Restore one version |
| GET | /api/v1/experience/snapshots | experience:read | List restore points |
| POST | /api/v1/experience/snapshots | experience:write | Save current memory snapshot |
| POST | /api/v1/experience/snapshots/{id}/restore | experience:write | Restore matching memories safely |

Create a manual snapshot:

    curl -X POST http://127.0.0.1:3000/api/v1/experience/snapshots \
      -H "Authorization: Bearer $CORTEX_API_KEY" \
      -H "Content-Type: application/json" \
      -d '{"label":"Before backend conventions update"}'

Restore an earlier memory version:

    curl -X POST http://127.0.0.1:3000/api/v1/experience/memories/MEMORY_ID/restore \
      -H "Authorization: Bearer $CORTEX_API_KEY" \
      -H "Content-Type: application/json" \
      -d '{"version":1,"confirm":true}'

Restore a saved snapshot:

    curl -X POST http://127.0.0.1:3000/api/v1/experience/snapshots/SNAPSHOT_ID/restore \
      -H "Authorization: Bearer $CORTEX_API_KEY" \
      -H "Content-Type: application/json" \
      -d '{"confirm":true}'

## Python client and Claude Code

The existing provider-neutral CortexExperienceClient now includes:

    from cortex_experience_client import CortexExperienceClient

    cx = CortexExperienceClient()
    versions = cx.memory_history("MEMORY_ID")
    cx.create_snapshot("Before migration")
    cx.list_snapshots()
    cx.restore_memory("MEMORY_ID", 1, confirm=True)

The existing Claude Code /cortex skill and MCP connector support memory history, named snapshots, and explicitly approved restores. Importantly, the MCP bridge cannot silently modify memory history: restore/create tools require user confirmation.

## Safety and limitations

- Restoring changed memory creates a new revision, resets verification, and disables training export until the developer approves the restored content again.
- Snapshot restores are non-destructive; memories added after the snapshot remain.
- Deleting an individual memory purges all application-level revisions and removes its content from manual snapshots. Copies already in database backups, logs, downstream exports or replicas require separate retention/deletion controls.
- History revisions contain full content and are not physically immutable or WORM storage.
- On the first edit of a pre-existing memory, Cortex records the existing state as a baseline; past states cannot be reconstructed retroactively.
- Snapshots currently support at most 200 memories per account in the preview.
- Snapshots reside in the SAME database. They are not encrypted offsite backups, point-in-time recovery, or protection against loss of the database.
- PostgreSQL migration and rollback, write concurrency controls, workspace isolation, security review, quota enforcement, distributed backup restore, and billing remain production gates.

## Source-available for now

The public repository currently uses Business Source License 1.1. This branch does not relicense Cortex or make it private. BSL has managed-service restrictions and specified future change-license terms. An open-core or fully proprietary model is a separate commercial decision.

See docs/product/QUICKSTART.md and docs/product/LAUNCH_GATES.md for the broader platform.
