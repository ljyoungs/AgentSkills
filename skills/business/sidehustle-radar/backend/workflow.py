"""Unified operator workflow; additive tables, no automatic deletion or publication."""
import hashlib
import json
import os
import time
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import ForeignKey, Integer, JSON, String, Text, and_, cast, func, or_, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.app import Base, Item, ItemEvidence, ItemInput, ItemOrigin, ItemPresentation, Source, Feedback
from backend.collection import FeedJob, FeedRun, FeedInput, FeedEntry
from backend.public_radar import RadarRule, RadarRun, fetch_candidates
from backend.quality import assess
from backend.workflow_rules import canonical_identity, needs_edit, publication_issues, stage, PENDING_PREFIXES, SUMMARY_WHITESPACE

class IntakeRecord(Base):
    __tablename__ = "intake_records"
    item_id: Mapped[int] = mapped_column(ForeignKey("intelligence.id"),primary_key=True)
    channel: Mapped[str] = mapped_column(String(30))
    canonical_hash: Mapped[str] = mapped_column(String(64),default="",index=True)
    original: Mapped[dict | None] = mapped_column(JSON,nullable=True)
    first_seen_at: Mapped[int | None] = mapped_column(Integer,nullable=True)
    changed_at: Mapped[int | None] = mapped_column(Integer,nullable=True)

class WorkerPulse(Base):
    __tablename__ = "worker_pulses"
    name: Mapped[str] = mapped_column(String(20),primary_key=True)
    last_seen: Mapped[int] = mapped_column(Integer)
    phase: Mapped[str] = mapped_column(String(20))

def identity_hash(url):
    identity=canonical_identity(url)
    return hashlib.sha256(identity.encode()).hexdigest() if identity else ""

def ensure_index(engine):
    # Backfill URL identities only. Never fabricate original material or acquisition dates.
    with Session(engine) as s:
        stmt=select(Item.id,ItemOrigin.source_url,IntakeRecord).outerjoin(ItemOrigin,ItemOrigin.item_id==Item.id).outerjoin(IntakeRecord,IntakeRecord.item_id==Item.id)
        for item_id,url,record in s.execute(stmt).all():
            key=identity_hash(url)
            if record is None:
                s.add(IntakeRecord(item_id=item_id,channel="legacy",canonical_hash=key,original=None,first_seen_at=None,changed_at=None))
            elif record.canonical_hash!=key:
                # Identity rules may be corrected between versions. Only repair
                # this derived index; preserve snapshots, timestamps and status.
                record.canonical_hash=key
        s.commit()

def snapshot(s,item,data,channel=None,raw=None):
    now=int(time.time())
    record=s.get(IntakeRecord,item.id)
    if record is None:
        inferred="folder" if item.external_id.startswith("folder:") else "manual"
        original=raw if raw is not None else {"title":data.title,"summary":data.summary,"source_url":str(data.source_url) if data.source_url else None,"note":"首次导入的标题与简介，不是完整原文"}
        record=IntakeRecord(item_id=item.id,channel=channel or inferred,original=original,first_seen_at=now,changed_at=now,canonical_hash=identity_hash(data.source_url))
    else:
        record.canonical_hash=identity_hash(data.source_url)
        record.changed_at=now
        if raw is not None:
            record.original=raw
            if channel:
                record.channel=channel
    s.add(record)
    s.flush()

def duplicates(s,item):
    rec=s.get(IntakeRecord,item.id)
    terms=[Item.fingerprint==item.fingerprint]
    if rec and rec.canonical_hash:
        terms.append(IntakeRecord.canonical_hash==rec.canonical_hash)
    return list(s.scalars(select(Item.id).outerjoin(IntakeRecord,IntakeRecord.item_id==Item.id).where(Item.id!=item.id,or_(*terms)).limit(20)))

def same_origin(s,url,source_id):
    key=identity_hash(url)
    if not key:
        return None
    return s.scalar(select(Item.id).join(IntakeRecord,IntakeRecord.item_id==Item.id).where(IntakeRecord.canonical_hash==key,Item.source_id==source_id).order_by(Item.id).limit(1))

