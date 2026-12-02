"""Operator-only APIs. No public user website, payment simulation or automatic publication."""
import secrets
import time
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from backend.app import Feedback, Item, ItemInput, Source, User, digest, Library, library_filter
from backend.collection import FeedEntry, FeedJob, FeedRun

MAX_UPLOAD = 50 * 1024 * 1024
ALLOWED_SUFFIXES = {".txt", ".md", ".html", ".pdf", ".zip", ".json", ".csv", ".xlsx", ".docx",
                    ".png", ".jpg", ".jpeg", ".webp", ".mp4", ".py", ".js", ".yaml", ".yml"}

class BatchInput(BaseModel):
    items: list[ItemInput] = Field(min_length=1, max_length=100)

def count(s, model, *where):
    return s.scalar(select(func.count()).select_from(model).where(*where)) or 0

def register_operations(app, db, admin, store_item, root):
    guard = [Depends(admin)]

    @app.get("/admin/overview", dependencies=guard)
    def overview(s: Session = Depends(db)):
        now = int(time.time())
        return {
            "items": count(s, Item),
            "resource_projects": count(s, Item, library_filter("resources")),
            "public_news": count(s, Item, library_filter("news")),
            "published": count(s, Item, Item.status == "published"),
            "draft": count(s, Item, Item.status == "draft"),
            "withdrawn": count(s, Item, Item.status == "withdrawn"),
            "sources": count(s, Source),
            "enabled_jobs": count(s, FeedJob, FeedJob.enabled.is_(True)),
            "failed_runs": count(s, FeedRun, FeedRun.status.in_(["partial", "failed"])),
            "pending_feedback": count(s, Feedback, Feedback.approved.is_(False)),
            "users": count(s, User),
            "active_members": count(s, User, User.member_until > now),
            "categories": [{"name": k, "count": n} for k, n in s.execute(
                select(Item.category, func.count(Item.id)).group_by(Item.category).order_by(func.count(Item.id).desc()).limit(12))],
            "recent_runs": [{"id": r.id, "job_id": r.job_id, "status": r.status, "imported": r.imported,
                             "failed": r.failed, "started_at": r.started_at} for r in s.scalars(
                                 select(FeedRun).order_by(FeedRun.id.desc()).limit(8))],
        }

    @app.get("/admin/library", dependencies=guard)
    def library(q: str = Query("", max_length=200), status: Literal["draft", "published", "withdrawn"] | None = None,
                source_id: int | None = None, kind: Literal["project", "case", "signal"] | None = None,
                category: str | None = None, library: Library | None = None, limit: int = Query(20, ge=1, le=100),
                offset: int = Query(0, ge=0), s: Session = Depends(db)):
        stmt = select(Item, Source.name).join(Source, Item.source_id == Source.id)
        if q:
            stmt = stmt.where(or_(Item.title.contains(q, autoescape=True), Item.summary.contains(q, autoescape=True),
                                  cast(Item.tags, String).contains(q, autoescape=True)))
        if status:
            stmt = stmt.where(Item.status == status)
        if source_id:
            stmt = stmt.where(Item.source_id == source_id)
        if library:
            stmt = stmt.where(library_filter(library))
        if kind:
            stmt = stmt.where(Item.kind == kind)
        if category:
            stmt = stmt.where(Item.category == category)
        total = s.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = [{"id": i.id, "title": i.title, "summary": i.summary, "source": source,
                 "category": i.category, "kind": i.kind, "status": i.status,
                 "resource_count": len(i.resources), "has_content": bool(i.content), "tags": i.tags,
                 "published_at": i.published_at} for i, source in s.execute(
                     stmt.order_by(Item.id.desc()).offset(offset).limit(limit))]
        return {"items": rows, "total": total, "offset": offset, "limit": limit}

    @app.get("/admin/library/{item_id}/raw", dependencies=guard)
    def raw(item_id: int, s: Session = Depends(db)):
        item = s.get(Item, item_id)
        if not item:
            raise HTTPException(404, "Unknown item")
        rows = s.execute(select(FeedEntry, FeedJob).join(FeedJob, FeedEntry.job_id == FeedJob.id).where(
            FeedJob.source_id == item.source_id, FeedEntry.external_id == item.external_id)).all()
        return [{"job_id": job.id, "raw": entry.raw} for entry, job in rows]

    @app.post("/admin/library/import", dependencies=guard)
    def batch_import(data: BatchInput, s: Session = Depends(db)):
        results = [store_item(row, s) for row in data.items]
        s.commit()
        return {"count": len(results), "items": results}

    @app.post("/admin/collection/jobs/{job_id}/enqueue", dependencies=guard)
    def enqueue(job_id: int, s: Session = Depends(db)):
        job = s.get(FeedJob, job_id)
        if not job:
            raise HTTPException(404, "Unknown job")
        if not job.enabled or job.lease_until > time.time():
            raise HTTPException(409, "Enable job and wait for active run")
        job.next_run_at = 0
        s.commit()
        return {"id": job_id, "status": "queued"}

    @app.get("/admin/users", dependencies=guard)
    def users(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0), s: Session = Depends(db)):
        rows = s.scalars(select(User).order_by(User.id.desc()).offset(offset).limit(limit))
        return {"total": count(s, User), "items": [{"id": u.id, "member_until": u.member_until,
                 "active": u.member_until > time.time()} for u in rows]}

    @app.post("/admin/users/{user_id}/rotate", dependencies=guard)
    def rotate(user_id: int, s: Session = Depends(db)):
        u = s.get(User, user_id)
        if not u:
            raise HTTPException(404, "Unknown user")
        token = secrets.token_urlsafe(32)
        u.token_hash = digest(token)
        s.commit()
        return {"id": user_id, "token": token}

    @app.get("/admin/reviews", dependencies=guard)
    def reviews(approved: bool | None = None, limit: int = Query(50, ge=1, le=100),
                offset: int = Query(0, ge=0), s: Session = Depends(db)):
        stmt = select(Feedback, Item.title).join(Item, Feedback.item_id == Item.id)
        if approved is not None:
            stmt = stmt.where(Feedback.approved.is_(approved))
        total = s.scalar(select(func.count()).select_from(stmt.subquery()))
        return {"total": total, "items": [{"id": f.id, "item_id": f.item_id, "title": title,
                "rating": f.rating, "comment": f.comment, "experience": f.experience, "approved": f.approved}
                for f, title in s.execute(stmt.order_by(Feedback.id.desc()).offset(offset).limit(limit))]}

    @app.post("/admin/resources/upload", dependencies=guard, status_code=201)
    async def upload(request: Request, filename: str = Query(min_length=1, max_length=200)):
        # Raw streaming avoids loading large multipart payloads into memory.
        # Files are never executed or unpacked. Newly uploaded files are NOT approved.
        if filename != Path(filename).name or "/" in filename or "\\" in filename or any(ord(x)<32 for x in filename):
            raise HTTPException(422, "Invalid filename")
        suffix = Path(filename).suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            raise HTTPException(415, "File extension not allowed")
        folder = root / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        if not folder.resolve().is_relative_to(root):
            raise HTTPException(400, "Unsafe resource directory")
        relative = "uploads/" + secrets.token_hex(16) + suffix
        path = root / relative
        size = 0
        created = False
        try:
            with path.open("xb") as f:
                created = True
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "File exceeds 50 MiB")
                    f.write(chunk)
            if not size:
                raise HTTPException(422, "Empty file")
        except BaseException:
            if created:
                path.unlink(missing_ok=True)
            raise
        return {"name": filename, "file": relative, "deliverable": False, "size": size,
                "safety_status": "manual_review_required"}
