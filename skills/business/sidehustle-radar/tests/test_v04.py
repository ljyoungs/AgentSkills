"""V0.4 regression tests; no real accounts or external network."""
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.public_radar import RuleInput, fetch_candidates

A={"Authorization":"Bearer synthetic-radar-admin-long-key"}

class V04Test(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.c=TestClient(create_app("sqlite://","synthetic-radar-admin-long-key",Path(self.tmp.name)))
        self.c.__enter__()
        self.addCleanup(self.c.__exit__,None,None,None)
        self.sid=self.c.put("/admin/sources",headers=A,json={"name":"Synthetic source","allow_preview":True,"allow_member":True,"rights_note":"Synthetic test only"}).json()["id"]

    def test_folder_import_member_and_dedup(self):
        c=self.c
        self.assertEqual(c.get("/").status_code,200)
        self.assertIn("发现更多商业机会",c.get("/").text)
        up=c.post("/admin/resources/upload?filename=note.md",headers=A,content="## 已有内容\n会员测试正文".encode()).json()
        row={"source_id":self.sid,"collection":"Fixture","group":"Example","title":"Synthetic project","summary":"Public preview","category":"AI","files":[{"name":up["name"],"file":up["file"]}],"include_extracted":True}
        self.assertEqual(c.post("/admin/intake/import",json=row).status_code,401)
        peek=c.post("/admin/intake/preview",headers=A,json=row)
        self.assertIn("会员测试正文",peek.json()["files"][0]["text"])
        res=c.post("/admin/intake/import",headers=A,json=row)
        self.assertEqual(res.status_code,200)
        item_id=res.json()["id"]
        self.assertTrue(c.get("/admin/intake/existing",headers=A,params={"source_id":self.sid,"collection":"Fixture","group":"Example"}).json()["exists"])
        self.assertEqual(c.post("/admin/intake/import",headers=A,json=row).json()["status"],"existing")
        detail=c.get(f"/admin/intelligence/{item_id}",headers=A).json()
        self.assertFalse(detail["has_tutorial"])
        self.assertFalse(detail["resources"][0]["deliverable"])
        c.put(f"/admin/intelligence/{item_id}/status",headers=A,json={"status":"published"})
        public=c.get("/intelligence").json()
        self.assertEqual(public["total"],1)
        self.assertEqual(public["items"][0]["website_path"],f"/?id={item_id}")
        self.assertNotIn("会员测试正文",c.get("/intelligence").text)
        self.assertEqual(c.get("/intelligence",params={"has_tutorial":True}).json()["total"],0)
        self.assertEqual(c.get(f"/intelligence/{item_id}/content").status_code,403)
        u=c.post("/admin/users",headers=A).json()
        c.put(f"/admin/users/{u['id']}/membership",headers=A,json={"member_until":int(time.time())+100})
        token={"Authorization":"Bearer "+u["token"]}
        self.assertIn("会员测试正文",c.get(f"/intelligence/{item_id}/content",headers=token).json()["content"])
        self.assertEqual(c.get(f"/intelligence/{item_id}/resources",headers=token).json(),[])
        bad={**row,"group":"invalid","files":[{"name":"bad.txt","file":"../bad.txt"}]}
        self.assertEqual(c.post("/admin/intake/import",headers=A,json=bad).status_code,422)

    def test_radar_scan_logged_and_not_auto_published(self):
        c=self.c
        config={"source_id":self.sid,"name":"AI cases","provider":"github","keywords":["AI"],"permission_note":"Synthetic fixture only","enabled":True}
        self.assertEqual(c.post("/admin/radar/rules",json=config).status_code,401)
        rule=c.post("/admin/radar/rules",headers=A,json=config).json()
        data={"external_id":"github:1","title":"Example/public-project","summary":"Source description","source_url":"https://github.com/example/public-project","category":"软件开发","kind":"signal","tags":["GitHub"],"published_at":0,"meta":{"stars":12}}
        with patch.dict(os.environ,{"RADAR_DISABLE_NETWORK":"0"}), patch("backend.public_radar.fetch_candidates",return_value=([data],1,0)):
            first=c.post(f"/admin/radar/rules/{rule['id']}/run",headers=A).json()
            self.assertEqual(first["status"],"success")
            self.assertEqual(first["imported"],1)
            self.assertEqual(c.get("/intelligence").json()["total"],0)
            second=c.post(f"/admin/radar/rules/{rule['id']}/run",headers=A).json()
            self.assertEqual(second["skipped"],1)
        with patch.dict(os.environ,{"RADAR_DISABLE_NETWORK":"1"}):
            self.assertEqual(c.post(f"/admin/radar/rules/{rule['id']}/run",headers=A).status_code,409)
        with patch.dict(os.environ,{"RADAR_DISABLE_NETWORK":"0"}),patch("backend.public_radar.fetch_candidates",return_value=([],0,1)):
            self.assertEqual(c.post(f"/admin/radar/rules/{rule['id']}/run",headers=A).json()["status"],"failed")

    def test_github_adapter_public_and_time_filter(self):
        now=int(time.time())
        stamp=datetime.fromtimestamp(now,timezone.utc).isoformat()
        def fixture(req):
            self.assertEqual(req.url.host,"api.github.com")
            self.assertIn("is:public",req.url.params["q"])
            common={"full_name":"example/public-project","description":"AI micro SaaS subscription business with paying customers","pushed_at":stamp,"created_at":stamp,"stargazers_count":10}
            return httpx.Response(200,json={"items":[{**common,"id":1,"private":False},{**common,"id":2,"private":True}]})
        rule=RuleInput(source_id=self.sid,name="test",provider="github",keywords=["AI"],permission_note="Synthetic")
        with httpx.Client(transport=httpx.MockTransport(fixture)) as client:
            rows,fetched,partial=fetch_candidates(rule,client,now)
        self.assertEqual((len(rows),fetched,partial),(1,2,0))
        self.assertEqual(rows[0]["external_id"],"github:1")

    def test_hn_adapter_keyword_filter(self):
        now=int(time.time())
        def fixture(req):
            self.assertEqual(req.url.host,"hacker-news.firebaseio.com")
            if "/item/" not in req.url.path:
                return httpx.Response(200,json=[1,2])
            i=int(req.url.path.rsplit("/",1)[1].split(".")[0])
            return httpx.Response(200,json={"id":i,"type":"story","title":"AI side project with paying customers" if i==1 else "Unrelated","time":now})
        rule=RuleInput(source_id=self.sid,name="test",provider="hackernews",keywords=["side project"],permission_note="Synthetic")
        with httpx.Client(transport=httpx.MockTransport(fixture)) as client:
            rows,fetched,partial=fetch_candidates(rule,client,now)
        self.assertEqual((len(rows),fetched,partial),(1,2,0))
        self.assertEqual(rows[0]["external_id"],"hn:1")

if __name__=="__main__":
    unittest.main()