def version(s,item,source):
    payload={c.name:getattr(item,c.name) for c in Item.__table__.columns}
    origin=s.get(ItemOrigin,item.id)
    payload["source_url"]=origin.source_url if origin else None
    evidence = s.get(ItemEvidence, item.id)
    if evidence and evidence.note:
        payload["evidence"] = evidence.note
    presentation = s.get(ItemPresentation, item.id)
    if presentation and presentation.note:
        payload["presentation"] = presentation.note
    payload["source_rights"]=[source.allow_preview,source.allow_member,source.rights_note] if source else None
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def review_condition(s,item,source):
    """Capture the reviewed state for a conditional write, including rights/origin.

    Comparing a digest before an ORM write alone leaves a read/write race. Keep
    the condition in the UPDATE itself so a concurrent editor cannot be lost.
    No revision column or historical-data migration is required.
    """
    conditions=[getattr(Item,c.name)==getattr(item,c.name) for c in Item.__table__.columns
                if not isinstance(c.type,JSON)]
    # PostgreSQL's JSON type has no equality operator. Compare its stored text,
    # preserving legacy whitespace/key order rather than reserializing the JSON.
    stored=s.execute(select(cast(Item.tags,Text),cast(Item.resources,Text)).where(Item.id==item.id)).first()
    if stored is None or json.loads(stored[0])!=item.tags or json.loads(stored[1])!=item.resources:
        return and_(*conditions,False)
    conditions.extend((cast(Item.tags,Text)==stored[0],cast(Item.resources,Text)==stored[1]))
    if source is None:
        return and_(*conditions,False)
    conditions.append(select(Source.id).where(Source.id==item.source_id,
        Source.allow_preview==source.allow_preview,Source.allow_member==source.allow_member,
        Source.rights_note==source.rights_note).exists())
    origin=s.get(ItemOrigin,item.id)
    origin_query=select(ItemOrigin.item_id).where(ItemOrigin.item_id==item.id)
    conditions.append(origin_query.where(ItemOrigin.source_url==origin.source_url).exists()
                      if origin else ~origin_query.exists())
    evidence = s.get(ItemEvidence, item.id)
    note_query = select(ItemEvidence.item_id).where(ItemEvidence.item_id == item.id)
    conditions.append(note_query.where(ItemEvidence.note == evidence.note).exists()
                      if evidence else ~note_query.exists())
    presentation = s.get(ItemPresentation, item.id)
    presentation_query = select(ItemPresentation.item_id).where(ItemPresentation.item_id == item.id)
    conditions.append(presentation_query.where(ItemPresentation.note == presentation.note).exists()
                      if presentation else ~presentation_query.exists())
    return and_(*conditions)

def reviewed_write(s,item,condition,values):
    with s.no_autoflush:
        result=s.execute(update(Item).where(condition).values(**values)
                         .execution_options(synchronize_session=False))
    if result.rowcount!=1:
        return False
    s.refresh(item)
    return True

def pending_summary():
    cleaned=func.ltrim(Item.summary,SUMMARY_WHITESPACE)
    return or_(func.trim(Item.summary,SUMMARY_WHITESPACE)=="",
               *[cleaned.startswith(x,autoescape=True) for x in PENDING_PREFIXES])

def row_view(s,item,source,record):
    original=record.original if record else None
    raw=original or {}
    q=assess(raw.get("title",item.title),raw.get("summary",item.summary),
             "github" if item.external_id.startswith("github:") else "")
    # A discovery excerpt may end before the operating detail used to select it.
    captured = raw.get("meta") if record and record.channel == "discovery" else None
    if isinstance(captured, dict) and captured.get("review_hint"):
        q.update({k:captured[k] for k in ("relevance","reasons","review_hint","review_priority") if k in captured})
        q.update(accepted=True,rejected_reason="")
    public_channel=bool(record and record.channel in {"subscription","discovery"})
    return {"id":item.id,"title":item.title,"summary":item.summary,"category":item.category,"kind":item.kind,
            "status":item.status,"stage":stage(item.status,item.summary),"source_id":item.source_id,"source":source.name,
            "channel":record.channel if record else "legacy","first_seen_at":record.first_seen_at if record else None,
            "has_content":bool(item.content),"resource_count":len(item.resources),"quality":q if public_channel else None,
            "duplicate_ids":duplicates(s,item),"issues":publication_issues(item,source),"version":version(s,item,source)}

