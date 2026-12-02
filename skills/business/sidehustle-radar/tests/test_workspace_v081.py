"""Actual V0.8.1 UI and safe reading acceptance. Isolated synthetic fixtures."""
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
from backend.reader import reading_view
from test_portal_v08 import A, TOKEN, PNG, setup_rows

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None

CONTENT = """# 合成教程

## 真实格式测试

**加粗**，列表及表格。

- 第一项
- 第二项

| A | B |
| --- | --- |
| 1 | 2 |

<img src="resource:fixture.png" alt="验收图片" onerror="window.bad=true">
<img src="https://example.invalid/remote.png" alt="外部图">
<img src="resource:private.png" alt="未授权图片">
<script>window.bad=true</script><iframe src="https://example.invalid/frame"></iframe>
<a href="javascript:alert(1)">危险链接</a>

最后一行不可截断。
"""


def prepare(c):
    sid,iid,nid,body,user=setup_rows(c)
    approved=c.post("/admin/resources/upload?filename=fixture.png",headers=A,content=PNG).json()
    denied=c.post("/admin/resources/upload?filename=private.png",headers=A,content=PNG).json()
    body["content"]=CONTENT
    body["resources"] += [{"name":"fixture.png","file":approved["file"],"deliverable":True},
                          {"name":"private.png","file":denied["file"],"deliverable":False}]
    c.put("/admin/intelligence",headers=A,json=body).raise_for_status()
    c.put(f"/admin/intelligence/{iid}/status",headers=A,json={"status":"published"}).raise_for_status()
    return iid,user


class ReaderTest(unittest.TestCase):
    def test_parser_formats_and_sanitizes(self):
        rows=[(1,{"name":"fixture.png","file":"test.png"}),(2,{"name":"duplicate.png","file":"x.png"}),(3,{"name":"duplicate.png","file":"y.png"})]
        result=reading_view(9,CONTENT+"\n\n![重复图片](resource:duplicate.png)\n",rows)
        self.assertEqual(result["images"],[{"index":1,"name":"fixture.png","download_path":"/intelligence/9/resources/1/download"}])
        for tag in ("<h1>","<h2>","<strong>","<ul>","<table>"):
            self.assertIn(tag,result["html"])
        for bad in ("<script","onerror=","<iframe","javascript:","<img","example.invalid"):
            self.assertNotIn(bad,result["html"])
        self.assertIn("最后一行不可截断",result["html"])
        self.assertIn("未关联可交付附件",result["html"])

    def test_member_only_and_original_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            with TestClient(create_app("sqlite://",TOKEN,tmp)) as c:
                iid,user=prepare(c)
                path=f"/intelligence/{iid}/content"
                self.assertEqual(c.get(path+"?render=true").status_code,403)
                U={"Authorization":"Bearer "+user["token"]}
                self.assertEqual(c.get(path,headers=U).json()["content"],CONTENT)
                self.assertNotIn("reading",c.get(path,headers=U).json())
                d=c.get(path+"?render=true",headers=U).json()
                self.assertEqual(d["content"],CONTENT)
                self.assertEqual([i["name"] for i in d["reading"]["images"]],["fixture.png"])
                self.assertEqual(c.get(d["reading"]["images"][0]["download_path"],headers=U).content,PNG)
                self.assertEqual(c.get(f"/intelligence/{iid}/resources/2/download",headers=U).status_code,404)
                self.assertNotIn("最后一行不可截断",str(c.get(f"/intelligence/{iid}").json()))
                self.assertEqual(c.post("/admin/portal/reading-preview",json={"content":CONTENT}).status_code,401)
                preview=c.post("/admin/portal/reading-preview",headers=A,json={"content":CONTENT}).json()
                self.assertEqual(preview["images"],[])
                self.assertIn("<table>",preview["html"])
                c.put(f"/admin/users/{user['id']}/membership",headers=A,json={"member_until":0}).raise_for_status()
                self.assertEqual(c.get(path+"?render=true",headers=U).status_code,403)


