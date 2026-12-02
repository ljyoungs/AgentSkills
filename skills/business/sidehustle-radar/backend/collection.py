"""Durable RSS job configuration, lease, run history and raw-entry dedup.

Network fetching runs in a separate trusted operator process, never in API requests.
All ingested items remain drafts until reviewed.
"""
import hashlib
import os
import json
import secrets
import time
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, HttpUrl, model_validator
from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String, Text, UniqueConstraint, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.app import Base, Source, Item, ItemInput

LEASE_SECONDS = 3600

class FeedJob(Base):
    __tablename__ = "feed_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    url: Mapped[str] = mapped_column(Text)
    collection_note: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    interval_minutes: Mapped[int] = mapped_column(Integer)
    limit: Mapped[int] = mapped_column(Integer)
    next_run_at: Mapped[int] = mapped_column(Integer, default=0)
    lease_until: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint("source_id", "url"),)

class FeedRun(Base):
    __tablename__ = "feed_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("feed_jobs.id"))
    token: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[int] = mapped_column(Integer)
    finished_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="running")
    imported: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")

class FeedEntry(Base):
    __tablename__ = "feed_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("feed_jobs.id"))
    external_id: Mapped[str] = mapped_column(String(500))
    fingerprint: Mapped[str] = mapped_column(String(64))
    raw: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (UniqueConstraint("job_id", "external_id"),)

class FeedInput(BaseModel):
    source_id: int
    url: HttpUrl
    collection_note: str = Field(min_length=1, max_length=4000)
    enabled: bool = False
    allow_ai: bool = False
    interval_minutes: int = Field(default=60, ge=5, le=10080)
    limit: int = Field(default=20, ge=1, le=50)

    @model_validator(mode="after")
    def validate_feed(self):
        if self.url.scheme != "https" or self.url.username or self.url.password or self.url.fragment:
            raise ValueError("Use an authorized HTTPS RSS URL without credentials or fragments")
        if not self.collection_note.strip():
            raise ValueError("Record collection permission")
        return self

class EntryCheck(BaseModel):
    token: str
    raw: ItemInput

class EntryIngest(EntryCheck):
    processed: ItemInput

class FinishInput(BaseModel):
    token: str
    status: Literal["success", "partial", "failed"]
    failed: int = Field(default=0, ge=0, le=50)
    error: str = Field(default="", max_length=200)

def raw_fingerprint(item):
    return hashlib.sha256(json.dumps(item.model_dump(mode="json", exclude={"evidence"}), sort_keys=True,
                                     ensure_ascii=False).encode()).hexdigest()

def job_view(j):
    return {c.name: getattr(j, c.name) for c in FeedJob.__table__.columns}

def run_view(r):
    return {c.name: getattr(r, c.name) for c in FeedRun.__table__.columns if c.name != "token"}

