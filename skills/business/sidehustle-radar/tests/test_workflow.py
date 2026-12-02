"""Workflow regressions on isolated SQLite; external calls are mocked."""
import os
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.workflow_rules import canonical_identity, stage

A={"Authorization":"Bearer synthetic-workflow-admin-key"}

class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.c=TestClient(create_app("sqlite://","synthetic-workflow-admin-key"))
        self.c.__enter__()
        self.addCleanup(self.c.__exit__,None,None,None)
        self.sid=self.c.put("/admin/sources",headers=A,json={"name":"Synthetic source","allow_preview":True,"allow_member":False,"rights_note":"Synthetic fixture only"}).json()["id"]

    def item(self,ext,summary,url=None):
        return self.c.put("/admin/intelligence",headers=A,json={"source_id":self.sid,"external_id":ext,"title":"Test side project "+ext,"summary":summary,"source_url":url,"published_at":0}).json()["id"]

    def test_workflow_apply_publish_and_snapshot(self):
        c=self.c
        self.assertEqual(c.get("/admin/workflow/queue").status_code,401)
        i=self.item("one","来源摘录（待审核）：原始摘录")
        queue=c.get("/admin/workflow/queue?phase=organize",headers=A).json()
        self.assertEqual(queue["total"],1)
        self.assertEqual(c.get("/admin/workflow/overview",headers=A).json()["counts"]["organize"],1)
        ref=queue["items"][0]
        blocked=c.post("/admin/workflow/publish",headers=A,json={"confirmed":True,"items":[{"id":i,"version":ref["version"]}]}).json()
        self.assertEqual(blocked["published"],0)
        data={"version":ref["version"],"summary":"Reviewed project description","category":"AI","tags":["case"],"confirmed":True}
        self.assertEqual(c.post(f"/admin/workflow/items/{i}/apply",headers=A,json=data).status_code,200)
        ctx=c.get(f"/admin/workflow/items/{i}/context",headers=A).json()
        self.assertEqual(ctx["stage"],"review")
        self.assertIn("原始摘录",ctx["original"]["summary"])
        self.assertEqual(ctx["summary"],data["summary"])
        self.assertEqual(c.post(f"/admin/workflow/items/{i}/apply",headers=A,json=data).status_code,409)
        self.assertEqual(c.post("/admin/workflow/publish",headers=A,json={"confirmed":True,"items":[{"id":i,"version":ctx["version"]}]}).json()["published"],1)
        self.assertEqual(c.get("/intelligence").json()["total"],1)

    def test_canonical_duplicates_and_rights(self):
        c=self.c
        i=self.item("a","First reviewed preview","https://www.v2ex.com/t/123?p=1")
        j=self.item("b","Second reviewed preview","https://v2ex.com/t/123")
        ctx=c.get(f"/admin/workflow/items/{j}/context",headers=A).json()
        self.assertIn(i,ctx["duplicate_ids"])
        result=c.post("/admin/workflow/publish",headers=A,json={"confirmed":True,"items":[{"id":j,"version":ctx["version"]}]}).json()
        self.assertEqual(result["published"],0)
        self.assertEqual(canonical_identity("https://x.com/i/web/status/123"),canonical_identity("https://twitter.com/user/status/123"))
        self.assertNotEqual(canonical_identity("https://example.com/post?a=1"),canonical_identity("https://example.com/post?a=2"))
        self.assertEqual(stage("draft","资料包待审核：请补充简介"),"organize")

    def test_wizard_preview_and_pulse(self):
        c=self.c
        data={"source_name":"Synthetic feed","url":"https://example.com/feed","permission_note":"Synthetic fixture only"}
        job=c.post("/admin/workflow/subscription",headers=A,json=data).json()
        self.assertFalse(job["enabled"])
        self.assertTrue(c.post("/admin/workflow/subscription",headers=A,json=data).json()["existing"])
        self.assertEqual(c.post("/admin/workflow/preview/rss/"+str(job["id"]),headers=A,json={"confirmed":False}).status_code,403)
        payload=b'<rss><channel><item><guid>one</guid><title>Side project revenue</title><description>Business costs and paying customers</description><link>https://example.com/post</link></item></channel></rss>'
        with patch.dict(os.environ,{"RADAR_DISABLE_NETWORK":"0"}),patch("backend.feed_support.fetch_feed",return_value=payload):
            preview=c.post("/admin/workflow/preview/rss/"+str(job["id"]),headers=A,json={"confirmed":True})
            self.assertEqual(preview.status_code,200)
            self.assertFalse(preview.json()["persisted"])
            self.assertEqual(preview.json()["fetched"],1)
        self.assertEqual(c.get("/admin/workflow/queue",headers=A).json()["total"],0)
        self.assertEqual(c.post("/admin/workflow/pulse/rss",headers=A,json={"phase":"idle"}).status_code,200)
        with patch.dict(os.environ,{"RADAR_DISABLE_NETWORK":"0"}):
            service=next(x for x in c.get("/admin/workflow/overview",headers=A).json()["services"] if x["name"]=="rss")
            self.assertEqual(service["status"],"recent")
        with patch.dict(os.environ,{"RADAR_DISABLE_NETWORK":"1"}):
            self.assertEqual(c.post("/admin/workflow/preview/rss/"+str(job["id"]),headers=A,json={"confirmed":True}).status_code,409)

if __name__=="__main__":
    unittest.main()
