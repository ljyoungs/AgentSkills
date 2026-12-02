import io
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from backend.app import create_app

class OperatorTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.client=TestClient(create_app("sqlite://","synthetic-operator-credential-long",self.root))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)
        self.a={"Authorization":"Bearer synthetic-operator-credential-long"}
        self.sid=self.client.put("/admin/sources",headers=self.a,json={"name":"Test","allow_preview":True,"allow_member":True,"rights_note":"Synthetic only"}).json()["id"]
        self.item=dict(source_id=self.sid,external_id="a",title="Synthetic test",summary="Preview",
                       category="AI",kind="project",tags=["search-tag"],published_at=0,content="Private test",has_tutorial=True)

    def test_overview_batch_atomic_filter_and_search(self):
        c=self.client
        self.assertEqual(c.get("/admin/overview").status_code,401)
        res=c.post("/admin/library/import",headers=self.a,json={"items":[self.item,{**self.item,"external_id":"invalid","source_id":99999}]})
        self.assertEqual(res.status_code,404)
        self.assertEqual(c.get("/admin/overview",headers=self.a).json()["items"],0)
        result=c.post("/admin/library/import",headers=self.a,json={"items":[self.item]})
        self.assertEqual(result.status_code,200)
        item_id=result.json()["items"][0]["id"]
        self.assertEqual(c.get("/admin/library",headers=self.a,params={"q":"search-tag","status":"draft"}).json()["total"],1)
        self.assertEqual(c.get("/admin/library",headers=self.a,params={"status":"published"}).json()["total"],0)
        c.put(f"/admin/intelligence/{item_id}/status",headers=self.a,json={"status":"published"})
        self.assertEqual(c.get("/intelligence",params={"q":"search-tag"}).json()["items"][0]["id"],item_id)
        self.assertNotIn("Private test",c.get("/intelligence").text)

    def test_upload_and_rotate(self):
        c=self.client
        self.assertEqual(c.post("/admin/resources/upload?filename=test.txt",content=b"x").status_code,401)
        self.assertEqual(c.post("/admin/resources/upload?filename=../test.txt",headers=self.a,content=b"x").status_code,422)
        self.assertEqual(c.post("/admin/resources/upload?filename=test.exe",headers=self.a,content=b"x").status_code,415)
        r=c.post("/admin/resources/upload?filename=example.txt",headers=self.a,content=b"test")
        self.assertEqual(r.status_code,201)
        data=r.json()
        self.assertFalse(data["deliverable"])
        self.assertEqual((self.root/data["file"]).read_bytes(),b"test")
        u=c.post("/admin/users",headers=self.a).json()
        rows=c.get("/admin/users",headers=self.a).json()
        self.assertNotIn(u["token"],str(rows))
        new=c.post(f"/admin/users/{u['id']}/rotate",headers=self.a).json()
        self.assertEqual(c.get("/membership",headers={"Authorization":"Bearer "+u["token"]}).status_code,401)
        self.assertEqual(c.get("/membership",headers={"Authorization":"Bearer "+new["token"]}).status_code,200)

    def test_feedback_and_queue(self):
        c=self.client
        job=c.put("/admin/collection/jobs",headers=self.a,json={"source_id":self.sid,"url":"https://example.com/feed","collection_note":"Synthetic","enabled":True}).json()
        self.assertEqual(c.post(f"/admin/collection/jobs/{job['id']}/enqueue",headers=self.a).json()["status"],"queued")
        item=c.put("/admin/intelligence",headers=self.a,json=self.item).json()["id"]
        c.put(f"/admin/intelligence/{item}/status",headers=self.a,json={"status":"published"})
        u=c.post("/admin/users",headers=self.a).json()
        f=c.put(f"/intelligence/{item}/feedback",headers={"Authorization":"Bearer "+u["token"]},json={"rating":5,"comment":"test"}).json()
        self.assertEqual(c.get("/admin/reviews?approved=false",headers=self.a).json()["total"],1)
        c.put(f"/admin/feedback/{f['id']}",headers=self.a,json={"approved":True})
        self.assertEqual(c.get("/admin/reviews?approved=true",headers=self.a).json()["total"],1)
        self.assertEqual(c.get(f"/intelligence/{item}").json()["score"],5)
        self.assertIn("运营工作台",c.get("/ops").text)

if __name__=="__main__":
    unittest.main()
