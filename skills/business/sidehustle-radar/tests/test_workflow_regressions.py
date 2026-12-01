"""Workflow boundary regressions; SQLite is real, external provider responses are fixtures."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app import create_app
from backend import workflow
from backend.workflow_rules import canonical_identity

TOKEN = "synthetic-workflow-regression-key"


class WorkflowBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        database = "sqlite:///" + str(Path(self.tmp.name) / "workflow.db")
        self.database = database
        self.c = TestClient(create_app(database, TOKEN))
        self.c.__enter__()
        self.addCleanup(self.c.__exit__, None, None, None)
        self.c.headers["Authorization"] = "Bearer " + TOKEN
        self.sid = self.source("Fixture source", True)

    def source(self, name, preview):
        result = self.c.put("/admin/sources", json={"name": name, "allow_preview": preview,
            "rights_note": "Synthetic fixture permissions", "allow_member": False})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["id"]

    def item(self, key="one", summary="Reviewed synthetic description"):
        data = {"source_id": self.sid, "external_id": key, "title": "Fixture " + key,
                "summary": summary, "published_at": 0}
        result = self.c.put("/admin/intelligence", json=data)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["id"], data

    def context(self, item_id):
        return self.c.get(f"/admin/workflow/items/{item_id}/context").json()

    def test_radar_dedup_is_scoped_to_source_permissions(self):
        second = self.source("Different authorized source", False)
        ids = []
        for sid in (self.sid, second):
            r = self.c.post("/admin/radar/rules", json={"name": "Fixture rule", "source_id": sid,
                "provider": "v2ex", "keywords": ["副业"], "exclude": [], "days": 7, "limit": 5,
                "interval_minutes": 60, "enabled": True, "permission_note": "Synthetic fixture only"})
            self.assertEqual(r.status_code, 201, r.text)
            ids.append(r.json()["id"])
        row = {"external_id": "v2ex:42", "title": "副业项目经营复盘", "summary": "来源摘录（待审核）：测试简介",
               "source_url": "https://www.v2ex.com/t/42", "category": "未分类", "kind": "signal",
               "tags": [], "published_at": 0, "meta": {}}
        with patch.dict(os.environ, {"RADAR_DISABLE_NETWORK": "0"}), patch("backend.public_radar.fetch_candidates", return_value=([row], 1, 0)):
            first = self.c.post(f"/admin/radar/rules/{ids[0]}/run").json()
            second_run = self.c.post(f"/admin/radar/rules/{ids[1]}/run").json()
            again = self.c.post(f"/admin/radar/rules/{ids[1]}/run").json()
        self.assertEqual(first["imported"], 1)
        self.assertEqual(second_run["imported"], 1, "Cross-source matches must remain separate drafts")
        self.assertEqual(again["imported"], 0)
        self.assertEqual(again["skipped"], 1)
        ctx = self.context(second_run["results"][0]["item_id"])
        self.assertFalse(ctx["rights"]["allow_preview"])
        self.assertIn(first["results"][0]["item_id"], ctx["duplicate_ids"])
        self.assertEqual(ctx["stage"], "organize")

    def test_nonstandard_port_is_not_the_public_provider_origin(self):
        for url in ("https://v2ex.com/t/42", "https://news.ycombinator.com/item?id=42",
                    "https://github.com/example/repo", "https://x.com/name/status/42",
                    "https://reddit.com/r/test/comments/abc/title"):
            scheme, address = url.split("://")
            host, path = address.split("/", 1)
            self.assertNotEqual(canonical_identity(url), canonical_identity(f"{scheme}://{host}:8443/{path}"))
            self.assertEqual(canonical_identity(url), canonical_identity(f"{scheme}://{host}:443/{path}"))

    def test_whitespace_pending_counts_match_context_and_queue(self):
        item_id, _ = self.item(summary="\n\t\u3000来源摘录（待审核）：保留原始材料")
        blank_id, _ = self.item("blank", summary="\n\t\u3000")
        self.assertEqual(self.context(item_id)["stage"], "organize")
        self.assertEqual(self.context(blank_id)["stage"], "organize")
        self.assertEqual(self.c.get("/admin/workflow/overview").json()["counts"]["organize"], 2)
        self.assertEqual(self.c.get("/admin/workflow/queue?phase=organize").json()["total"], 2)
        self.assertEqual(self.c.get("/admin/workflow/queue?phase=review").json()["total"], 0)

    def test_corrected_origin_index_preserves_existing_snapshot(self):
        item_id, initial = self.item()
        row = {**initial, "source_url": "https://v2ex.com:8443/t/42"}
        self.assertEqual(self.c.put("/admin/intelligence", json=row).status_code, 200)
        engine = create_engine(self.database)
        self.addCleanup(engine.dispose)
        with Session(engine) as s:
            rec = s.get(workflow.IntakeRecord, item_id)
            before = (rec.channel, rec.original, rec.first_seen_at, rec.changed_at)
            rec.canonical_hash = workflow.identity_hash("https://v2ex.com/t/42")
            s.commit()
        workflow.ensure_index(engine)
        with Session(engine) as s:
            rec = s.get(workflow.IntakeRecord, item_id)
            self.assertEqual(rec.canonical_hash, workflow.identity_hash(row["source_url"]))
            self.assertEqual((rec.channel, rec.original, rec.first_seen_at, rec.changed_at), before)

    def race_after_version_read(self, action):
        original = workflow.version
        fired = False

        def intercepted(s, item, source):
            nonlocal fired
            result = original(s, item, source)
            if not fired:
                fired = True
                action()
            return result

        return patch("backend.workflow.version", side_effect=intercepted)

    def test_batch_apply_does_not_overwrite_a_concurrent_editor(self):
        item_id, initial = self.item()
        version = self.context(item_id)["version"]
        concurrent = {**initial, "summary": "Saved by another editor during review"}

        def update():
            result = self.c.put("/admin/intelligence", json=concurrent)
            self.assertEqual(result.status_code, 200, result.text)

        with self.race_after_version_read(update):
            response = self.c.post(f"/admin/workflow/items/{item_id}/apply", json={"version": version,
                "summary": "An earlier AI proposal", "category": "AI", "tags": [], "confirmed": True})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.context(item_id)["summary"], concurrent["summary"])

    def test_batch_publish_rechecks_the_reviewed_record_at_write(self):
        item_id, initial = self.item()
        version = self.context(item_id)["version"]
        concurrent = {**initial, "summary": "来源摘录（待审核）：New source content after review"}

        def update():
            result = self.c.put("/admin/intelligence", json=concurrent)
            self.assertEqual(result.status_code, 200, result.text)

        with self.race_after_version_read(update):
            response = self.c.post("/admin/workflow/publish", json={"confirmed": True,
                "items": [{"id": item_id, "version": version}]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["published"], 0)
        self.assertEqual(self.context(item_id)["status"], "draft")

    def test_editor_version_protects_save_and_single_publication(self):
        item_id, initial = self.item()
        old = self.c.get(f"/admin/intelligence/{item_id}").json()["version"]
        self.assertEqual(old, self.context(item_id)["version"])
        latest = {**initial, "summary": "Updated by a second editor"}
        self.assertEqual(self.c.put("/admin/intelligence", json=latest).status_code, 200)
        response = self.c.put("/admin/intelligence", json={**initial, "expected_version": old})
        self.assertEqual(response.status_code, 409, response.text)
        response = self.c.put(f"/admin/intelligence/{item_id}/status", json={"status": "published", "version": old})
        self.assertEqual(response.status_code, 409, response.text)
        latest_version = self.context(item_id)["version"]
        self.source("Fixture source", False)
        response = self.c.put(f"/admin/intelligence/{item_id}/status", json={"status": "published", "version": latest_version})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.context(item_id)["summary"], latest["summary"])

    def test_batch_publish_rechecks_concurrent_source_rights(self):
        item_id, _ = self.item()
        version = self.context(item_id)["version"]
        with self.race_after_version_read(lambda: self.source("Fixture source", False)):
            response = self.c.post("/admin/workflow/publish", json={"confirmed": True,
                "items": [{"id": item_id, "version": version}]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["published"], 0)
        self.assertEqual(self.context(item_id)["status"], "draft")

    def test_versioned_edit_keeps_full_content_and_resource_review(self):
        item_id, initial = self.item()
        rich = {**initial, "content": "Synthetic original complete content", "tags": ["测试"],
                "resources": [{"name": "已保存附件", "file": "uploads/fixture.txt", "deliverable": False}]}
        self.assertEqual(self.c.put("/admin/intelligence", json=rich).status_code, 200)
        version = self.context(item_id)["version"]
        response = self.c.post(f"/admin/workflow/items/{item_id}/apply", json={"version": version,
            "summary": "Reviewed accurate description", "category": "AI", "tags": ["标签"], "confirmed": True})
        self.assertEqual(response.status_code, 200, response.text)
        updated = self.c.get(f"/admin/intelligence/{item_id}").json()
        self.assertEqual(updated["content"], rich["content"])
        self.assertEqual(updated["resources"][0]["name"], "已保存附件")
        self.assertFalse(updated["resources"][0]["deliverable"])
        self.assertEqual(updated["tags"], ["标签"])

    def test_demo_blocks_rss_claim(self):
        with patch.dict(os.environ, {"RADAR_DISABLE_NETWORK": "1"}):
            self.assertEqual(self.c.post("/admin/collection/claim").status_code, 409)


if __name__ == "__main__":
    unittest.main()
