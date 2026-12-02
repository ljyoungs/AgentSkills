"""V0.8 resource portal: actual server permissions and browser integration."""
import base64
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import httpx
import uvicorn
from fastapi.testclient import TestClient
from backend.app import create_app

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:
    sync_playwright = None

TOKEN = "synthetic-v08-admin-token-long"
A = {"Authorization": "Bearer " + TOKEN}
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=")
SECRET = "SYNTHETIC-MEMBER-BODY-DO-NOT-EXPOSE"
TITLE = "【合成验收】AI项目资源"


def setup_rows(c):
    source = c.put("/admin/sources", headers=A, json={"name":"Synthetic portal fixture","rights_note":"Synthetic local testing only","allow_preview":True,"allow_member":True})
    source.raise_for_status()
    sid = source.json()["id"]
    up = c.post("/admin/portal/covers?filename=fixture.png", headers=A, content=PNG)
    up.raise_for_status()
    cover = up.json()["cover_file"]
    attachment = c.post("/admin/resources/upload?filename=fixture.txt",headers=A,content=b"SYNTHETIC-FILE")
    attachment.raise_for_status()
    body = {"source_id":sid,"external_id":"portal-project","title":TITLE,"summary":"合成界面验收资料，不是真实副业教程。","category":"AI副业","kind":"project","published_at":0,"content":SECRET,
            "has_tutorial":True,"resources":[{"name":"fixture.txt","file":attachment.json()["file"],"deliverable":True}],
            "presentation":{"outline":["合成目录第一项","合成目录第二项"],"cover_file":cover}}
    item = c.put("/admin/intelligence",headers=A,json=body)
    item.raise_for_status()
    iid=item.json()["id"]
    note=c.put("/admin/intelligence",headers=A,json={"source_id":sid,"external_id":"portal-news","title":"【合成验收】公开资讯","summary":"合成资讯，不附教程。","category":"AI副业","kind":"case","published_at":0})
    note.raise_for_status()
    nid=note.json()["id"]
    c.put(f"/admin/intelligence/{nid}/status",headers=A,json={"status":"published"}).raise_for_status()
    u=c.post("/admin/users",headers=A).json()
    c.put(f"/admin/users/{u['id']}/membership",headers=A,json={"member_until":int(time.time())+3600}).raise_for_status()
    return sid,iid,nid,body,u


class PortalTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.c=TestClient(create_app("sqlite://",TOKEN,self.tmp.name))
        self.c.__enter__()
        self.addCleanup(self.c.__exit__,None,None,None)

    def test_libraries_and_public_cover(self):
        c=self.c
        sid,iid,nid,body,u=setup_rows(c)
        self.assertEqual(c.get(f"/intelligence/{iid}/cover").status_code,404)
        self.assertEqual(c.get("/intelligence?library=resources").json()["total"],0)
        self.assertEqual(c.post("/admin/portal/covers?filename=test.png",content=PNG).status_code,401)
        self.assertEqual(c.post("/admin/portal/covers?filename=test.png",headers=A,content=b"<html>invalid</html>").status_code,415)
        c.put(f"/admin/intelligence/{iid}/status",headers=A,json={"status":"published"}).raise_for_status()
        pr=c.get("/intelligence?library=resources").json()
        self.assertEqual([x["id"] for x in pr["items"]],[iid])
        self.assertEqual(c.get("/intelligence?library=news").json()["items"][0]["id"],nid)
        self.assertEqual(c.get("/categories?library=resources").json(),[{"category":"AI副业","count":1}])
        self.assertEqual(c.get("/admin/library?library=resources",headers=A).json()["total"],1)
        public=c.get(f"/intelligence/{iid}").json()
        self.assertEqual(public["presentation"]["outline"],body["presentation"]["outline"])
        self.assertNotIn("cover_file",public["presentation"])
        self.assertNotIn(SECRET,str(public))
        cover=c.get(public["presentation"]["cover_path"])
        self.assertEqual(cover.content,PNG)
        self.assertEqual(cover.headers["content-type"],"image/png")
        self.assertEqual(c.get(f"/intelligence/{iid}/content").status_code,403)
        self.assertEqual(c.get(f"/intelligence/{iid}/resources").status_code,403)
        user={"Authorization":"Bearer "+u["token"]}
        self.assertEqual(c.get(f"/intelligence/{iid}/content",headers=user).json()["content"],SECRET)
        files=c.get(f"/intelligence/{iid}/resources",headers=user).json()
        self.assertEqual(c.get(files[0]["download_path"],headers=user).content,b"SYNTHETIC-FILE")
        c.put("/admin/sources",headers=A,json={"name":"Synthetic portal fixture","rights_note":"Revoked","allow_preview":False,"allow_member":False}).raise_for_status()
        self.assertEqual(c.get(public["presentation"]["cover_path"]).status_code,404)
        self.assertEqual(c.get("/intelligence?library=resources").json()["total"],0)

    def test_presentation_review_version_and_legacy_import(self):
        c=self.c
        sid,iid,nid,body,u=setup_rows(c)
        c.put(f"/admin/intelligence/{iid}/status",headers=A,json={"status":"published"}).raise_for_status()
        old=c.get(f"/admin/intelligence/{iid}",headers=A).json()
        legacy={k:v for k,v in body.items() if k!="presentation"}
        self.assertTrue(c.put("/admin/intelligence",headers=A,json=legacy).json()["unchanged"])
        invalid={**body,"presentation":{"outline":["目录"],"cover_file":"uploads/private.png"}}
        self.assertEqual(c.put("/admin/intelligence",headers=A,json=invalid).status_code,422)
        new={**body,"presentation":{**body["presentation"],"outline":["合成目录修订"]},"expected_version":old["version"]}
        c.put("/admin/intelligence",headers=A,json=new).raise_for_status()
        current=c.get(f"/admin/intelligence/{iid}",headers=A).json()
        self.assertEqual(current["status"],"draft")
        self.assertNotEqual(current["version"],old["version"])
        self.assertEqual(c.put("/admin/intelligence",headers=A,json=new).status_code,409)
        self.assertEqual(c.get(f"/intelligence/{iid}/cover").status_code,404)
        self.assertEqual(c.put(f"/admin/intelligence/{iid}/status",headers=A,json={"status":"published","version":old["version"]}).status_code,409)
        c.put("/admin/intelligence",headers=A,json={**body,"presentation":None,"expected_version":current["version"]}).raise_for_status()
        self.assertIsNone(c.get(f"/admin/intelligence/{iid}",headers=A).json()["presentation"])

    def test_legacy_route_and_portal_assets(self):
        c=self.c
        self.assertIn("/portal.js",c.get("/").text)
        self.assertIn("script-src 'self'",c.get("/").headers["content-security-policy"])
        self.assertEqual(c.get("/portal.js").status_code,200)
        self.assertEqual(c.get("/portal.css").status_code,200)
        self.assertEqual(c.get("/legacy").status_code,200)