def register_collection(app, db, admin, store_item):
    def active_run(s, run_id, token):
        run = s.get(FeedRun, run_id)
        if not run or run.status != "running" or not secrets.compare_digest(run.token.encode(), token.encode()):
            raise HTTPException(409, "Collection lease is not active")
        job = s.get(FeedJob, run.job_id)
        if not job or not job.enabled or job.lease_until <= time.time():
            raise HTTPException(409, "Collection lease expired or disabled")
        return run, job

    def check_raw(raw, job):
        if raw.source_id != job.source_id or raw.content or raw.resources or raw.has_tutorial or raw.evidence or raw.presentation:
            raise HTTPException(422, "RSS ingestion is restricted to source previews")

    def seen(s, job, raw):
        return s.scalar(select(FeedEntry).where(FeedEntry.job_id == job.id,
                                                 FeedEntry.external_id == raw.external_id))

    @app.get("/admin/collection/jobs", dependencies=[Depends(admin)])
    def jobs(s: Session = Depends(db)):
        return [job_view(j) for j in s.scalars(select(FeedJob).order_by(FeedJob.id))]

    @app.put("/admin/collection/jobs", dependencies=[Depends(admin)])
    def save_job(data: FeedInput, s: Session = Depends(db)):
        source = s.get(Source, data.source_id)
        if not source or not source.rights_note.strip():
            raise HTTPException(409, "Record source rights before configuring collection")
        values = data.model_dump(mode="json")
        job = s.scalar(select(FeedJob).where(FeedJob.source_id == data.source_id, FeedJob.url == values["url"]))
        if job and job.lease_until > time.time():
            raise HTTPException(409, "Wait for the running job to finish")
        if not job:
            job = FeedJob(**values)
        else:
            for key, value in values.items():
                setattr(job, key, value)
            job.next_run_at = 0
        s.add(job); s.commit(); s.refresh(job)
        return job_view(job)

    @app.post("/admin/collection/claim", dependencies=[Depends(admin)])
    def claim(s: Session = Depends(db)):
        if os.environ.get("RADAR_DISABLE_NETWORK")=="1":
            raise HTTPException(409,"演示模式禁用外部采集")
        now = int(time.time())
        candidates = list(s.scalars(select(FeedJob.id).where(FeedJob.enabled.is_(True),
                         FeedJob.next_run_at <= now, FeedJob.lease_until <= now).order_by(FeedJob.next_run_at).limit(20)))
        for job_id in candidates:
            job = s.get(FeedJob, job_id)
            result = s.execute(update(FeedJob).where(FeedJob.id == job_id, FeedJob.enabled.is_(True),
                      FeedJob.next_run_at <= now, FeedJob.lease_until <= now)
                      .values(lease_until=now+LEASE_SECONDS, next_run_at=now+60*job.interval_minutes))
            if result.rowcount != 1:
                s.rollback()
                continue
            s.execute(update(FeedRun).where(FeedRun.job_id == job_id, FeedRun.status == "running")
                      .values(status="failed", finished_at=now, error="previous lease expired"))
            run = FeedRun(job_id=job_id, token=secrets.token_urlsafe(32), started_at=now)
            s.add(run); s.commit(); s.refresh(run); s.refresh(job)
            return {"job": job_view(job), "run_id": run.id, "token": run.token}
        return {"job": None}

    @app.post("/admin/collection/runs/{run_id}/check", dependencies=[Depends(admin)])
    def check(run_id: int, data: EntryCheck, s: Session = Depends(db)):
        run, job = active_run(s, run_id, data.token)
        check_raw(data.raw, job)
        entry = seen(s, job, data.raw)
        unchanged = bool(entry and entry.fingerprint == raw_fingerprint(data.raw))
        if unchanged:
            s.execute(update(FeedRun).where(FeedRun.id == run.id).values(unchanged=FeedRun.unchanged+1))
            s.commit()
        return {"unchanged": unchanged}

    @app.post("/admin/collection/runs/{run_id}/ingest", dependencies=[Depends(admin)])
    def ingest(run_id: int, data: EntryIngest, s: Session = Depends(db)):
        run, job = active_run(s, run_id, data.token)
        check_raw(data.raw, job)
        check_raw(data.processed, job)
        raw = data.raw.model_dump(mode="json", exclude={"evidence"})
        processed = data.processed.model_dump(mode="json", exclude={"evidence"})
        changed = {key for key in raw if raw[key] != processed[key]}
        if changed - {"summary", "category", "tags"} or (changed and not job.allow_ai):
            raise HTTPException(422, "Only approved summary, category and tags may be enriched")
        fp = raw_fingerprint(data.raw)
        entry = seen(s, job, data.raw)
        if entry and entry.fingerprint == fp:
            s.execute(update(FeedRun).where(FeedRun.id == run.id).values(unchanged=FeedRun.unchanged+1))
            s.commit()
            return {"unchanged": True}
        # Preserve the last observed raw input. A successful re-fetch of identical
        # input never overwrites manually edited or published intelligence.
        existing = s.scalar(select(Item).where(Item.source_id == data.raw.source_id, Item.external_id == data.raw.external_id))
        candidate = ItemInput.model_validate(processed)
        if existing:
            # RSS contains previews, not full tutorials. A changed feed must not erase
            # an operator\'s existing full content or attached resources.
            candidate = ItemInput.model_validate({**processed,
                                                 "content": existing.content, "resources": existing.resources,
                                                 "has_tutorial": existing.has_tutorial, "kind": existing.kind})
        from backend.quality import assess
        from backend.workflow import same_origin
        q=assess(data.raw.title,data.raw.summary)
        if not job.allow_ai or data.processed.summary==data.raw.summary:
            candidate=candidate.model_copy(update={"summary":"来源摘录（待审核）："+data.raw.summary[:1900],
                "category":candidate.category if candidate.category!="未分类" else q["category"],
                "tags":list(dict.fromkeys(candidate.tags+q["reasons"]))[:30]})
        duplicate=same_origin(s,data.raw.source_url,job.source_id) if existing is None else None
        result={"id":duplicate,"status":"existing","unchanged":True} if duplicate else store_item(candidate,s,channel="subscription",raw=raw)
        if not entry:
            entry = FeedEntry(job_id=job.id, external_id=data.raw.external_id, fingerprint=fp, raw=raw)
        else:
            entry.fingerprint, entry.raw = fp, raw
        s.add(entry)
        if duplicate:
            s.execute(update(FeedRun).where(FeedRun.id == run.id).values(unchanged=FeedRun.unchanged+1))
        else:
            s.execute(update(FeedRun).where(FeedRun.id == run.id).values(imported=FeedRun.imported+1))
        s.commit()
        return result

    @app.post("/admin/collection/runs/{run_id}/finish", dependencies=[Depends(admin)])
    def finish(run_id: int, data: FinishInput, s: Session = Depends(db)):
        run, job = active_run(s, run_id, data.token)
        run.status, run.failed, run.error = data.status, data.failed, data.error
        run.finished_at = int(time.time())
        job.lease_until = 0
        s.commit()
        return run_view(run)

    @app.get("/admin/collection/runs", dependencies=[Depends(admin)])
    def runs(s: Session = Depends(db), limit: int = Query(50, ge=1, le=100)):
        return [run_view(r) for r in s.scalars(select(FeedRun).order_by(FeedRun.id.desc()).limit(limit))]

    @app.get("/ops", include_in_schema=False)
    def console():
        return FileResponse(Path(__file__).with_name("admin.html"), media_type="text/html",
                            headers={"Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
                                     "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})
