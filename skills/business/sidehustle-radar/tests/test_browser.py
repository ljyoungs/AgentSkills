"""Optional isolated browser smoke test; no real credentials or network data."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
import httpx

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright=None

@unittest.skipIf(sync_playwright is None,"Optional: pip install playwright; python -m playwright install chromium")
class BrowserSmoke(unittest.TestCase):
    def test_operator_console(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            token="synthetic-browser-operator-key"
            env={**os.environ,"RADAR_ADMIN_TOKEN":token,"RADAR_DATABASE_URL":"sqlite:///"+(root/"test.db").as_posix(),"RADAR_RESOURCE_DIR":str(root/"resources"),"RADAR_DISABLE_NETWORK":"1"}
            base=f"http://127.0.0.1:{port}"
            proc=subprocess.Popen([sys.executable,"-m","uvicorn","backend.app:app","--host","127.0.0.1","--port",str(port)],cwd=Path(__file__).resolve().parents[1],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                with httpx.Client(timeout=1,trust_env=False) as client:
                    for _ in range(100):
                        try:
                            if client.get(base+"/health").status_code==200:
                                break
                        except httpx.HTTPError:
                            pass
                        if proc.poll() is not None:
                            self.fail("Backend exited")
                        time.sleep(.15)
                    else:
                        self.fail("Backend did not start")
                with sync_playwright() as p:
                    browser=p.chromium.launch(headless=True, executable_path=os.environ.get("RADAR_BROWSER_EXECUTABLE") or None)
                    try:
                        page=browser.new_page()
                        errors=[]
                        page.on("pageerror",lambda err: errors.append(str(err)))
                        page.on("dialog",lambda dialog: dialog.accept())
                        page.goto(base+"/ops")
                        page.locator("#loginToken").fill(token)
                        page.get_by_role("button",name="连接工作台").click()
                        page.locator("#nav").get_by_role("button",name="公开资讯库",exact=True).click()
                        page.get_by_role("button",name="维护来源权限",exact=True).click()
                        page.locator("#sourceName").fill("Synthetic browser source")
                        page.locator("#sourceRights").fill("Synthetic browser fixture only")
                        page.locator("#sourcePreview").check()
                        page.get_by_role("button",name="保存来源").click()
                        page.locator("#sourceTable").get_by_text("Synthetic browser source",exact=True).wait_for()
                        page.locator("#nav").get_by_role("button",name="内容管理",exact=True).click()
                        page.get_by_role("button",name="副业情报库",exact=True).click()
                        page.locator("#itemSource option").filter(has_text="Synthetic browser source").wait_for(state="attached")
                        page.get_by_role("button",name="新增情报",exact=True).click()
                        page.locator("#itemSource").select_option(label="Synthetic browser source (#1)")
                        page.locator("#itemName").fill("Synthetic browser project")
                        page.locator("#itemSummary").fill("Browser preview")
                        page.get_by_role("button",name="保存草稿").click()
                        expect(page.locator("#itemState")).to_have_text("待审核")
                        page.get_by_role("button",name="返回内容整理").click()
                        page.locator("#queueTable").get_by_text("Synthetic browser project",exact=True).wait_for()
                        page.get_by_role("button",name="原文对照",exact=True).click()
                        expect(page.locator("#contextTitle")).to_have_text("Synthetic browser project")
                        page.locator("#queueTable input[data-queue-id]").check()
                        page.get_by_role("button",name="审核发布已勾选").click()
                        page.locator("#status").get_by_text("已发布 1 条",exact=False).wait_for()
                        page.locator("#nav").get_by_role("button",name="运营管理",exact=True).click()
                        page.get_by_role("button",name="管理用户",exact=True).click()
                        page.get_by_role("button",name="创建测试用户").click()
                        page.locator("#userResult").get_by_text("用户 #1",exact=False).wait_for()
                        self.assertEqual(errors,[])
                    finally:
                        browser.close()
            finally:
                if proc.poll() is None:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                    else:
                        proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