@unittest.skipIf(sync_playwright is None,"Optional browser")
class PortalBrowserTest(unittest.TestCase):
    def test_live_portal_and_admin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            base=f"http://127.0.0.1:{port}"
            app=create_app("sqlite:///"+(root/"portal.db").as_posix(),TOKEN,root/"resources")
            server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,log_level="error"))
            thread=threading.Thread(target=server.run,daemon=True)
            thread.start()
            errors=[]
            try:
                with httpx.Client(base_url=base,trust_env=False,timeout=10) as api:
                    for _ in range(100):
                        try:
                            if api.get("/health").is_success:break
                        except httpx.HTTPError:pass
                        time.sleep(.05)
                    else:self.fail("Server not ready")
                    sid,iid,nid,body,u=setup_rows(api)
                    api.put(f"/admin/intelligence/{iid}/status",headers=A,json={"status":"published"}).raise_for_status()
                    with sync_playwright() as p:
                        browser=p.chromium.launch(headless=True,executable_path=os.environ.get("RADAR_BROWSER_EXECUTABLE") or None)
                        page=browser.new_page(viewport={"width":1440,"height":1000})
                        page.on("pageerror",lambda e:errors.append(str(e)))
                        page.on("dialog",lambda d:d.accept())
                        page.goto(base+"/")
                        expect(page.locator(".resource-card")).to_have_count(1)
                        expect(page.locator(".news-card")).to_have_count(1)
                        page.locator(".resource-card").click()
                        expect(page.locator("#detailBody")).to_contain_text("合成目录第一项")
                        expect(page.locator("#resourcePanel")).not_to_contain_text(SECRET)
                        page.locator("#resourcePanel a").click()
                        page.locator("#userToken").fill(u["token"])
                        page.get_by_role("button",name="验证登录").click()
                        expect(page.locator("#memberNav")).to_have_text("我的 VIP")
                        page.get_by_role("link",name="返回刚才的项目").click()
                        expect(page.locator("#resourcePanel")).to_contain_text(SECRET)
                        with page.expect_download() as dl:
                            page.get_by_role("button",name="下载文件",exact=True).click()
                        self.assertEqual(Path(dl.value.path()).read_bytes(),b"SYNTHETIC-FILE")
                        page.locator("#memberNav").click()
                        page.get_by_role("button",name="退出登录").click()
                        page.get_by_role("link",name="返回刚才的项目").click()
                        expect(page.locator("#resourcePanel")).not_to_contain_text(SECRET)
                        page.locator("#searchInput").fill("合成验收")
                        page.locator("#headerSearch button").click()
                        expect(page.locator(".resource-card")).to_have_count(1)
                        expect(page.locator(".news-card")).to_have_count(1)
                        page.locator('[data-nav="skill"]').click()
                        page.locator("#skillQuery").fill("AI项目")
                        page.locator("#skillForm button").click()
                        expect(page.locator(".skill-result")).to_have_count(1)
                        page.locator(".skill-result a").click()
                        expect(page.locator("#detailBody h1")).to_have_text(TITLE)
                        page.set_viewport_size({"width":390,"height":844})
                        page.goto(base+"/?id="+str(iid))
                        expect(page.locator("#detailBody h1")).to_have_text(TITLE)
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),390)
                        page.set_viewport_size({"width":1440,"height":1000})
                        page.goto(base+"/ops")
                        page.locator("#loginToken").fill(TOKEN)
                        page.get_by_role("button",name="连接工作台",exact=True).click()
                        page.locator("#nav").get_by_role("button",name="会员资源库",exact=True).click()
                        expect(page.locator("#resourceMetrics")).to_contain_text("已公开且有完整教程")
                        page.locator("#goResourceList").click()
                        expect(page.locator("#itemTable")).to_contain_text(TITLE)
                        expect(page.locator("#itemTable")).not_to_contain_text("公开资讯")
                        page.locator("#itemTable").get_by_role("button",name="详情 / 编辑",exact=True).click()
                        expect(page.locator("#itemOutline")).to_have_value("合成目录第一项\n合成目录第二项")
                        page.locator("#itemOutline").fill("合成目录：后台修订")
                        page.get_by_role("button",name="保存草稿",exact=True).click()
                        expect(page.locator("#itemState")).to_have_text("待审核")
                        updated=api.get(f"/admin/intelligence/{iid}",headers=A).json()
                        self.assertEqual(updated["presentation"]["outline"],["合成目录：后台修订"])
                        self.assertEqual(api.get(f"/intelligence/{iid}").status_code,404)
                        page.locator("#publish").click()
                        expect(page.locator("#itemState")).to_have_text("已发布")
                        self.assertEqual(api.get(f"/intelligence/{iid}").json()["presentation"]["outline"],["合成目录：后台修订"])
                        self.assertEqual(errors,[])
                        browser.close()
            finally:
                server.should_exit=True
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())


if __name__=="__main__":
    unittest.main()
