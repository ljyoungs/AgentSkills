"""Editorial evidence must follow the reviewed item, its origin and its visibility."""
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import ItemInput, create_app
from backend.collection import raw_fingerprint
from backend.quality import assess
from backend.source_pack import catalog


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        token = "synthetic-evidence-editor-token"
        self.auth = {"Authorization": "Bearer " + token}
        self.client = self.enterContext(TestClient(create_app("sqlite://", token, root.name)))
        self.enterContext(patch.dict(os.environ, {"RADAR_LOCAL_RESEARCH": "1"}))

    def seed(self, publish=True):
        request = self.client.post("/admin/starter/import", headers=self.auth, json={"local_publish": publish})
        self.assertEqual(request.status_code, 200, request.text)
        return request.json()

    def lookup(self, **params):
        return self.client.get("/intelligence", params={"limit": 100, **params}).json()

    def admin(self, item_id):
        return self.client.get(f"/admin/intelligence/{item_id}", headers=self.auth).json()

    def save(self, item, **changes):
        return self.client.put("/admin/intelligence", headers=self.auth,
                               json={**item, "expected_version": item["version"], **changes})

    def test_source_reading_is_available_on_both_public_endpoints(self):
        self.seed()
        reviewed = self.lookup(evidence="reviewed")
        self.assertEqual(reviewed["total"], 20)
        self.assertEqual(self.lookup(evidence="test_only")["total"], 1)
        self.assertEqual(self.lookup(evidence="no_sales_reported")["total"], 1)
        for row in reviewed["items"]:
            self.assertEqual(self.client.get(f"/intelligence/{row['id']}").json()["evidence"], row["evidence"])
        board = self.lookup(evidence="crowdfunding")["items"][0]
        self.assertIn("kickstarter.com", board["evidence"]["supporting_url"])
        self.assertIn("6,291", board["evidence"]["finding"])
        self.assertTrue(self.lookup(q="保洁", evidence="reviewed")["items"])
        self.assertEqual(self.client.get("/intelligence?evidence=confirmed_profit").status_code, 422)

    def test_changes_reenter_review_and_cannot_move_a_note_to_a_different_origin(self):
        self.seed()
        row = self.lookup(evidence="test_only")["items"][0]
        current = self.admin(row["id"])
        changed_note = {**current["evidence"], "caveat": "Synthetic revised limitation for this regression."}
        self.assertEqual(self.save(current, evidence=changed_note).status_code, 200)
        self.assertEqual(self.client.get(f"/intelligence/{row['id']}").status_code, 404)
        self.assertEqual(self.save(current, evidence=None).status_code, 409)
        stale = self.client.put(f"/admin/intelligence/{row['id']}/status", headers=self.auth,
                                json={"status":"published","version":current["version"]})
        self.assertEqual(stale.status_code, 409)
        current = self.admin(row["id"])
        self.assertEqual(self.save(current, source_url="https://example.org/different").status_code, 422)
        # A pre-V0.7 client has no evidence field. Same origin preserves the note.
        current.pop("evidence")
        self.assertEqual(self.save(current, summary="Synthetic revised public summary").status_code, 200)
        current = self.admin(row["id"])
        self.assertEqual(current.pop("evidence"), changed_note)
        self.assertEqual(self.save(current, source_url="https://example.org/different").status_code, 200)
        self.assertIsNone(self.admin(row["id"])["evidence"])

    def test_upgrade_preserves_editorial_decisions_and_source_scope(self):
        current_catalog = catalog()
        old_catalog = [{k:v for k,v in r.items() if k!="evidence"} for r in current_catalog[:21]]
        with patch("backend.source_pack.catalog", return_value=old_catalog):
            self.seed()
        before = {r["title"]:r for r in self.lookup()["items"]}
        primary = before[old_catalog[0]["title"]]["id"]
        edited = self.admin(before[old_catalog[1]["title"]]["id"])
        self.assertEqual(self.save(edited, summary="Previously edited by an operator").status_code, 200)
        withdrawn = before[old_catalog[2]["title"]]["id"]
        self.client.put(f"/admin/intelligence/{withdrawn}/status",headers=self.auth,json={"status":"withdrawn"}).raise_for_status()
        other = self.client.put("/admin/sources",headers=self.auth,json={"name":"Unrelated private source"}).json()["id"]
        new_row = current_catalog[-1]
        private = self.client.put("/admin/intelligence",headers=self.auth,json={
            "source_id":other,"external_id":new_row["external_id"],"published_at":0,
            "title":"Private draft","summary":"Synthetic restricted material","source_url":new_row["url"]}).json()["id"]
        self.assertEqual(self.seed()["new"],11)
        self.assertIsNotNone(self.admin(primary)["evidence"])
        self.assertEqual(self.admin(primary)["status"],"published")
        self.assertEqual(self.admin(edited["id"])["summary"],"Previously edited by an operator")
        self.assertIsNone(self.admin(edited["id"])["evidence"])
        self.assertIsNone(self.admin(withdrawn)["evidence"])
        self.assertEqual(self.admin(withdrawn)["status"],"withdrawn")
        self.assertIsNone(self.admin(private)["evidence"])
        self.assertEqual(self.client.get(f"/intelligence/{private}").status_code,404)
        self.assertEqual(self.save(self.admin(primary),evidence=None).status_code,200)
        self.seed()
        self.assertIsNone(self.admin(primary)["evidence"])

    def test_regular_import_and_revoked_permission_keep_notes_private(self):
        self.seed(False)
        self.assertEqual(self.lookup(evidence="reviewed")["total"],0)
        first = self.client.get("/admin/intelligence",headers=self.auth).json()[0]["id"]
        item = self.admin(first)
        self.assertIsNotNone(item["evidence"])
        self.assertEqual(self.save(item, source_url=None).status_code,422)
        self.assertEqual(self.save(item, evidence={**item["evidence"],"checked_on":"2099-12-31"}).status_code,422)
        self.assertEqual(self.save(item, evidence={**item["evidence"],"supporting_url":"https://example.org/x"}).status_code,422)
        self.assertEqual(self.save(item, evidence={**item["evidence"],"supporting_url":"https://u:p@example.org/",
                                                  "supporting_fact":"Synthetic validation only"}).status_code,422)
        source = next(s for s in self.client.get("/admin/sources", headers=self.auth).json() if s["id"]==item["source_id"])
        self.client.put("/admin/sources", headers=self.auth,json={**source,"allow_preview":True}).raise_for_status()
        self.client.put(f"/admin/intelligence/{first}/status",headers=self.auth,json={"status":"published"}).raise_for_status()
        self.assertEqual(self.lookup(evidence="reviewed")["total"],1)
        self.client.put("/admin/sources",headers=self.auth,json={**source,"allow_preview":False}).raise_for_status()
        self.assertEqual(self.lookup(evidence="reviewed")["total"],0)
        self.assertEqual(self.client.get(f"/intelligence/{first}").status_code,404)

    def test_legacy_feed_fingerprint_excludes_editorial_metadata(self):
        item = ItemInput(source_id=1,external_id="rss:1",title="Original title",summary="Original body",published_at=0)
        old_shape = item.model_dump(mode="json")
        old_shape.pop("evidence")
        expected = hashlib.sha256(json.dumps(old_shape,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        self.assertEqual(raw_fingerprint(item),expected)


class DiscoveryEvidenceTest(unittest.TestCase):
    def test_commercial_features_and_hearsay_are_not_operating_reports(self):
        template = assess("Micro SaaS starter kit", "Subscription boilerplate to manage paying customers and test payments.", "github")
        self.assertFalse(template["accepted"])
        self.assertFalse(assess("Micro SaaS for clinics","Manage appointments and subscription plans.","github")["accepted"])
        self.assertFalse(assess("一个副业私教", "有人号称靠写文章赚了 200w，除此以外没有业务记录。")["accepted"])
        actual = assess("My micro SaaS starter kit business", "I sold the kit to 12 paying customers; costs exceeded sales.", "github")
        self.assertTrue(actual["accepted"])
        risk = assess("参与前评估一下这个二手车回收副业", "有人提出合伙，文中估算库存和销售收入。")
        self.assertEqual((risk["accepted"],risk["kind"]),(True,"signal"))

    def test_operating_costs_survive_incidental_hype(self):
        operations = assess("自助洗车店复盘","店里需要保洁，每天要到场，离躺赚还早。")
        self.assertTrue(operations["accepted"])
        self.assertGreater(operations["review_priority"],0)
        self.assertFalse(assess("轻松躺赚的副业","卖课带你每天赚 1000 元，还有详细成本分析")["accepted"])
