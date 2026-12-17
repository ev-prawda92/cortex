"""Cortex Memory Foundations integration tests: versioning, snapshots, deletion."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db import Base, User, Agent
import experience_v1 as exp
from experience_history import MemoryRevision, MemorySnapshot


class MemoryFoundationsTests(TestCase):
    def test_version_history_snapshots_permissions_restore_and_delete(self):
        with TemporaryDirectory() as folder:
            engine = create_engine("sqlite:///" + str(Path(folder) / "history.sqlite"))
            maker = sessionmaker(bind=engine, autoflush=False, autocommit=False)
            Base.metadata.create_all(engine)
            with maker() as db:
                db.add_all([
                    User(id="u1", email="one@example.test", name="One", is_active=True),
                    User(id="u2", email="two@example.test", name="Two", is_active=True),
                    Agent(id="a1", owner_id="u1", slug="test-own", name="Test One",
                          is_deleted=False),
                    Agent(id="a2", owner_id="u2", slug="test-other", name="Test Two",
                          is_deleted=False),
                ])
                db.commit()

            def session(req):
                owner = req.headers.get("X-Owner")
                return {"user_id": owner} if owner in {"u1", "u2"} else None

            def allowed(sess, scope):
                return True

            def agent_allowed(sess, agent_id, write=False):
                with maker() as db:
                    a = db.query(Agent).filter(Agent.id == agent_id).first()
                    return bool(a and a.owner_id == sess["user_id"])

            app = FastAPI()
            with patch.object(exp, "SessionLocal", maker):
                exp.install_experience(app, session, allowed, agent_allowed)
                with TestClient(app) as client:
                    root = "/api/v1/experience"
                    h1 = {"X-Owner": "u1"}
                    h2 = {"X-Owner": "u2"}

                    def create(headers, title, agent):
                        r = client.post(root + "/memories", headers=headers, json={
                            "title": title, "content": "Always use typed API models.",
                            "kind": "preference", "tags": ["python"], "agent_id": agent
                        })
                        self.assertEqual(r.status_code, 201, r.text)
                        return r.json()["id"]

                    id1 = create(h1, "API conventions", "a1")
                    id2 = create(h1, "Other preferences", "a1")
                    other = create(h2, "Other user's secret memory", "a2")

                    history = client.get(root + "/memories/" + id1 + "/history", headers=h1)
                    self.assertEqual(history.status_code, 200, history.text)
                    self.assertEqual([x["version"] for x in history.json()["versions"]], [1])
                    self.assertEqual(history.json()["versions"][0]["action"], "create")
                    self.assertEqual(client.get(
                        root + "/memories/" + id1 + "/history", headers=h2
                    ).status_code, 404)
                    self.assertEqual(client.get(
                        root + "/memories/" + other + "/history", headers=h1
                    ).status_code, 404)
                    self.assertEqual(client.get(
                        root + "/snapshots", headers=h1
                    ).json()["data"], [])

                    new_snapshot = client.post(root + "/snapshots", headers=h1,
                                               json={"label": "Before migration"})
                    self.assertEqual(new_snapshot.status_code, 201, new_snapshot.text)
                    snapshot_id = new_snapshot.json()["id"]
                    self.assertEqual(new_snapshot.json()["memory_count"], 2)
                    self.assertEqual(client.get(
                        root + "/snapshots", headers=h2
                    ).json()["data"], [])
                    self.assertEqual(client.post(
                        root + "/snapshots/" + snapshot_id + "/restore",
                        headers=h2, json={"confirm": True}
                    ).status_code, 404)
                    self.assertEqual(client.post(
                        root + "/snapshots/" + snapshot_id + "/restore",
                        headers=h1, json={"confirm": False}
                    ).status_code, 422)

                    changed = client.patch(root + "/memories/" + id1 + "/content",
                                           headers=h1, json={
                                               "title": "Updated API conventions",
                                               "content": "Use typed models and test error cases.",
                                               "kind": "preference",
                                               "tags": ["python", "fastapi"],
                                           })
                    self.assertEqual(changed.status_code, 200, changed.text)
                    self.assertEqual(changed.json()["status"], "draft")
                    reviewed = client.patch(root + "/memories/" + id1,
                                            headers=h1, json={
                                                "status": "verified",
                                                "verification_note": "Checked against integration tests.",
                                                "training_opt_in": True
                                            })
                    self.assertEqual(reviewed.status_code, 200, reviewed.text)
                    self.assertTrue(reviewed.json()["training_opt_in"])
                    history = client.get(root + "/memories/" + id1 + "/history",
                                         headers=h1).json()["versions"]
                    self.assertEqual([x["version"] for x in history], [3, 2, 1])
                    self.assertEqual(history[0]["action"], "review")
                    self.assertEqual(history[1]["state"]["tags"],
                                     ["python", "fastapi"])

                    rejected = client.post(
                        root + "/memories/" + id1 + "/restore",
                        headers=h1, json={"version": 1, "confirm": False})
                    self.assertEqual(rejected.status_code, 422)
                    self.assertEqual(client.post(
                        root + "/memories/" + id1 + "/restore",
                        headers=h2, json={"version": 1, "confirm": True}
                    ).status_code, 404)
                    restored = client.post(root + "/memories/" + id1 + "/restore",
                                           headers=h1, json={
                                               "version": 1, "confirm": True
                                           })
                    self.assertEqual(restored.status_code, 200, restored.text)
                    self.assertEqual(restored.json()["version"], 4)
                    self.assertEqual(restored.json()["status"], "draft")
                    self.assertFalse(restored.json()["training_opt_in"])
                    self.assertEqual(client.get(
                        root + "/datasets/preview", headers=h1
                    ).json()["eligible"], 0)

                    # Snapshot restore must not delete memories created later.
                    id3 = create(h1, "Added after snapshot", "a1")
                    newer = client.patch(root + "/memories/" + id2 + "/content",
                                         headers=h1, json={
                                             "title": "Changed other preferences",
                                             "content": "Use strict request validation.",
                                             "kind": "preference",
                                             "tags": ["validation"],
                                         })
                    self.assertEqual(newer.status_code, 200, newer.text)
                    snap_restored = client.post(
                        root + "/snapshots/" + snapshot_id + "/restore",
                        headers=h1, json={"confirm": True})
                    self.assertEqual(snap_restored.status_code, 200, snap_restored.text)
                    self.assertEqual(snap_restored.json()["restored"], 1)
                    self.assertTrue(snap_restored.json()["newer_memories_retained"])
                    self.assertEqual(client.get(
                        root + "/memories", headers=h1
                    ).json()["total"], 3)
                    self.assertEqual(client.get(
                        root + "/memories", headers=h2
                    ).json()["total"], 1)

                    # Deleting a memory must scrub history AND snapshot copies.
                    self.assertEqual(client.delete(
                        root + "/memories/" + id1, headers=h1
                    ).status_code, 204)
                    self.assertEqual(client.get(
                        root + "/memories/" + id1 + "/history", headers=h1
                    ).status_code, 404)
                    self.assertEqual(client.get(
                        root + "/snapshots", headers=h1
                    ).json()["data"][0]["memory_count"], 1)
                    with maker() as db:
                        self.assertEqual(db.query(MemoryRevision).filter(
                            MemoryRevision.memory_id == id1
                        ).count(), 0)
                        snapshot = db.query(MemorySnapshot).filter(
                            MemorySnapshot.id == snapshot_id).first()
                        self.assertFalse(any(item["id"] == id1
                                             for item in snapshot.items))
                    self.assertEqual(client.get(
                        root + "/memories", headers=h1
                    ).json()["total"], 2)
                    self.assertEqual(client.get(
                        root + "/memories", headers=h2
                    ).json()["total"], 1)
            engine.dispose()
