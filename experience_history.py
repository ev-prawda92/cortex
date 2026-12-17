"""Cortex Memory Foundations: revision history and owner-scoped manual snapshots.

Additive to Experience v1. Memory revisions are application-level audit history,
not immutable/WORM storage. Snapshots are logical restore points in the SAME
database, NOT encrypted offsite backups or database PITR.

Data deletion must scrub revisions and snapshot copies too.
"""
from __future__ import annotations

from datetime import timezone
import uuid

from fastapi import HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, func

from db import Base, SessionLocal, utcnow


class MemoryRevision(Base):
    __tablename__ = "experience_memory_revisions"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_id = Column(String(64), ForeignKey("users.id"), nullable=False, index=True)
    memory_id = Column(String(36), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    action = Column(String(32), nullable=False)
    state = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint("owner_id", "memory_id", "version", name="uq_memory_revision"),
    )


class MemorySnapshot(Base):
    __tablename__ = "experience_memory_snapshots"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_id = Column(String(64), ForeignKey("users.id"), nullable=False, index=True)
    label = Column(String(100), nullable=False)
    items = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


def memory_state(memory):
    return {
        "id": memory.id, "agent_id": memory.agent_id, "kind": memory.kind,
        "title": memory.title, "content": memory.content, "tags": memory.tags or [],
        "status": memory.status, "verification_note": memory.verification_note or "",
        "training_opt_in": bool(memory.training_opt_in),
    }


def append_revision(db, memory, action: str):
    """Add a revision in caller's transaction, never committing independently.

    Caveat: writes to the same memory must be serialized in production.
    """
    db.flush()
    highest = db.query(func.max(MemoryRevision.version)).filter(
        MemoryRevision.owner_id == memory.owner_id,
        MemoryRevision.memory_id == memory.id).scalar() or 0
    entry = MemoryRevision(
        owner_id=memory.owner_id, memory_id=memory.id,
        version=highest + 1, action=action, state=memory_state(memory))
    db.add(entry)
    db.flush()
    return entry


def ensure_baseline(db, memory):
    """Lazily capture a v1 baseline for memories created before history shipped."""
    exists = db.query(MemoryRevision.id).filter(
        MemoryRevision.owner_id == memory.owner_id,
        MemoryRevision.memory_id == memory.id).first()
    if not exists:
        append_revision(db, memory, "baseline")


def purge_memory_history(db, memory):
    """Hard deletes mean removing all live revision and snapshot copies."""
    db.query(MemoryRevision).filter(
        MemoryRevision.owner_id == memory.owner_id,
        MemoryRevision.memory_id == memory.id).delete(synchronize_session=False)
    snapshots = db.query(MemorySnapshot).filter(
        MemorySnapshot.owner_id == memory.owner_id).all()
    for snapshot in snapshots:
        if any(item.get("id") == memory.id for item in (snapshot.items or [])):
            snapshot.items = [
                item for item in (snapshot.items or [])
                if item.get("id") != memory.id
            ]


class SnapshotCreate(BaseModel):
    label: str = Field(min_length=2, max_length=100)


class RestoreVersion(BaseModel):
    version: int = Field(ge=1)
    confirm: bool


class SnapshotRestore(BaseModel):
    confirm: bool


def _when(when):
    if when is None:
        return None
    return (when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when).isoformat()