@unittest.skipIf(sync_playwright is None,"Optional browser")
class WorkspaceBrowser(unittest.TestCase):
    def test_all_workspaces_and_safe_member_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
            base=f"http://127.0.0.1:{port}"
            server=uvicorn.Server(uvicorn.Config(create_app("sqlite:///"+(root/"work.db").as_posix(),TOKEN,root/"resources"),host="127.0.0.1",port=port,log_level="error"))
            thread=threading.Thread(target=server.run,daemon=True);thread.start()
            errors=[];external=[]
            try:
                with httpx.Client(base_url=base,trust_env=False,timeout=10) as c:
                    for _ in range(100):
                        try:
                            if c.get("/health").is_success:break
                        except httpx.HTTPError:pass
                        time.sleep(.05)
                    else:self.fail("Server not ready")
                    iid,user=prepare(c)
                    with sync_playwright() as p:
                        browser=p.chromium.launch(headless=True,executable_path=os.environ.get("RADAR_BROWSER_EXECUTABLE") or None)
                        page=browser.new_page(viewport={"width":1440,"height":1000})
                        page.on("pageerror",lambda e:errors.append(str(e)))
                        page.on("dialog",lambda d:d.accept())
                        page.on("request",lambda req:external.append(req.url) if "example.invalid" in req.url else None)
                        page.goto(base+"/ops")
                        page.locator("#loginToken").fill(TOKEN)
                        page.get_by_role("button",name="连接工作台",exact=True).click()
                        expect(page.locator("#workflowCounts")).to_be_visible()
                        def nav(name):
                            page.locator("#nav").get_by_role("button",name=name,exact=True).click()
                        def sub(name):
                            page.locator("#subNav").get_by_role("button",name=name,exact=True).click()
                        def visible(id):
                            expect(page.locator("#"+id)).to_be_visible()
                            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),1440)
                        nav("公开资讯库");visible("publicMetrics")
                        page.locator("#goDiscovery").click();visible("radarPresets")
                        page.get_by_role("tab",name="运行记录与候选",exact=True).click();visible("radarRuns")
                        page.get_by_role("tab",name="质量复查",exact=True).click();visible("qualityRefresh")
                        page.locator("#qualityRefresh").click();visible("qualityTable")
                        sub("订阅更新");visible("subscriptionWizard")
                        page.get_by_role("tab",name="运行日志",exact=True).click();visible("runTable")
                        sub("数据源管理");visible("sourceForm")
                        nav("会员资源库");visible("resourceMetrics")
                        page.locator("#resourceIntake").click();visible("folderPicker")
                        fixture=root/"fixture-folder"/"project"
                        fixture.mkdir(parents=True)
                        (fixture/"doc.md").write_text("# Synthetic",encoding="utf-8")
                        page.locator("#folderPicker").set_input_files(str(fixture.parent))
                        page.locator("#scanFolder").click();visible("folderGroups")
                        expect(page.locator("#folderStats")).to_contain_text("1 个项目候选")
                        page.get_by_role("tab",name="外部数据接口",exact=True).click();visible("goBatch")
                        nav("会员资源库");page.locator("#goResourceList").click();visible("itemTable")
                        page.locator("#itemTable").get_by_role("button",name="详情 / 编辑",exact=True).click()
                        visible("editBasics");visible("editLearning");visible("editFiles");visible("editEvidence")
                        page.locator("#previewReader").click()
                        expect(page.locator("#adminReadingPreview table")).to_be_visible()
                        expect(page.locator("#adminReadingPreview")).not_to_contain_text("window.bad=true")
                        expect(page.locator("#itemContent")).to_have_value(CONTENT)
                        page.locator("#closeEditor").click()
                        nav("内容管理");visible("queueTable")
                        page.locator("#queueStages").get_by_role("button",name="已发布",exact=True).click()
                        page.locator("#queueTable").get_by_role("button",name="原文对照").first.click();visible("contextOriginal")
                        nav("运营管理");page.locator("#goReviews").click();visible("reviewTable")
                        sub("用户与会员");visible("userTable");visible("grantForm")
                        page.set_viewport_size({"width":390,"height":844})
                        for group,subpage in [("工作台",None),("公开资讯库","主动发现情报"),("公开资讯库","订阅更新"),("公开资讯库","数据源管理"),("会员资源库","资料导入"),("内容管理","副业情报库"),("运营管理","用户反馈"),("运营管理","用户与会员")]:
                            nav(group)
                            if subpage:sub(subpage)
                            page.wait_for_timeout(100)
                            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),390,group+"/"+str(subpage))
                        page.set_viewport_size({"width":1440,"height":1000})
                        page.goto(base+f"/?id={iid}")
                        page.locator("#resourcePanel a").click()
                        page.locator("#userToken").fill(user["token"])
                        page.get_by_role("button",name="验证登录").click()
                        page.get_by_role("link",name="返回刚才的项目").click()
                        expect(page.locator("#readerBody table")).to_be_visible()
                        expect(page.locator("#readerToc")).to_contain_text("真实格式测试")
                        expect(page.locator(".reader-image-load")).to_have_count(1)
                        page.locator(".reader-image-load").click()
                        expect(page.locator(".reader-inline-image")).to_be_visible()
                        self.assertTrue(page.locator(".reader-inline-image").evaluate("(e)=>e.complete && e.naturalWidth>0"))
                        self.assertFalse(page.evaluate("Boolean(window.bad)"))
                        page.get_by_role("button",name="原文",exact=True).click()
                        expect(page.locator(".reader-original")).to_have_text(CONTENT,use_inner_text=True)
                        page.get_by_role("button",name="格式化阅读",exact=True).click()
                        expect(page.locator("#readerBody table")).to_be_visible()
                        page.locator("#memberNav").click()
                        page.get_by_role("button",name="退出登录").click()
                        page.get_by_role("link",name="返回刚才的项目").click()
                        expect(page.locator("#resourcePanel")).not_to_contain_text("最后一行不可截断")
                        self.assertEqual(errors,[])
                        self.assertEqual(external,[])
                        browser.close()
            finally:
                server.should_exit=True;thread.join(timeout=10)
                self.assertFalse(thread.is_alive())


if __name__=="__main__":
    unittest.main()
