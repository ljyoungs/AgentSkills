import os
import sys
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from backend.app import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from radar_worker import run_one
from radar_ops import parse_feed

ADMIN = {"Authorization": "Bearer synthetic-operator-token-long"}
RSS = b'<rss><channel><item><guid>entry-1</guid><title>Example</title><link>https://example.com/entry</link><description>Preview</description></item></channel></rss>'

class CollectionTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app("sqlite://", "synthetic-operator-token-long"))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.c = self.client
        self.c.headers.update(ADMIN)
        self.source = self.c.put("/admin/sources", json={"name":"Synthetic RSS", "allow_preview":True,"rights_note":"Synthetic fixture only"}).json()["id"]
        self.job = dict(source_id=self.source, url="https://example.com/rss", collection_note="Synthetic fixture only", enabled=True, interval_minutes=5, limit=2)
        self.assertEqual(self.c.put("/admin/collection/jobs", json=self.job).status_code,200)

    def test_worker_dedup_preserves_review(self):
        first=run_one(self.c,fetch=lambda url: RSS)
        self.assertEqual(first["status"],"success")
        self.assertEqual(first["imported"],1)
        item=self.c.get("/admin/intelligence").json()[0]
        self.assertEqual(item["status"],"draft")
        path="/admin/intelligence/"+str(item["id"])
        data=self.c.get(path).json()
        for k in ("id","status","fingerprint"): data.pop(k)
        data["summary"]="Manual review"
        self.assertEqual(self.c.put("/admin/intelligence",json=data).status_code,200)
        self.assertEqual(self.c.put(path+"/status",json={"status":"published"}).status_code,200)
        self.assertEqual(self.c.put("/admin/collection/jobs",json=self.job).status_code,200)
        second=run_one(self.c,fetch=lambda url: RSS)
        self.assertEqual(second["unchanged"],1)
        item=self.c.get(path).json()
        self.assertEqual(item["status"],"published")
        self.assertEqual(item["summary"],"Manual review")
        self.assertEqual(item["source_url"],"https://example.com/entry")
        self.assertEqual(self.c.get("/intelligence/"+str(item["id"]),headers={"Authorization":""}).status_code,401)
        self.assertEqual(self.c.get("/ops").status_code,200)

    def test_changed_feed_preserves_complete_content(self):
        self.assertEqual(run_one(self.c,fetch=lambda url: RSS)["status"],"success")
        item=self.c.get("/admin/intelligence").json()[0]
        path="/admin/intelligence/"+str(item["id"])
        data=self.c.get(path).json()
        for key in ("id","status","fingerprint"):
            data.pop(key)
        data.update(content="Existing authorized fixture",has_tutorial=True,kind="project",
                    evidence={"payment":"not_established","attribution":"Test operator",
                              "finding":"The fixture describes a price.","caveat":"No orders are documented.",
                              "checked_on":"2026-11-30"},
                    resources=[{"name":"sample","url":"https://example.com/file","deliverable":False}])
        self.assertEqual(self.c.put("/admin/intelligence",json=data).status_code,200)
        # Attaching a document does not review an unchanged source excerpt.
        self.assertEqual(self.c.put(path+"/status",json={"status":"published"}).status_code,409)
        data["summary"]="Reviewed description of the authorized fixture"
        self.assertEqual(self.c.put("/admin/intelligence",json=data).status_code,200)
        self.assertEqual(self.c.put(path+"/status",json={"status":"published"}).status_code,200)
        self.assertEqual(self.c.put("/admin/collection/jobs",json=self.job).status_code,200)
        self.assertEqual(run_one(self.c,fetch=lambda url: RSS.replace(b"Preview",b"Changed preview"))["status"],"success")
        updated=self.c.get(path).json()
        self.assertEqual(updated["status"],"draft")
        self.assertEqual(updated["content"],"Existing authorized fixture")
        self.assertTrue(updated["has_tutorial"])
        self.assertEqual(updated["resources"][0]["name"],"sample")
        self.assertEqual(updated["evidence"]["payment"],"not_established")
        self.assertEqual(updated["kind"],"project")
        context=self.c.get(f"/admin/workflow/items/{item['id']}/context").json()
        self.assertEqual(context["stage"],"organize")
        self.assertEqual(context["original"]["summary"],"Changed preview")

    def test_lease_and_failure(self):
        claim=self.c.post("/admin/collection/claim").json()
        self.assertIsNotNone(claim["job"])
        self.assertIsNone(self.c.post("/admin/collection/claim").json()["job"])
        end="/admin/collection/runs/"+str(claim["run_id"])+"/finish"
        self.assertEqual(self.c.post(end,json={"token":"invalid","status":"failed"}).status_code,409)
        self.assertEqual(self.c.post(end,json={"token":claim["token"],"status":"failed"}).status_code,200)
        self.c.put("/admin/collection/jobs",json=self.job)
        self.assertEqual(run_one(self.c,fetch=lambda url:b"invalid xml")["status"],"failed")

    def test_atom_link_and_permissions(self):
        feed=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>1</id><title>Test</title><link rel="self" href="https://example.com/api"/><link rel="alternate" href="https://example.com/post"/><summary>Test</summary></entry></feed>'
        self.assertEqual(parse_feed(feed, self.source)[0]["source_url"],"https://example.com/post")
        anon=TestClient(create_app("sqlite://","synthetic-operator-token-long"))
        with anon:
            self.assertEqual(anon.get("/admin/collection/jobs").status_code,401)

if __name__=="__main__":
    unittest.main()
