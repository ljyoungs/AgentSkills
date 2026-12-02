"""Synthetic fixtures for the isolated launcher demo only; never real side-hustle intelligence."""
import os
import time
import struct
import zlib
from pathlib import Path
import httpx

SOURCE = "【演示】合成情报来源（非真实数据）"

def sample_image(path):
    # Original geometric test fixture, not third-party course content or real metrics.
    if path.exists():
        return
    width,height=640,240
    def pixel(x,y):
        if 26<=x<width-26 and 24<=y<height-24:
            if 45<x<185 and 58<y<182:return (82,133,103)
            if 250<x<390 and 58<y<182:return (202,177,118)
            if 455<x<595 and 58<y<182:return (111,153,160)
            if 185<=x<=250 or 390<=x<=455:
                if 115<y<125:return (82,110,93)
            return (246,249,243)
        return (225,235,222)
    raw=b"".join(b"\0"+bytes(c for x in range(width) for c in pixel(x,y)) for y in range(height))
    def chunk(name,data):
        return struct.pack(">I",len(data))+name+data+struct.pack(">I",zlib.crc32(name+data)&0xffffffff)
    path.write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",width,height,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(raw))+chunk(b"IEND",b""))


DEMO_READING = """# 合成教程阅读验收

这份材料仅用于检查系统展示和访问权限，不是实际副业教程，也不包含收益数据。

## 第一部分 · 格式化阅读

- 原始 Markdown 完整保存
- 标题、列表、表格与代码块可读
- 会员正文与附件由后端授权

| 验收对象 | 预期效果 |
| --- | --- |
| 结构化段落 | 正常显示 |
| 关联附件 | 权限校验 |
| 原文切换 | 保留内容 |

## 第二部分 · 内嵌图片

![合成三块流程示意](resource:demo-reader.png)

## 第三部分 · 代码块

以下仅为格式化显示示例，不自动执行。

```text
synthetic reader fixture
```
"""


def seed(base, admin, folder: Path):
    if base.split(":")[0:2] != ["http", "//127.0.0.1"] or folder.name != "demo":
        raise ValueError("Demo seeding is restricted to the isolated loopback launcher")
    with httpx.Client(base_url=base, headers={"Authorization":"Bearer "+admin},
                      timeout=20, follow_redirects=False, trust_env=False) as c:
        def call(method,path,data=None):
            response=c.request(method,path,json=data)
            response.raise_for_status()
            return response.json()
        existing=call("GET","/admin/sources")
        if existing and not any(s["name"]==SOURCE for s in existing):
            raise RuntimeError("Refuse to seed a non-demo database")
        src=next((row for row in existing if row["name"]==SOURCE), None)
        if src is None:
            src=call("PUT","/admin/sources",dict(name=SOURCE,allow_preview=True,allow_member=True,
                 rights_note="仅用于隔离本地演示；全部为合成测试文本，不是商业案例或收益证明"))
        sid=src["id"]
        resources=folder/"resources"
        resources.mkdir(parents=True,exist_ok=True)
        sample=resources/"demo-checklist.txt"
        if not sample.exists():
            sample.write_text("SYNTHETIC DEMO FILE\n仅用于验证附件访问权限和下载流程。\n不包含真实副业教程或收益信息。\n",encoding="utf-8")
        sample_image(resources/"demo-reader.png")
        examples=[
            ("project-ai","【演示】AI 工具服务","AI工具","project","演示如何展示实操项目简介与会员附件。",["AI","工具"],True),
            ("case-content","【演示】内容创作者商业案例","内容创作","case","演示只有商业案例、没有完整教程的情报。",["内容","商业认知"],False),
            ("signal-saas","【演示】个人软件订阅模式","软件服务","signal","演示机会情报与分类搜索。",["SaaS","订阅"],False),
            ("draft-review","【演示】待审核资源记录","其他","project","演示审核状态：未发布不能被普通 Skill 查询。",["待审核"],False)
        ]
        # Do not overwrite operator edits on repeated startup.
        ids=set()
        offset=0
        while True:
            result=call("GET","/admin/library?source_id="+str(sid)+"&limit=100&offset="+str(offset))
            for item in result["items"]:
                detail=call("GET","/admin/intelligence/"+str(item["id"]))
                ids.add(detail["external_id"])
            offset+=len(result["items"])
            if offset>=result["total"] or not result["items"]:
                break
        for ext,title,category,kind,summary,tags,tutorial in examples:
            if ext in ids:
                continue
            row=dict(source_id=sid,external_id=ext,title=title,summary=summary,category=category,kind=kind,
                     tags=tags,content=DEMO_READING if tutorial else "",
                     has_tutorial=tutorial,published_at=0,
                     presentation={"outline":["第一部分 · 格式化阅读","第二部分 · 内嵌图片","第三部分 · 代码块"]} if tutorial else None,
                     resources=[dict(name="demo-checklist.txt",file="demo-checklist.txt",deliverable=True),dict(name="demo-reader.png",file="demo-reader.png",deliverable=True)] if tutorial else [])
            result=call("PUT","/admin/intelligence",row)
            if ext!="draft-review":
                call("PUT","/admin/intelligence/"+str(result["id"])+"/status",{"status":"published"})
        tokenfile=folder/"demo-user-token.txt"
        if not tokenfile.exists():
            u=call("POST","/admin/users")
            call("PUT","/admin/users/"+str(u["id"])+"/membership",{"member_until":int(time.time())+86400})
            fd=os.open(tokenfile,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,"w",encoding="utf-8") as f:
                f.write(u["token"])