class PulseInput(BaseModel):
    phase:Literal["idle","busy","stopped"]

class TestInput(BaseModel):
    confirmed:bool=False

class SubscriptionInput(BaseModel):
    source_name:str=Field(min_length=1,max_length=160)
    url:str=Field(min_length=1,max_length=2000)
    permission_note:str=Field(min_length=5,max_length=4000)
    interval_minutes:int=Field(default=60,ge=5,le=10080)
    limit:int=Field(default=30,ge=1,le=50)
    enabled:bool=False

class ReviewRef(BaseModel):
    id:int
    version:str

class BatchReview(BaseModel):
    items:list[ReviewRef]=Field(min_length=1,max_length=50)
    confirmed:bool=False

class ApplyEdit(BaseModel):
    version:str
    summary:str=Field(min_length=1,max_length=2000)
    category:str=Field(min_length=1,max_length=100)
    tags:list[str]=Field(max_length=30)
    confirmed:bool=False

def register_workflow(app,db,admin,store_item):
    guard=[Depends(admin)]

    @app.post("/admin/workflow/pulse/{name}",dependencies=guard)
    def pulse(name:Literal["rss","radar"],data:PulseInput,s:Session=Depends(db)):
        p=s.get(WorkerPulse,name) or WorkerPulse(name=name)
        p.last_seen=int(time.time());p.phase=data.phase
        s.add(p);s.commit()
        return {"recorded":True}

    @app.get("/admin/workflow/overview",dependencies=guard)
    def overview(s:Session=Depends(db)):
        now=int(time.time())
        pending=pending_summary()
        def count(model,*conds):
            return s.scalar(select(func.count()).select_from(model).where(*conds)) or 0
        organized=count(Item,Item.status=="draft",pending)
        draft=count(Item,Item.status=="draft")
        visible=s.scalar(select(func.count()).select_from(Item).join(Source,Item.source_id==Source.id).where(Item.status=="published",Source.allow_preview.is_(True))) or 0
        published=count(Item,Item.status=="published")
        services=[]
        for name in ("rss","radar"):
            p=s.get(WorkerPulse,name)
            model=FeedJob if name=="rss" else RadarRule
            enabled=count(model,model.enabled.is_(True))
            active=count(model,model.lease_until>now)
            recent=bool(p and p.phase!="stopped" and now-p.last_seen<=150)
            services.append({"name":name,"status":"disabled" if os.environ.get("RADAR_DISABLE_NETWORK")=="1" else "recent" if recent else "not_confirmed",
                             "last_seen":p.last_seen if p else None,"phase":p.phase if p else None,"enabled":enabled,"active_leases":active})
        runs=[]
        for model,channel in ((FeedRun,"subscription"),(RadarRun,"discovery")):
            for r in s.scalars(select(model).order_by(model.id.desc()).limit(8)):
                runs.append({"id":r.id,"channel":channel,"started_at":r.started_at,"status":r.status,"imported":r.imported,
                             "skipped":r.unchanged if channel=="subscription" else r.skipped,"failed":r.failed if channel=="subscription" else None,"error":r.error})
        return {"counts":{"total":count(Item),"organize":organized,"review":draft-organized,"published":published,"visible":visible,
                          "withdrawn":count(Item,Item.status=="withdrawn"),"sources":count(Source),
                          "pending_feedback":count(Feedback,Feedback.approved.is_(False)),
                          "observed_last_24h":count(IntakeRecord,IntakeRecord.first_seen_at>=now-86400)},
                "services":services,"runs":sorted(runs,key=lambda r:r["started_at"],reverse=True)[:12],
                "feed_hosts":[x.strip() for x in os.environ.get("RADAR_FEED_HOSTS","").split(",") if x.strip()],
                "model_configured":all(bool(os.environ.get(k)) for k in ("RADAR_LLM_BASE_URL","RADAR_LLM_API_KEY","RADAR_LLM_MODEL")),
                "network_disabled":os.environ.get("RADAR_DISABLE_NETWORK")=="1"}

    @app.get("/admin/workflow/queue",dependencies=guard)
    def queue(phase:Literal["all","organize","review","published","withdrawn"]="all",limit:int=Query(20,ge=1,le=50),
              offset:int=Query(0,ge=0),q:str=Query("",max_length=200),s:Session=Depends(db)):
        pending=pending_summary()
        stmt=select(Item,Source,IntakeRecord).join(Source,Item.source_id==Source.id).outerjoin(IntakeRecord,IntakeRecord.item_id==Item.id)
        if phase in {"organize","review"}:
            stmt=stmt.where(Item.status=="draft",pending if phase=="organize" else ~pending)
        elif phase!="all":
            stmt=stmt.where(Item.status==phase)
        else:
            stmt=stmt.where(Item.status=="draft")
        if q:
            stmt=stmt.where(or_(Item.title.contains(q,autoescape=True),Item.summary.contains(q,autoescape=True),Source.name.contains(q,autoescape=True)))
        total=s.scalar(select(func.count()).select_from(stmt.subquery()))
        return {"total":total,"items":[row_view(s,i,src,rec) for i,src,rec in s.execute(stmt.order_by(Item.id.desc()).offset(offset).limit(limit))]}

    @app.get("/admin/workflow/items/{item_id}/context",dependencies=guard)
    def context(item_id:int,s:Session=Depends(db)):
        i=s.get(Item,item_id)
        if not i:
            raise HTTPException(404,"Unknown item")
        src=s.get(Source,i.source_id);rec=s.get(IntakeRecord,item_id)
        out=row_view(s,i,src,rec)
        out["original"]=rec.original if rec else None
        out["rights"]={"allow_preview":src.allow_preview,"allow_member":src.allow_member,"note":src.rights_note}
        out["source_url"]=(o.source_url if (o:=s.get(ItemOrigin,i.id)) else None)
        evidence = s.get(ItemEvidence, i.id)
        out["evidence"] = evidence.public_note() if evidence else None
        out["duplicates"]=[{"id":x.id,"title":x.title,"status":x.status} for x in s.scalars(select(Item).where(Item.id.in_(out["duplicate_ids"])))]
        return out

    @app.post("/admin/workflow/items/{item_id}/apply",dependencies=guard)
    def apply(item_id:int,data:ApplyEdit,s:Session=Depends(db)):
        if not data.confirmed:
            raise HTTPException(403,"Explicit review required")
        i=s.get(Item,item_id)
        if not i or i.status!="draft":
            raise HTTPException(409,"Only existing drafts may be edited in the queue")
        if needs_edit(data.summary):
            raise HTTPException(422,"Edited preview is still an unreviewed placeholder")
        raw={c.name:getattr(i,c.name) for c in Item.__table__.columns if c.name not in {"id","status","fingerprint"}}
        origin=s.get(ItemOrigin,i.id)
        raw.update(source_url=origin.source_url if origin else None,summary=data.summary,category=data.category,tags=data.tags,
                   expected_version=data.version)
        result=store_item(ItemInput.model_validate(raw),s)
        s.commit()
        return result

    @app.post("/admin/workflow/publish",dependencies=guard)
    def publish(data:BatchReview,s:Session=Depends(db)):
        if not data.confirmed:
            raise HTTPException(403,"Explicit review required")
        results=[]
        for ref in data.items:
            i=s.get(Item,ref.id)
            if not i or i.status!="draft":
                results.append({"id":ref.id,"status":"blocked","issues":["仅允许发布现有草稿"]});continue
            src=s.get(Source,i.source_id)
            condition=review_condition(s,i,src)
            issues=publication_issues(i,src)
            if version(s,i,src)!=ref.version:
                issues.append("内容或来源权限已变化，请重新审核")
            duplicate_ids=duplicates(s,i)
            if duplicate_ids and s.scalar(select(Item.id).where(Item.id.in_(duplicate_ids),Item.status!="withdrawn").limit(1)) is not None:
                issues.append("存在尚未下架的重复候选，请先逐条处理（单条审核可明确确认）")
            if issues:
                results.append({"id":ref.id,"status":"blocked","issues":issues})
            else:
                if reviewed_write(s,i,condition,{"status":"published"}):
                    results.append({"id":ref.id,"status":"published","issues":[]})
                else:
                    results.append({"id":ref.id,"status":"blocked","issues":["审核期间内容或来源权限已变化，请刷新后重试"]})
        s.commit()
        return {"published":sum(r["status"]=="published" for r in results),"items":results}

    @app.post("/admin/workflow/subscription",dependencies=guard)
    def subscription(data:SubscriptionInput,s:Session=Depends(db)):
        name=data.source_name.strip()
        note=data.permission_note.strip()
        if not name or len(note)<5:
            raise HTTPException(422,"请填写真实来源及许可说明")
        src=s.scalar(select(Source).where(Source.name==name))
        if src is None:
            src=Source(name=name,allow_preview=False,allow_member=False,rights_note=note)
            s.add(src);s.flush()
        elif not src.rights_note.strip():
            raise HTTPException(409,"已有来源缺少权限说明，请先更新来源")
        try:
            values=FeedInput(source_id=src.id,url=data.url,collection_note=note,interval_minutes=data.interval_minutes,limit=data.limit,enabled=data.enabled).model_dump(mode="json")
        except ValueError:
            raise HTTPException(422,"请输入无账号密码的 HTTPS Feed 地址")
        existing=s.scalar(select(FeedJob).where(FeedJob.source_id==src.id,FeedJob.url==values["url"]))
        if existing:
            return {"id":existing.id,"source_id":src.id,"existing":True,"enabled":existing.enabled}
        job=FeedJob(**values);s.add(job);s.commit();s.refresh(job)
        return {"id":job.id,"source_id":src.id,"existing":False,"enabled":job.enabled}

    @app.post("/admin/workflow/preview/{channel}/{job_id}",dependencies=guard)
    def preview(channel:Literal["rss","radar"],job_id:int,data:TestInput,s:Session=Depends(db)):
        if not data.confirmed:
            raise HTTPException(403,"Confirm the external request and its permitted use")
        if os.environ.get("RADAR_DISABLE_NETWORK")=="1":
            raise HTTPException(409,"演示模式禁用外部请求")
        model=FeedJob if channel=="rss" else RadarRule
        job=s.get(model,job_id)
        if not job:
            raise HTTPException(404,"Unknown collection configuration")
        src=s.get(Source,job.source_id)
        if not src or not src.rights_note.strip():
            raise HTTPException(409,"Record source usage rights first")
        try:
            if channel=="rss":
                from backend.feed_support import fetch_feed,parse_feed
                rows=parse_feed(fetch_feed(job.url),job.source_id,min(job.limit,20))
                fetched=len(rows);partial=0
                result=[{"title":r["title"],"summary":r["summary"][:500],"source_url":r["source_url"],
                         "quality":assess(r["title"],r["summary"])} for r in rows]
            else:
                rows,fetched,partial=fetch_candidates(job)
                result=[{"title":r["title"],"summary":r["summary"],"source_url":r["source_url"],"quality":r.get("meta",{})} for r in rows[:20]]
        except Exception as exc:
            raise HTTPException(502,"测试获取失败："+type(exc).__name__)
        return {"status":"failed" if partial and not fetched else "partial" if partial else "success",
                "fetched":fetched,"items":result,"persisted":False,"note":"仅测试结果，没有入库或发布；可能消耗外部接口额度。没有候选时请检查关键词、时间范围和来源更新情况。"}
