"""V0.5 local API regression tests, no real credentials or network calls."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend.app import create_app

A={"Authorization":"Bearer synthetic-radar-v05-admin-key"}

class SourcePackTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.c=TestClient(create_app("sqlite://","synthetic-radar-v05-admin-key",Path(self.tmp.name)))
        self.c.__enter__()
        self.addCleanup(self.c.__exit__,None,None,None)

    def test_real_link_index_and_local_guard(self):
        c=self.c
        self.assertEqual(c.get("/admin/starter/catalog").status_code,401)
        d=c.get("/admin/starter/catalog",headers=A).json()
        self.assertEqual(d["count"],32)
        self.assertEqual(d["reviewed"],20)
        self.assertEqual(len({x["url"] for x in d["items"]}),d["count"])
        with patch.dict(os.environ,{"RADAR_LOCAL_RESEARCH":"0"}):
            self.assertEqual(c.post("/admin/starter/import",headers=A,json={"local_publish":True}).status_code,403)
        with patch.dict(os.environ,{"RADAR_LOCAL_RESEARCH":"1"}):
            result=c.post("/admin/starter/import",headers=A,json={"local_publish":True}).json()
            self.assertEqual(result,{"new":d["count"],"existing":0,"published":d["count"]})
            public=c.get("/intelligence?limit=100").json()
            self.assertEqual(public["total"],d["count"])
            self.assertTrue(all(not x["has_full_content"] and not x["has_tutorial"] for x in public["items"]))
            self.assertEqual(c.post("/admin/starter/import",headers=A,json={"local_publish":True}).json()["existing"],d["count"])

    def test_presets_and_old_data_review(self):
        c=self.c
        data={"permission_note":"Synthetic fixture only","enabled":False}
        result=c.post("/admin/radar/presets/v2ex/install",headers=A,json=data)
        self.assertEqual(result.status_code,200)
        info=result.json()
        self.assertFalse(info["enabled"])
        self.assertTrue(c.post("/admin/radar/presets/v2ex/install",headers=A,json=data).json()["existing"])
        sid=info["source_id"]
        row={"source_id":sid,"external_id":"github:synthetic","title":"Generic AI library","summary":"Ordinary compiler library","category":"software","published_at":0}
        item=c.put("/admin/intelligence",headers=A,json=row).json()["id"]
        audit=c.get("/admin/quality/review",headers=A).json()
        self.assertEqual(audit["total"],1)
        self.assertFalse(audit["items"][0]["accepted"])
        self.assertEqual(c.post("/admin/quality/withdraw",headers=A,json={"ids":[item]}).json()["updated"],1)
        self.assertEqual(c.get(f"/admin/intelligence/{item}",headers=A).json()["status"],"withdrawn")

    def test_excerpt_cannot_be_published_before_edit(self):
        c=self.c
        sid=c.put("/admin/sources",headers=A,json={"name":"Synthetic","allow_preview":True,"rights_note":"Synthetic only"}).json()["id"]
        row={"source_id":sid,"external_id":"v2ex:synthetic","title":"Business case","summary":"来源摘录（待审核）：Synthetic","category":"AI","published_at":0}
        item=c.put("/admin/intelligence",headers=A,json=row).json()["id"]
        self.assertEqual(c.put(f"/admin/intelligence/{item}/status",headers=A,json={"status":"published"}).status_code,409)
        c.put("/admin/intelligence",headers=A,json={**row,"summary":"Reviewed independent preview"})
        self.assertEqual(c.put(f"/admin/intelligence/{item}/status",headers=A,json={"status":"published"}).status_code,200)

if __name__=="__main__":
    unittest.main()
