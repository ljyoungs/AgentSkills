"""Bounded public-source scanning. Actual source metadata, never income estimates.

GitHub search and the official HN API use fixed hosts. No private crawling, no
automatic publication, no arbitrary external URL supplied to the server.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import os
import re
import time
from typing import Literal

import httpx
from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String, Text, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.app import Base, Item, ItemInput, Source

class RadarRule(Base):
    __tablename__ = "radar_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    name: Mapped[str] = mapped_column(String(160))
    provider: Mapped[str] = mapped_column(String(20))
    keywords: Mapped[list] = mapped_column(JSON)
    exclude: Mapped[list] = mapped_column(JSON)
    days: Mapped[int] = mapped_column(Integer)
    limit: Mapped[int] = mapped_column(Integer)
    interval_minutes: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean)
    next_run_at: Mapped[int] = mapped_column(Integer, default=0)
    lease_until: Mapped[int] = mapped_column(Integer, default=0)
    permission_note: Mapped[str] = mapped_column(Text)

class RadarRun(Base):
    __tablename__ = "radar_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("radar_rules.id"))
    started_at: Mapped[int] = mapped_column(Integer)
    finished_at: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="running")
    fetched: Mapped[int] = mapped_column(Integer, default=0)
    imported: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    results: Mapped[list] = mapped_column(JSON, default=list)

class RuleInput(BaseModel):
    source_id: int
    name: str = Field(min_length=1,max_length=160)
    provider: Literal["github","hackernews","hn_search","v2ex","reddit","x"]
    keywords: list[str] = Field(min_length=1,max_length=5)
    exclude: list[str] = Field(default_factory=list,max_length=20)
    days: int = Field(default=7,ge=1,le=365)
    limit: int = Field(default=20,ge=1,le=50)
    interval_minutes: int = Field(default=1440,ge=60,le=10080)
    enabled: bool = False
    permission_note: str = Field(min_length=1,max_length=2000)

    @model_validator(mode="after")
    def validate_terms(self):
        if not self.permission_note.strip() or not self.name.strip():
            raise ValueError("Record source permission and rule name")
        for term in self.keywords+self.exclude:
            if not term.strip() or len(term)>100 or any(ord(c)<32 for c in term):
                raise ValueError("Invalid keyword")
        if self.provider=="x" and self.days>7:
            raise ValueError("X recent search supports at most seven days")
        self.keywords = list(dict.fromkeys(t.strip() for t in self.keywords))
        self.exclude = list(dict.fromkeys(t.strip() for t in self.exclude))
        return self

def stamp(value):
    try:
        return int(datetime.fromisoformat(value.replace("Z","+00:00")).timestamp())
    except (TypeError,ValueError,AttributeError,OverflowError):
        return 0

def clean(value, maximum):
    # No execution or HTML rendering of external content.
    from html import unescape
    return " ".join(unescape(re.sub(r"<[^>]*>"," ",str(value or ""))).split())[:maximum]

def matches(text, rule, require_positive=True):
    low=text.casefold()
    return (not require_positive or any(t.casefold() in low for t in rule.keywords)) and not any(t.casefold() in low for t in rule.exclude)

def fetch_candidates(rule, client=None, now=None):
    if rule.provider not in {"github","hackernews"}:
        from backend.public_sources import fetch_extended
        return fetch_extended(rule,client,now)
    now=int(time.time()) if now is None else now
    cutoff=now-86400*rule.days
    owns=client is None
    c=client or httpx.Client(timeout=httpx.Timeout(8,connect=4),follow_redirects=False,trust_env=False,headers={"User-Agent":"SideHustleRadar/0.4"})
    rows={}
    fetched=0
    partial=0
    def get(url, **kw):
        response=c.get(url,**kw)
        response.raise_for_status()
        return response.json()
    try:
        if rule.provider=="github":
            headers={"Accept":"application/vnd.github+json"}
            if os.environ.get("RADAR_GITHUB_TOKEN"):
                headers["Authorization"]="Bearer "+os.environ["RADAR_GITHUB_TOKEN"]
            date=datetime.fromtimestamp(cutoff,timezone.utc).strftime("%Y-%m-%d")
            for term in rule.keywords:
                # Search literal phrases, not operator-provided URL or qualifiers.
                term=term.replace('"'," ").replace(":"," ")
                try:
                    data=get("https://api.github.com/search/repositories",headers=headers,
                             params={"q":'"'+term+'" in:name,description,readme fork:false is:public pushed:>='+date,
                                     "sort":"updated","order":"desc","per_page":min(rule.limit,30)})
                    if data.get("incomplete_results"):
                        partial+=1
                    items=data.get("items",[])
                    fetched+=len(items)
                    for x in items:
                        if x.get("private") is not False or not isinstance(x.get("id"),int) or not x.get("full_name") or not matches(str(x.get("full_name"))+" "+str(x.get("description") or ""),rule,False):
                            continue
                        # Only return a canonical public repository link.
                        fullname=x["full_name"]
                        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",fullname):
                            continue
                        if stamp(x.get("pushed_at"))<cutoff:
                            continue
                        from backend.quality import assess
                        quality=assess(fullname,x.get("description") or "","github",rule.keywords,rule.exclude)
                        if not quality["accepted"]:
                            continue
                        rows[str(x["id"])]=dict(external_id="github:"+str(x["id"]),title=clean(fullname,300),
                            summary="来源摘录（待审核）："+clean(x.get("description"),180),
                            source_url="https://github.com/"+fullname,category="软件开发",kind="signal",
                            tags=["GitHub","商业应用线索",*quality["reasons"]],published_at=max(0,stamp(x.get("created_at"))),
                            meta={"stars":x.get("stargazers_count"),"updated_at":x.get("pushed_at"),"license":(x.get("license") or {}).get("spdx_id"),"relevance":quality["relevance"],"evidence":quality["evidence"],"reasons":quality["reasons"],
                                  "review_priority":quality["review_priority"],"review_hint":quality["review_hint"]})
                except (httpx.HTTPError,ValueError,TypeError,KeyError):
                    partial+=1
        else:
            api="https://hacker-news.firebaseio.com/v0/"
            ids=[]
            for feed in ("showstories","askstories","newstories"):
                try:
                    ids.extend(i for i in get(api+feed+".json")[:20] if isinstance(i,int))
                except (httpx.HTTPError,ValueError,TypeError):
                    partial+=1
            ids=list(dict.fromkeys(ids))
            def read(i):
                try:
                    return get(api+"item/"+str(i)+".json")
                except (httpx.HTTPError,ValueError):
                    return None
            with ThreadPoolExecutor(max_workers=8) as pool:
                items=list(pool.map(read,ids))
            partial+=sum(x is None for x in items)
            fetched+=sum(x is not None for x in items)
            for x in items:
                if not isinstance(x,dict) or x.get("type")!="story" or x.get("dead") or x.get("deleted") or not isinstance(x.get("id"),int):
                    continue
                ts=x.get("time") or 0
                if ts<cutoff or not matches(str(x.get("title"))+" "+str(x.get("text") or ""),rule):
                    continue
                title=clean(x.get("title"),300)
                if not title:
                    continue
                from backend.quality import assess
                quality=assess(title,x.get("text") or "","hackernews",rule.keywords,rule.exclude)
                if not quality["accepted"]:
                    continue
                rows[str(x["id"])]=dict(external_id="hn:"+str(x["id"]),title=title,
                    summary=("来源摘录（待审核）："+clean(x.get("text"),180)) if x.get("text") else "仅有公开标题；请查阅来源并整理真实项目简介。",
                    source_url="https://news.ycombinator.com/item?id="+str(x["id"]),category=quality["category"],kind=quality["kind"],
                    tags=["Hacker News",*quality["reasons"],"未独立核实"],published_at=ts,
                    meta={"points":x.get("score"),"comments":x.get("descendants"),"relevance":quality["relevance"],"reasons":quality["reasons"],"evidence":quality["evidence"],
                          "review_priority":quality["review_priority"],"review_hint":quality["review_hint"]})
        return sorted(rows.values(),key=lambda row:(row["meta"]["review_priority"],row["meta"]["relevance"],row["published_at"]),reverse=True)[:rule.limit],fetched,partial
    finally:
        if owns:
            c.close()

def view(row):
    return {c.name:getattr(row,c.name) for c in row.__table__.columns}

def register_radar(app, db, admin, store_item):
    guard=[Depends(admin)]

    @app.get("/admin/radar/rules",dependencies=guard)
    def rules(s:Session=Depends(db)):
        return [view(r) for r in s.scalars(select(RadarRule).order_by(RadarRule.id))]

    def save(data,s,rule_id=None):
        source=s.get(Source,data.source_id)
        if not source or not source.rights_note.strip():
            raise HTTPException(409,"Record source usage rights first")
        r=s.get(RadarRule,rule_id) if rule_id is not None else RadarRule()
        if r is None:
            raise HTTPException(404,"Unknown rule")
        if r.lease_until and r.lease_until>time.time():
            raise HTTPException(409,"Rule currently running")
        for k,v in data.model_dump().items():
            setattr(r,k,v)
        r.next_run_at=0
        r.lease_until=0
        s.add(r);s.commit();s.refresh(r)
        return view(r)

    @app.post("/admin/radar/rules",dependencies=guard,status_code=201)
    def add_rule(data:RuleInput,s:Session=Depends(db)):
        return save(data,s)

    @app.put("/admin/radar/rules/{rule_id}",dependencies=guard)
    def change_rule(rule_id:int,data:RuleInput,s:Session=Depends(db)):
        return save(data,s,rule_id)

    @app.get("/admin/radar/due",dependencies=guard)
    def due(s:Session=Depends(db)):
        now=int(time.time())
        return list(s.scalars(select(RadarRule.id).where(RadarRule.enabled.is_(True),RadarRule.next_run_at<=now,RadarRule.lease_until<=now).limit(10)))

    @app.post("/admin/radar/rules/{rule_id}/run",dependencies=guard)
    def run(rule_id:int,s:Session=Depends(db)):
        if os.environ.get("RADAR_DISABLE_NETWORK")=="1":
            raise HTTPException(409,"External scanning is disabled in demo mode")
        rule=s.get(RadarRule,rule_id)
        if not rule:
            raise HTTPException(404,"Unknown rule")
        if not rule.enabled:
            raise HTTPException(409,"Enable the authorized rule before scanning")
        source=s.get(Source,rule.source_id)
        if not source or not source.rights_note.strip():
            raise HTTPException(409,"Source permission missing")
        now=int(time.time())
        locked=s.execute(update(RadarRule).where(RadarRule.id==rule_id,RadarRule.lease_until<=now)
                         .values(lease_until=now+600,next_run_at=now+60*rule.interval_minutes))
        if locked.rowcount!=1:
            s.rollback();raise HTTPException(409,"Scan already running")
        s.execute(update(RadarRun).where(RadarRun.rule_id==rule_id,RadarRun.status=="running")
                  .values(status="failed",finished_at=now,error="previous lease expired"))
        record=RadarRun(rule_id=rule_id,started_at=now)
        s.add(record);s.commit();s.refresh(record)
        run_id=record.id
        try:
            rows,fetched,partial=fetch_candidates(rule)
            inserted=skipped=0
            results=[]
            for row in rows:
                meta=row["meta"]
                data={k:v for k,v in row.items() if k!="meta"}
                # Preserve the source and its permissions. Cross-source matches
                # become duplicate candidates for review, never automatic merges.
                existing=s.scalar(select(Item.id).where(Item.source_id==rule.source_id,
                                  Item.external_id==data["external_id"]).limit(1))
                if existing is not None:
                    skipped+=1
                    result={"id":existing,"status":"existing"}
                else:
                    from backend.workflow import same_origin
                    duplicate=same_origin(s,data.get("source_url"),rule.source_id)
                    if duplicate is not None:
                        result={"id":duplicate,"status":"existing"};skipped+=1
                    else:
                        result=store_item(ItemInput(source_id=rule.source_id,**data),s,channel="discovery",raw=row)
                        inserted+=1
                results.append({"item_id":result["id"],"title":row["title"],"source_url":row["source_url"],"meta":meta,"status":result["status"]})
            record=s.get(RadarRun,run_id)
            record.status="failed" if partial and not fetched else "partial" if partial else "success"
            record.error="One or more upstream calls failed or returned incomplete results" if partial else ""
            record.fetched=fetched;record.imported=inserted;record.skipped=skipped;record.results=results
            record.finished_at=int(time.time())
            rule.lease_until=0
            s.commit()
        except Exception as exc:
            s.rollback()
            record=s.get(RadarRun,run_id);rule=s.get(RadarRule,rule_id)
            record.status="failed";record.error=type(exc).__name__;record.finished_at=int(time.time())
            rule.lease_until=0
            s.commit()
        return view(record)

    @app.get("/admin/radar/runs",dependencies=guard)
    def runs(s:Session=Depends(db),limit:int=Query(30,ge=1,le=100)):
        return [{**view(r),"selected":len(r.results),"not_selected_or_duplicate":max(0,r.fetched-len(r.results))} for r in s.scalars(select(RadarRun).order_by(RadarRun.id.desc()).limit(limit))]