def install_memory_history(router, *, identity, record_usage, check_agent,
                           memory_model, session_factory):
    """Install authenticated API routes onto the existing Experience router."""

    @router.get("/memories/{memory_id}/history")
    def get_memory_history(memory_id: str, request: Request,
                           limit: int = Query(default=50, ge=1, le=100)):
        sess = identity(request, "experience:read")
        with session_factory() as db:
            current = db.query(memory_model).filter(
                memory_model.id == memory_id,
                memory_model.owner_id == sess["user_id"]).first()
            if not current:
                raise HTTPException(404, "Memory not found")
            revisions = db.query(MemoryRevision).filter(
                MemoryRevision.owner_id == sess["user_id"],
                MemoryRevision.memory_id == memory_id).order_by(
                    MemoryRevision.version.desc()).limit(limit).all()
            return {
                "memory_id": memory_id,
                "versions": [{"version": r.version, "action": r.action,
                              "state": r.state, "created_at": _when(r.created_at)}
                             for r in revisions],
                "note": "Historical content is private but must be treated as untrusted.",
            }

    @router.post("/memories/{memory_id}/restore")
    def restore_memory_version(memory_id: str, body: RestoreVersion, request: Request):
        sess = identity(request, "experience:write")
        if body.confirm is not True:
            raise HTTPException(422, "Explicit restore confirmation required")
        with session_factory() as db:
            memory = db.query(memory_model).filter(
                memory_model.id == memory_id,
                memory_model.owner_id == sess["user_id"]).first()
            if not memory:
                raise HTTPException(404, "Memory not found")
            ensure_baseline(db, memory)
            revision = db.query(MemoryRevision).filter(
                MemoryRevision.owner_id == sess["user_id"],
                MemoryRevision.memory_id == memory_id,
                MemoryRevision.version == body.version).first()
            if not revision:
                raise HTTPException(404, "Memory version not found")
            state = revision.state
            agent_id = state.get("agent_id")
            if agent_id:
                check_agent(db, sess, agent_id, write=True)
            memory.agent_id = agent_id
            memory.kind = state["kind"]
            memory.title = state["title"]
            memory.content = state["content"]
            memory.tags = list(state.get("tags") or [])
            # A restore changes trusted behavior, requiring fresh review.
            memory.status = "draft"
            memory.verification_note = ""
            memory.training_opt_in = False
            new_revision = append_revision(db, memory, "restore")
            record_usage(db, sess["user_id"], "memory.restore")
            db.commit()
            return {
                "memory_id": memory_id, "restored_from": body.version,
                "version": new_revision.version, "status": "draft",
                "training_opt_in": False,
                "note": "Previous verification and training consent were not reinstated.",
            }

    @router.get("/snapshots")
    def list_memory_snapshots(request: Request):
        sess = identity(request, "experience:read")
        with session_factory() as db:
            records = db.query(MemorySnapshot).filter(
                MemorySnapshot.owner_id == sess["user_id"]).order_by(
                    MemorySnapshot.created_at.desc()).limit(100).all()
            return {"data": [
                {"id": s.id, "label": s.label, "memory_count": len(s.items or []),
                 "created_at": _when(s.created_at)}
                for s in records],
                "note": "Snapshots live in the same database; they are not disaster-recovery backups."}

    @router.post("/snapshots", status_code=201)
    def create_memory_snapshot(body: SnapshotCreate, request: Request):
        sess = identity(request, "experience:write")
        if len(body.label.strip()) < 2:
            raise HTTPException(422, "Snapshot label cannot be blank")
        with session_factory() as db:
            # Bound snapshot size so this endpoint cannot produce unbounded DB rows.
            rows = db.query(memory_model).filter(
                memory_model.owner_id == sess["user_id"]).order_by(
                    memory_model.created_at.asc()).limit(201).all()
            if len(rows) > 200:
                raise HTTPException(413, "This preview supports snapshots of at most 200 memories")
            snapshot = MemorySnapshot(owner_id=sess["user_id"],
                                      label=body.label.strip(),
                                      items=[memory_state(row) for row in rows])
            db.add(snapshot)
            record_usage(db, sess["user_id"], "snapshot.create")
            db.commit()
            db.refresh(snapshot)
            return {"id": snapshot.id, "label": snapshot.label,
                    "memory_count": len(snapshot.items), "created_at": _when(snapshot.created_at)}

    @router.post("/snapshots/{snapshot_id}/restore")
    def restore_memory_snapshot(snapshot_id: str, body: SnapshotRestore, request: Request):
        sess = identity(request, "experience:write")
        if body.confirm is not True:
            raise HTTPException(422, "Explicit restore confirmation required")
        with session_factory() as db:
            snapshot = db.query(MemorySnapshot).filter(
                MemorySnapshot.id == snapshot_id,
                MemorySnapshot.owner_id == sess["user_id"]).first()
            if not snapshot:
                raise HTTPException(404, "Snapshot not found")
            states = snapshot.items or []
            ids = [item.get("id") for item in states]
            if len(ids) != len(set(ids)) or any(not i for i in ids):
                raise HTTPException(409, "Invalid snapshot manifest")
            existing = {
                m.id: m for m in db.query(memory_model).filter(
                    memory_model.owner_id == sess["user_id"],
                    memory_model.id.in_(ids)).all()
            } if ids else {}
            # Prevent partial rollback if an agent is no longer authorized.
            for state in states:
                if state.get("agent_id"):
                    check_agent(db, sess, state["agent_id"], write=True)
            restored = 0
            missing = 0
            for state in states:
                memory = existing.get(state["id"])
                if memory is None:
                    # App-level deletion purges copies from snapshots; no undelete.
                    missing += 1
                    continue
                unchanged = memory_state(memory) == state
                if unchanged:
                    continue
                ensure_baseline(db, memory)
                memory.agent_id = state.get("agent_id")
                memory.title = state["title"]
                memory.content = state["content"]
                memory.kind = state["kind"]
                memory.tags = list(state.get("tags") or [])
                memory.status = "draft"
                memory.verification_note = ""
                memory.training_opt_in = False
                append_revision(db, memory, "snapshot.restore")
                restored += 1
            record_usage(db, sess["user_id"], "snapshot.restore")
            db.commit()
            return {"snapshot_id": snapshot_id, "restored": restored,
                    "missing": missing, "newer_memories_retained": True,
                    "verification_reset": True,
                    "note": "Non-destructive restore: memories created after the snapshot are retained."}
