"""Real local browser/API workflow; only external feeds are synthetic fixtures.

No platform account, model, payment service or production database is used.
Set RADAR_BROWSER_EXECUTABLE for a system Chromium, or install Playwright Chromium.
RADAR_EVIDENCE_DIR optionally saves screenshots containing only synthetic records.
"""
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None

from backend.app import create_app

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "scripts"))
from radar_worker import run_one


FEED = """<rss><channel><item><guid>synthetic-feed-1</guid>
<title>合成验收：副业软件订阅经营复盘</title>
<description>用于验收的合成摘录：订阅工具通过客户付费获得收入，经营过程需要核实。</description>
<link>https://example.com/synthetic-case</link></item></channel></rss>""".encode()


@unittest.skipIf(sync_playwright is None, "Optional: install Playwright and Chromium")
class BrowserWorkflow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.token = "synthetic-workflow-browser-admin"
        self.env = patch.dict(os.environ, {"RADAR_DISABLE_NETWORK": "0", "RADAR_FEED_HOSTS": "feeds.example.com"})
        self.env.start()
        self.addCleanup(self.env.stop)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        app = create_app("sqlite:///" + (root / "browser.db").as_posix(), self.token, str(root / "resources"))
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.api = httpx.Client(base_url=self.base, headers={"Authorization": "Bearer " + self.token}, timeout=10, trust_env=False)
        self.addCleanup(self.api.close)
        for _ in range(100):
            try:
                if self.api.get("/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if not self.thread.is_alive():
                self.fail("Isolated backend exited")
            time.sleep(.05)
        else:
            self.fail("Isolated backend did not start")
        self.pw = sync_playwright().start()
        self.addCleanup(self.pw.stop)
        self.browser = self.pw.chromium.launch(headless=True, executable_path=os.environ.get("RADAR_BROWSER_EXECUTABLE") or None)
        self.addCleanup(self.browser.close)
        self.page = self.browser.new_page(viewport={"width": 1440, "height": 1000})
        self.page.set_default_timeout(8000)
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("dialog", lambda dialog: dialog.accept())
        self.page.goto(self.base + "/ops")
        self.page.locator("#loginToken").fill(self.token)
        self.page.get_by_role("button", name="连接工作台", exact=True).click()
        expect(self.page.locator("#workflowCounts")).to_be_visible()

    def stop_server(self):
        self.server.should_exit = True
        self.thread.join(timeout=10)
        self.assertFalse(self.thread.is_alive(), "Isolated backend did not stop")

    def evidence(self, name):
        directory = os.environ.get("RADAR_EVIDENCE_DIR")
        if directory:
            path = Path(directory)
            path.mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=str(path / name), full_page=True)

    def nav(self, name):
        self.page.locator("#nav").get_by_role("button", name=name, exact=True).click()

    def test_reviewed_payment_filter_and_original_on_mobile(self):
        with patch.dict(os.environ, {"RADAR_LOCAL_RESEARCH":"1"}):
            self.api.post("/admin/starter/import",json={"local_publish":True}).raise_for_status()
        page=self.page
        page.set_viewport_size({"width":390,"height":844})
        page.goto(self.base+"/legacy")
        page.locator("#evidenceFilter").select_option("test_only")
        expect(page.locator("#total")).to_have_text("1 条")
        page.locator("#list .entry").click()
        expect(page.locator("#detailBody")).to_contain_text("原文仅披露自测单")
        expect(page.locator("#detailBody")).to_contain_text("3 美元")
        expect(page.get_by_role("link",name="查看原始情报")).to_have_attribute("href","https://www.v2ex.com/t/1249181")
        page.locator("#evidenceFilter").select_option("crowdfunding")
        expect(page.locator("#detailBody")).not_to_contain_text("3 美元")
        page.locator("#list .entry").filter(has_text="众筹").click()
        expect(page.locator("#detailBody")).to_contain_text("6,291")
        expect(page.get_by_role("link",name="补充来源",exact=False)).to_have_attribute(
            "href","https://www.kickstarter.com/projects/lostdutchman/the-wyrd-of-stromgard")
        self.assertFalse(page.evaluate("document.documentElement.scrollWidth > innerWidth"))
        self.assertEqual(self.errors,[])

    def test_subscription_to_published_site(self):
        page = self.page
        self.evidence("workflow-home-empty.png")
        self.nav("公开资讯库")
        page.locator("#goSubscription").click()
        expect(page.locator("#jobEditor")).to_be_hidden()
        page.locator("#wizardName").fill("合成验收订阅")
        page.locator("#wizardUrl").fill("https://feeds.example.com/startup.xml")
        page.locator("#wizardNote").fill("Synthetic browser fixture: collection only, publication requires separate review")
        with patch("backend.feed_support.fetch_feed", return_value=FEED) as external_feed:
            page.locator("#wizardSaveTest").click()
            expect(page.locator("#previewTable")).to_contain_text("合成验收：副业软件订阅经营复盘")
            external_feed.assert_called_once_with("https://feeds.example.com/startup.xml")
        self.assertEqual(self.api.get("/admin/workflow/queue").json()["total"], 0, "Preview must not import items")
        expect(page.locator("#previewRun")).to_have_text("配置并启用后获取")
        page.locator("#previewRun").click()
        expect(page.locator("#jobEditor")).to_be_visible()
        page.locator("#jobEnabled").check()
        page.get_by_role("button", name="保存任务", exact=True).click()
        expect(page.locator("#jobEditor")).to_be_hidden()
        page.locator("#jobTable").get_by_role("button", name="正式获取", exact=True).click()
        expect(page.locator("#status")).to_contain_text("已排队")
        # Real worker protocol and real persistence; the external download alone is a fixture.
        result = run_one(self.api, fetch=lambda url: FEED)
        self.assertEqual((result["status"], result["imported"]), ("success", 1))
        self.nav("工作台")
        expect(page.locator("#recentRuns")).to_contain_text("订阅更新")
        self.evidence("workflow-home-collected.png")
        self.nav("内容管理")
        page.locator("#queueStages").get_by_role("button", name="待整理", exact=True).click()
        expect(page.locator("#queueTable")).to_contain_text("合成验收：副业软件订阅经营复盘")
        page.get_by_role("button", name="原文对照", exact=True).click()
        expect(page.locator("#contextOriginal")).to_contain_text("用于验收的合成摘录")
        expect(page.locator("#contextIssues")).to_contain_text("未允许")
        self.evidence("workflow-original-comparison.png")
        page.get_by_role("button", name="管理来源权限", exact=True).click()
        page.locator("#sourcePreview").check()
        page.get_by_role("button", name="保存来源", exact=True).click()
        page.get_by_role("button", name="返回这条情报", exact=True).click()
        page.get_by_role("button", name="编辑完整资料", exact=True).click()
        expect(page.locator("#itemState")).to_have_text("待整理")
        reviewed = "合成验收项目：介绍订阅软件的经营过程。该条只验证产品工作流，不是实际收入案例。"
        page.locator("#itemSummary").fill(reviewed)
        page.locator("#itemKind").select_option("case")
        page.locator("#evidenceEditor summary").click()
        page.locator("#notePayment").select_option("not_established")
        page.locator("#noteAttribution").fill("合成测试作者")
        page.locator("#noteFinding").fill("测试材料只提供服务报价。")
        page.locator("#noteCaveat").fill("合成材料没有已付款记录。")
        page.locator("#noteChecked").fill("2026-11-30")
        page.get_by_role("button", name="保存草稿", exact=True).click()
        expect(page.locator("#itemState")).to_have_text("待审核")
        page.locator("#backToQueue").click()
        page.get_by_role("button", name="原文对照", exact=True).click()
        expect(page.locator("#contextOriginal")).to_contain_text("用于验收的合成摘录")
        expect(page.locator("#contextSummary")).to_contain_text(reviewed)
        expect(page.locator("#contextSummary")).to_contain_text("测试材料只提供服务报价。")
        page.locator("#queueTable input[data-queue-id]").check()
        page.get_by_role("button", name="审核发布已勾选", exact=True).click()
        expect(page.locator("#status")).to_contain_text("已发布 1 条")
        expect(page.locator("#nextSteps")).to_contain_text("网站和 Skill")
        with httpx.Client(base_url=self.base, trust_env=False) as anonymous:
            public = anonymous.get("/intelligence").json()
        self.assertEqual(public["total"], 1)
        self.assertEqual(public["items"][0]["summary"], reviewed)
        page.goto(self.base + "/legacy")
        page.locator("#list").get_by_text("合成验收：副业软件订阅经营复盘", exact=True).click()
        expect(page.locator("#detailBody")).to_contain_text(reviewed)
        self.evidence("workflow-public-site.png")
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator("#detailBody")).to_contain_text(reviewed)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 390)
        self.evidence("workflow-public-mobile.png")
        page.goto(self.base + "/ops")
        page.locator("#loginToken").fill(self.token)
        page.get_by_role("button", name="连接工作台", exact=True).click()
        self.nav("内容管理")
        page.locator("#queueStages").get_by_role("button", name="已发布", exact=True).click()
        expect(page.locator("#queueTable")).to_contain_text("合成验收")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 390)
        self.assertGreaterEqual(page.locator("#queueTable .queue-title").bounding_box()["width"], 200, "Mobile titles must remain readable")
        expect(page.locator("#queueTable").get_by_role("button", name="原文对照", exact=True)).to_be_visible()
        self.evidence("workflow-queue-mobile.png")
        self.assertEqual(self.errors, [])

    def test_review_conflict_is_visible_and_not_published(self):
        source = self.api.put("/admin/sources", json={"name": "Synthetic conflict source", "allow_preview": True, "rights_note": "Synthetic fixture only"}).json()["id"]
        body = {"source_id": source, "external_id": "conflict", "title": "合成验收：并发修改", "summary": "已审核的合成简介", "published_at": 0}
        item = self.api.put("/admin/intelligence", json=body).json()["id"]
        self.nav("内容管理")
        self.page.locator("#queueTable input[data-queue-id]").check()
        changed = {**body, "summary": "另一运营者刚修改的合成简介，尚未重新审核"}
        self.assertEqual(self.api.put("/admin/intelligence", json=changed).status_code, 200)
        self.page.locator("#queuePublish").click()
        expect(self.page.locator("#status")).to_contain_text("已发布 0 条")
        expect(self.page.locator("#status")).to_contain_text("变化")
        self.assertEqual(self.api.get(f"/admin/intelligence/{item}").json()["status"], "draft")
        self.page.get_by_role("button", name="原文对照", exact=True).click()
        self.page.get_by_role("button", name="编辑完整资料", exact=True).click()
        expect(self.page.locator("#itemSummary")).to_have_value(changed["summary"])
        newest = {**changed, "summary": "并发保存的新内容，必须保留"}
        self.assertEqual(self.api.put("/admin/intelligence", json=newest).status_code, 200)
        self.page.locator("#itemSummary").fill("浏览器中的过期编辑，不得覆盖新内容")
        self.page.get_by_role("button", name="保存草稿", exact=True).click()
        expect(self.page.locator("#status")).to_contain_text("HTTP 409")
        self.assertEqual(self.api.get(f"/admin/intelligence/{item}").json()["summary"], newest["summary"])
        self.page.locator("#closeEditor").click()
        self.page.locator("#itemTable").get_by_role("button", name="详情 / 编辑", exact=True).click()
        expect(self.page.locator("#itemSummary")).to_have_value(newest["summary"])
        # An externally changed source permission must invalidate an open editor's review.
        self.api.put("/admin/sources", json={"name": "Synthetic conflict source", "allow_preview": True, "rights_note": "Changed synthetic source rights"})
        self.page.locator("#publish").click()
        expect(self.page.locator("#status")).to_contain_text("内容或来源权限已经变化")
        self.assertEqual(self.api.get(f"/admin/intelligence/{item}").json()["status"], "draft")
        self.assertEqual(self.errors, [])
