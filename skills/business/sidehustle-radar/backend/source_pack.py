"""Real public-link research index plus opt-in scanner presets.
Original short editorial descriptions only; no third-party tutorial redistribution.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app import Item, ItemEvidence, ItemInput, ItemOrigin, Source
from backend.public_radar import RadarRule, RuleInput

PRESETS = {
    "v2ex_operations": {"name":"V2EX 接单、摆摊与经营流水","source":"V2EX","provider":"v2ex","url":"https://www.v2ex.com/go/sidehustle","keywords":["营业额","接单","结算","拉新","摆摊"],"days":90,"limit":50,"requires":"公开 JSON Feed；按经营用语发现具体记录，默认停用"},
    "v2ex": {"name":"V2EX 副业与经营复盘","source":"V2EX","provider":"v2ex","url":"https://www.v2ex.com/go/sidehustle","keywords":["副业","收入","成本","复盘","变现"],"days":90,"limit":50,"requires":"公开 JSON Feed；可选 RADAR_V2EX_TOKEN 扩展节点"},
    "hn": {"name":"HN 副业收入及失败案例","source":"Hacker News","provider":"hn_search","url":"https://hn.algolia.com/api","keywords":["side project revenue","paying customers","side hustle","bootstrapped","failed startup"],"days":90,"limit":50,"requires":"公开搜索 API，按实际用途核实许可"},
    "github": {"name":"GitHub 商业应用线索","source":"GitHub","provider":"github","url":"https://github.com","keywords":["micro saas","indie hacker","monetization"],"days":90,"limit":20,"requires":"可选 RADAR_GITHUB_TOKEN；普通开源项目不纳入"},
    "reddit": {"name":"Reddit 副业经验与需求","source":"Reddit","provider":"reddit","url":"https://www.reddit.com/r/SideHustle/","keywords":["side hustle","revenue","first customer","small business"],"days":30,"limit":40,"requires":"商业用途许可、RADAR_REDDIT_APPROVED=1、RADAR_REDDIT_ACCESS_TOKEN"},
    "x": {"name":"X 独立创业与商业信号","source":"X","provider":"x","url":"https://x.com","keywords":["side hustle","first customer","micro saas","revenue"],"days":7,"limit":30,"requires":"已批准 API 项目、额度及用途许可；RADAR_X_APPROVED=1、RADAR_X_BEARER_TOKEN"},
}
EXCLUDE=["招聘","job opening","加群领资料","guaranteed income","giveaway","airdrop"]
class InstallInput(BaseModel):
    permission_note:str=Field(min_length=5,max_length=2000)
    enabled:bool=False

class StarterInput(BaseModel):
    local_publish:bool=False

class WithdrawInput(BaseModel):
    ids:list[int]=Field(min_length=1,max_length=100)

def catalog():
    path=Path(__file__).with_name("starter_catalog.json")
    return json.loads(path.read_text(encoding="utf-8"))

def import_catalog(s,store_item,publish=False):
    from backend.workflow import version
    counts={"new":0,"existing":0,"published":0}
    for x in catalog():
        name="精选 · "+x["source"]
        source=s.scalar(select(Source).where(Source.name==name))
        if source is None:
            source=Source(name=name,allow_preview=publish,allow_member=False,
                          rights_note="本地研究用公开链接及独立撰写的简短介绍；未复制原文或附件。正式商业使用仍需核查适用条款。")
            s.add(source);s.flush()
        published_at=int(datetime.fromisoformat(x["date"]).replace(tzinfo=timezone.utc).timestamp()) if x["date"] else 0
        item=ItemInput(source_id=source.id,external_id=x["external_id"],source_url=x["url"],
                       title=x["title"],summary=x["summary"],category=x["category"],
                       kind="signal" if x["tag"] in {"平台政策","风险讨论","MVP验证"} else "case",
                       tags=["真实公开来源索引",x["tag"],"收益未独立核实"],published_at=published_at,
                       content="",resources=[],has_tutorial=False,evidence=x.get("evidence"))
        old=s.scalar(select(Item).where(Item.source_id==source.id,Item.external_id==x["external_id"]))
        if old is not None:
            counts["existing"]+=1
            # Upgrade an untouched V0.6.1 index in its existing lifecycle.
            # Preserve edited records, withdrawn rows, explicitly cleared notes and source rights.
            if not item.evidence or old.status=="withdrawn" or s.get(ItemEvidence,old.id) is not None:
                continue
            if old.status=="published" and not (publish and source.allow_preview):
                continue
            fields=item.model_dump(mode="json",exclude={"source_url","evidence"})
            origin=s.get(ItemOrigin,old.id)
            if not origin or origin.source_url!=str(item.source_url) or any(getattr(old,k)!=v for k,v in fields.items()):
                continue
            status=old.status
            item.expected_version=version(s,old,source)
            store_item(item,s)
            old.status=status
            continue
        result=store_item(item,s)
        if publish and source.allow_preview:
            s.get(Item,result["id"]).status="published"
            counts["published"]+=1
        counts["new"]+=1
    s.commit()
    return counts

def register_source_pack(app,db,admin,store_item):
    guard=[Depends(admin)]
    @app.get("/admin/radar/presets",dependencies=guard)
    def presets():
        out=[]
        for key,value in PRESETS.items():
            configured=True
            if key=="reddit":
                configured=bool(os.environ.get("RADAR_REDDIT_ACCESS_TOKEN")) and os.environ.get("RADAR_REDDIT_APPROVED")=="1"
            elif key=="x":
                configured=bool(os.environ.get("RADAR_X_BEARER_TOKEN")) and os.environ.get("RADAR_X_APPROVED")=="1"
            out.append({"key":key,**value,"readiness":"配置未满足" if not configured else "可配置，待实际联调"})
        return out

    @app.post("/admin/radar/presets/{key}/install",dependencies=guard)
    def install(key:str,data:InstallInput,s:Session=Depends(db)):
        p=PRESETS.get(key)
        if not p:
            raise HTTPException(404,"Unknown preset")
        if not data.permission_note.strip():
            raise HTTPException(422,"Record actual permitted use")
        source=s.scalar(select(Source).where(Source.name==p["source"]))
        if source is None:
            source=Source(name=p["source"],public_url=p["url"],allow_preview=False,allow_member=False,rights_note=data.permission_note)
            s.add(source);s.flush()
        elif not source.rights_note.strip():
            source.rights_note=data.permission_note
        exists=s.scalar(select(RadarRule).where(RadarRule.provider==p["provider"],RadarRule.source_id==source.id,
                                              RadarRule.name==p["name"]).limit(1))
        if exists:
            s.commit()
            return {"id":exists.id,"source_id":source.id,"existing":True,"enabled":exists.enabled}
        rule=RadarRule(**RuleInput(source_id=source.id,name=p["name"],provider=p["provider"],keywords=p["keywords"],
                                  exclude=EXCLUDE,days=p["days"],limit=p["limit"],enabled=data.enabled,
                                  permission_note=data.permission_note,interval_minutes=1440).model_dump(),
                       next_run_at=0,lease_until=0)
        s.add(rule);s.commit();s.refresh(rule)
        return {"id":rule.id,"source_id":source.id,"existing":False,"enabled":rule.enabled}

    @app.get("/admin/starter/catalog",dependencies=guard)
    def starter_catalog():
        items=catalog()
        return {"count":len(items),"reviewed":sum(bool(x.get("evidence")) for x in items),"items":items,
                "notice":"公开链接与原创介绍。已核读条目附原文依据、核读日期及局限。"}

    @app.post("/admin/starter/import",dependencies=guard)
    def starter_import(data:StarterInput,s:Session=Depends(db)):
        if data.local_publish and os.environ.get("RADAR_LOCAL_RESEARCH")!="1":
            raise HTTPException(403,"Local research launcher required to publish starter index")
        return import_catalog(s,store_item,data.local_publish)

    @app.get("/admin/quality/review",dependencies=guard)
    def quality_review(limit:int=Query(30,ge=1,le=100),offset:int=Query(0,ge=0),s:Session=Depends(db)):
        from backend.quality import assess
        # Curated references are editorial summaries; this audit targets automatic-source records.
        stmt=select(Item).join(Source,Item.source_id==Source.id).where(~Source.name.startswith("精选 · "),or_(*[Item.external_id.startswith(prefix) for prefix in ("github:","hn:","v2ex:","reddit:","x:")]))
        total=s.scalar(select(func.count()).select_from(stmt.subquery()))
        rows=[]
        for item in s.scalars(stmt.order_by(Item.id.desc()).offset(offset).limit(limit)):
            provider=item.external_id.split(":",1)[0]
            q=assess(item.title,item.summary,provider)
            rows.append({"id":item.id,"title":item.title,"status":item.status,**q})
        return {"total":total,"items":rows}

    @app.post("/admin/quality/withdraw",dependencies=guard)
    def withdraw_selected(data:WithdrawInput,s:Session=Depends(db)):
        items=list(s.scalars(select(Item).where(Item.id.in_(set(data.ids)))))
        for item in items:
            item.status="withdrawn"
        s.commit()
        return {"updated":len(items)}
