"""Radar core: reviewed imports, server-side access control and feedback."""
import hashlib
import hmac
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator
from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String, Text, UniqueConstraint, cast, create_engine, func, or_, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool

class Base(DeclarativeBase):
    pass

class Source(Base):
    __tablename__ = "sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    public_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    allow_preview: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_member: Mapped[bool] = mapped_column(Boolean, default=False)
    rights_note: Mapped[str] = mapped_column(Text, default="")

class Item(Base):
    __tablename__ = "intelligence"
    __table_args__ = (UniqueConstraint("source_id", "external_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    external_id: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(30))
    tags: Mapped[list] = mapped_column(JSON, default=list)
    resources: Mapped[list] = mapped_column(JSON, default=list)
    has_tutorial: Mapped[bool] = mapped_column(Boolean, default=False)
    published_at: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)

class ItemOrigin(Base):
    __tablename__ = "item_origins"
    item_id: Mapped[int] = mapped_column(ForeignKey("intelligence.id"), primary_key=True)
    source_url: Mapped[str] = mapped_column(Text)

class ItemPresentation(Base):
    """Optional reviewed public resource metadata; existing items need no rewrite."""
    __tablename__ = "item_presentation"
    item_id: Mapped[int] = mapped_column(ForeignKey("intelligence.id"), primary_key=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


Library = Literal["resources", "news"]


def library_filter(library):
    resources = or_(Item.kind == "project", Item.has_tutorial.is_(True))
    return resources if library == "resources" else ~resources


class PresentationInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    outline: list[str] = Field(default_factory=list, max_length=80)
    cover_file: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_outline(self):
        if any(not line.strip() or len(line)>300 for line in self.outline):
            raise ValueError("Use actual course-directory entries, at most 300 characters each")
        return self


class ItemEvidence(Base):
    """A reviewed public note. A cleared row also prevents re-seeding it."""
    __tablename__ = "item_evidence"
    item_id: Mapped[int] = mapped_column(ForeignKey("intelligence.id"), primary_key=True)
    payment: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    def public_note(self):
        if self.note is None:
            return None
        return {**json.loads(self.note), "payment_label": PAYMENT_LABELS[self.payment]}

Payment = Literal["customer_reported", "test_only", "no_sales_reported",
                  "platform_payout", "crowdfunding", "not_established"]
PAYMENT_LABELS = {
    "customer_reported": "作者披露客户付费", "test_only": "原文仅披露自测单",
    "no_sales_reported": "作者披露阶段内零收入", "platform_payout": "作者披露平台结算",
    "crowdfunding": "作者披露众筹款", "not_established": "客户付款依据不足",
}

class EvidenceNote(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    payment: Payment
    attribution: str = Field(min_length=2, max_length=100)
    finding: str = Field(min_length=5, max_length=600)
    caveat: str = Field(min_length=5, max_length=600)
    checked_on: date
    supporting_url: HttpUrl | None = None
    supporting_fact: str | None = Field(default=None, min_length=3, max_length=300)

    @model_validator(mode="after")
    def support(self):
        if self.checked_on > datetime.now(timezone(timedelta(hours=8))).date():
            raise ValueError("The recorded source review date is in the future")
        if bool(self.supporting_url) != bool(self.supporting_fact):
            raise ValueError("Record both the supporting URL and the fact it supports")
        if self.supporting_url and (self.supporting_url.scheme != "https" or self.supporting_url.username or self.supporting_url.password):
            raise ValueError("Use a public HTTPS supporting URL without credentials")
        return self

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    member_until: Mapped[int] = mapped_column(Integer, default=0)

class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (UniqueConstraint("item_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("intelligence.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str] = mapped_column(Text)
    experience: Mapped[str] = mapped_column(String(30))
    approved: Mapped[bool] = mapped_column(Boolean, default=False)

class SourceInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    public_url: HttpUrl | None = None
    allow_preview: bool = False
    allow_member: bool = False
    rights_note: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def rights(self):
        if self.public_url and (self.public_url.username or self.public_url.password):
            raise ValueError("Public URL must not contain credentials")
        if (self.allow_preview or self.allow_member) and not self.rights_note.strip():
            raise ValueError("Record the verified usage rights first")
        return self

class ResourceInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    url: HttpUrl | None = None
    file: str | None = Field(default=None, max_length=500)
    deliverable: bool = False

    @model_validator(mode="after")
    def target(self):
        if bool(self.url) == bool(self.file):
            raise ValueError("Exactly one resource target is required")
        if self.url and (self.url.scheme != "https" or self.url.username or self.url.password):
            raise ValueError("Use an HTTPS link without credentials")
        return self

class ItemInput(BaseModel):
    expected_version: str | None = Field(default=None, min_length=64, max_length=64, exclude=True)
    source_id: int
    external_id: str = Field(min_length=1, max_length=500)
    source_url: HttpUrl | None = None
    evidence: EvidenceNote | None = None
    presentation: PresentationInput | None = Field(default=None, exclude=True)
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(min_length=1, max_length=2000)
    content: str = Field(default="", max_length=300000)
    category: str = Field(default="未分类", max_length=100)
    kind: Literal["project", "case", "signal"] = "signal"
    tags: list[str] = Field(default_factory=list, max_length=30)
    resources: list[ResourceInput] = Field(default_factory=list, max_length=100)
    has_tutorial: bool = False
    published_at: int = Field(ge=0, le=2147483647)

    @model_validator(mode="after")
    def origin(self):
        if self.source_url and (self.source_url.username or self.source_url.password):
            raise ValueError("Source URL must not contain credentials")
        if self.evidence and not self.source_url:
            raise ValueError("An editorial evidence note requires the original item URL")
        return self

class FeedbackInput(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=2000)
    experience: Literal["read", "tutorial", "tried"] = "read"

class MembershipInput(BaseModel):
    member_until: int = Field(ge=0, le=2147483647)

class ReviewInput(BaseModel):
    approved: bool

class StatusInput(BaseModel):
    status: Literal["draft", "published", "withdrawn"]
    version: str | None = Field(default=None, min_length=64, max_length=64)

def digest(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()

def create_app(database_url=None, admin_token=None, resource_dir=None):
    url = database_url or os.environ.get("RADAR_DATABASE_URL", "sqlite:///./radar.db")
    secret = admin_token if admin_token is not None else os.environ.get("RADAR_ADMIN_TOKEN", "")
    root = Path(resource_dir or os.environ.get("RADAR_RESOURCE_DIR", "./resources")).resolve()
    opts = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {}
    if url in ("sqlite://", "sqlite:///:memory:"):
        opts["poolclass"] = StaticPool
    engine = create_engine(url, **opts)

    @asynccontextmanager
    async def lifespan(app):
        Base.metadata.create_all(engine)
        from backend.workflow import ensure_index
        ensure_index(engine)
        yield
        engine.dispose()

    app = FastAPI(title="SideHustle Radar", version="0.8.1", lifespan=lifespan)

    def db():
        with Session(engine) as s:
            yield s

    def bearer(authorization):
        if not authorization or not authorization.startswith("Bearer "):
            return ""
        return authorization[7:]

    def admin(authorization: str | None = Header(None)):
        if len(secret) < 24 or not hmac.compare_digest(bearer(authorization).encode(), secret.encode()):
            raise HTTPException(401, "Admin authentication required")

    def user(authorization: str | None = Header(None), s: Session = Depends(db)):
        if authorization is None:
            return None
        token = bearer(authorization)
        u = s.scalar(select(User).where(User.token_hash == digest(token))) if token else None
        if u is None:
            raise HTTPException(401, "Invalid user token")
        return u

    def member(u):
        if not u or u.member_until <= time.time():
            raise HTTPException(403, "Active membership required")

    def visible(s, item_id):
        row = s.execute(select(Item, Source).join(Source, Item.source_id == Source.id).where(
            Item.id == item_id, Item.status == "published", Source.allow_preview.is_(True))).first()
        if row is None:
            raise HTTPException(404, "Intelligence not found")
        return row[0], row[1]

    def eligible_resources(item, source):
        return [(i, r) for i, r in enumerate(item.resources) if source.allow_member and r.get("deliverable")]

    def preview(s, item, source, evidence):
        score, count = s.execute(select(func.avg(Feedback.rating), func.count(Feedback.id)).where(
            Feedback.item_id == item.id, Feedback.approved.is_(True))).one()
        origin = s.get(ItemOrigin, item.id)
        meta = s.get(ItemPresentation, item.id)
        presentation = json.loads(meta.note) if meta and meta.note else {}
        from backend.portal_assets import resolve_cover
        cover_path = f"/intelligence/{item.id}/cover" if resolve_cover(root, presentation.get("cover_file")) else None
        return {"library": "resources" if item.kind == "project" or item.has_tutorial else "news",
                "presentation": {"outline": presentation.get("outline", []), "cover_path": cover_path},
                "id": item.id, "title": item.title, "summary": item.summary, "category": item.category,
                "kind": item.kind, "tags": item.tags, "published_at": item.published_at,
                "website_path": "/?id="+str(item.id),
                "evidence": evidence.public_note() if evidence and origin else None,
                "source": source.name, "source_url": origin.source_url if origin else source.public_url,
                "source_url_kind": "item" if origin else ("source_homepage" if source.public_url else None),
                "has_tutorial": bool(source.allow_member and item.has_tutorial and (item.content or eligible_resources(item, source))),
                "has_full_content": bool(source.allow_member and item.content),
                "resource_count": len(eligible_resources(item, source)),
                "score": round(float(score), 2) if count else None, "rating_count": count}

    @app.get("/health")
    def health(s: Session = Depends(db)):
        s.execute(select(1))
        return {"status": "ok"}

    @app.put("/admin/sources", dependencies=[Depends(admin)])
    def save_source(data: SourceInput, s: Session = Depends(db)):
        source = s.scalar(select(Source).where(Source.name == data.name)) or Source(name=data.name)
        for k, v in data.model_dump(mode="json").items():
            setattr(source, k, v)
        s.add(source); s.commit(); s.refresh(source)
        return {"id": source.id}

    @app.get("/admin/sources", dependencies=[Depends(admin)])
    def sources(s: Session = Depends(db)):
        return [{"id": x.id, "name": x.name, "allow_preview": x.allow_preview, "allow_member": x.allow_member,
                 "public_url": x.public_url, "rights_note": x.rights_note} for x in s.scalars(select(Source))]

    def store_item(data: ItemInput, s: Session, *, channel=None, raw=None):
        """Upsert without committing: caller owns the transaction."""
        source=s.get(Source,data.source_id)
        if source is None:
            raise HTTPException(404, "Unknown source")
        item = s.scalar(select(Item).where(Item.source_id == data.source_id, Item.external_id == data.external_id))
        vals = data.model_dump(mode="json", exclude={"evidence"})
        source_url = vals.pop("source_url")
        origin = s.get(ItemOrigin, item.id) if item is not None else None
        old_url = origin.source_url if origin else None
        record = s.get(ItemEvidence, item.id) if item is not None else None
        old_note = record.note if record else None
        meta = s.get(ItemPresentation, item.id) if item is not None else None
        old_presentation = meta.note if meta else None
        new_presentation = old_presentation
        if "presentation" in data.model_fields_set:
            p = data.presentation
            if p and p.cover_file:
                from backend.portal_assets import resolve_cover
                if resolve_cover(root, p.cover_file) is None:
                    raise HTTPException(422, "Upload an approved public raster cover first")
            new_presentation = p.model_dump_json() if p and (p.outline or p.cover_file) else None
        # Older import clients omit this field. Keep the note only on its original URL.
        new_note = old_note if old_url == source_url else None
        if "evidence" in data.model_fields_set:
            new_note = data.evidence.model_dump_json() if data.evidence else None
        if old_note and new_note == old_note and old_url != source_url:
            raise HTTPException(422, "Review the evidence against the new source URL first")
        fp = digest(" ".join((data.content or data.title + " " + data.summary).split()).casefold())
        from backend.workflow import review_condition, reviewed_write, version
        condition=None
        if data.expected_version is not None:
            if item is None:
                raise HTTPException(409,"Record changed; refresh before saving")
            condition=review_condition(s,item,source)
            if version(s,item,source)!=data.expected_version:
                raise HTTPException(409,"Record changed; refresh before saving")
        elif item is not None and (old_note != new_note or old_presentation != new_presentation):
            condition = review_condition(s, item, source)
        if item is None:
            item = Item(**vals, status="draft", fingerprint=fp)
        else:
            if all(getattr(item, k) == v for k, v in vals.items()) and old_url == source_url and old_note == new_note and old_presentation == new_presentation:
                if condition is not None and not reviewed_write(s,item,condition,{"status":item.status}):
                    raise HTTPException(409,"Record changed during review; refresh before saving")
                return {"id": item.id, "status": item.status, "unchanged": True, "duplicate_ids": []}
            if condition is not None:
                if not reviewed_write(s,item,condition,{**vals,"status":"draft","fingerprint":fp}):
                    raise HTTPException(409,"Record changed during review; refresh before saving")
            else:
                for k, v in vals.items():
                    setattr(item, k, v)
                item.status = "draft"; item.fingerprint = fp
        s.add(item); s.flush()
        if new_note != old_note:
            if record is None:
                record = ItemEvidence(item_id=item.id)
            record.note = new_note
            record.payment = data.evidence.payment if new_note else None
            s.add(record)
        if old_presentation != new_presentation:
            if meta is None:
                meta = ItemPresentation(item_id=item.id)
            meta.note = new_presentation
            s.add(meta)
        if source_url:
            if origin is None:
                origin = ItemOrigin(item_id=item.id, source_url=source_url)
            else:
                origin.source_url = source_url
            s.add(origin)
        elif origin:
            s.delete(origin)
        from backend.workflow import snapshot, duplicates
        snapshot(s,item,data,channel,raw)
        return {"id": item.id, "status": item.status, "duplicate_ids": duplicates(s,item), "unchanged": False}

    @app.put("/admin/intelligence", dependencies=[Depends(admin)])
    def import_item(data: ItemInput, s: Session = Depends(db)):
        result = store_item(data, s)
        s.commit()
        return result

    @app.get("/admin/intelligence", dependencies=[Depends(admin)])
    def admin_items(s: Session = Depends(db), limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
        return [{"id": x.id, "title": x.title, "status": x.status, "source_id": x.source_id} for x in
                s.scalars(select(Item).order_by(Item.id.desc()).offset(offset).limit(limit))]

    @app.get("/admin/intelligence/{item_id}", dependencies=[Depends(admin)])
    def admin_item(item_id: int, s: Session = Depends(db)):
        x = s.get(Item, item_id)
        if not x:
            raise HTTPException(404, "Unknown item")
        origin = s.get(ItemOrigin, x.id)
        evidence = s.get(ItemEvidence, x.id)
        meta = s.get(ItemPresentation, x.id)
        from backend.workflow import version
        return {**{c.name: getattr(x, c.name) for c in Item.__table__.columns},
                "source_url": origin.source_url if origin else None,
                "evidence": json.loads(evidence.note) if evidence and evidence.note else None,
                "presentation": json.loads(meta.note) if meta and meta.note else None,
                "version": version(s,x,s.get(Source,x.source_id))}

    @app.put("/admin/intelligence/{item_id}/status", dependencies=[Depends(admin)])
    def set_status(item_id: int, data: StatusInput, s: Session = Depends(db)):
        item = s.get(Item, item_id)
        if not item:
            raise HTTPException(404, "Unknown item")
        from backend.workflow import review_condition, reviewed_write, version
        source=s.get(Source,item.source_id)
        condition=review_condition(s,item,source)
        if data.version is not None and version(s,item,source)!=data.version:
            raise HTTPException(409,"Record changed; refresh before changing status")
        if data.status == "published":
            from backend.workflow_rules import publication_issues
            issues=publication_issues(item,source)
            if issues:
                raise HTTPException(409,"；".join(issues))
        if not reviewed_write(s,item,condition,{"status":data.status}):
            raise HTTPException(409,"Record changed during review; refresh before changing status")
        s.commit()
        return {"status": data.status}

    @app.post("/admin/users", dependencies=[Depends(admin)], status_code=201)
    def create_user(s: Session = Depends(db)):
        token = secrets.token_urlsafe(32)
        u = User(token_hash=digest(token), member_until=0)
        s.add(u); s.commit(); s.refresh(u)
        return {"id": u.id, "token": token}

    @app.put("/admin/users/{user_id}/membership", dependencies=[Depends(admin)])
    def set_member(user_id: int, data: MembershipInput, s: Session = Depends(db)):
        u = s.get(User, user_id)
        if not u:
            raise HTTPException(404, "Unknown user")
        u.member_until = data.member_until; s.commit()
        return {"id": user_id, "member_until": data.member_until, "grant_type": "manual"}

    @app.get("/membership")
    def membership(u=Depends(user)):
        return {"authenticated": bool(u), "active": bool(u and u.member_until > time.time()),
                "member_until": u.member_until if u else None, "payment_available": False}

    @app.get("/intelligence")
    def search(q: str = Query("", max_length=200), category: str | None = None,
               kind: Literal["project", "case", "signal"] | None = None,
               sort: Literal["latest", "score"] = "latest", limit: int = Query(20, ge=1, le=100),
               has_tutorial: bool | None = None, source_id: int | None = None,
               library: Library | None = None,
               evidence: Literal["reviewed"] | Payment | None = None,
               offset: int = Query(0, ge=0), s: Session = Depends(db), u=Depends(user)):
        stmt = select(Item, Source, ItemEvidence).join(Source, Item.source_id == Source.id).outerjoin(
            ItemEvidence, ItemEvidence.item_id == Item.id).where(
            Item.status == "published", Source.allow_preview.is_(True))
        if library:
            stmt = stmt.where(library_filter(library))
        if evidence:
            stmt = stmt.where(ItemEvidence.payment.is_not(None) if evidence == "reviewed" else ItemEvidence.payment == evidence)
        if q:
            stmt = stmt.where(or_(func.lower(Item.title).contains(q.lower(), autoescape=True),
                                  func.lower(Item.summary).contains(q.lower(), autoescape=True),
                                  func.lower(ItemEvidence.note).contains(q.lower(), autoescape=True),
                                  func.lower(Item.category).contains(q.lower(), autoescape=True),
                                  func.lower(cast(Item.tags, String)).contains(q.lower(), autoescape=True)))
        if category:
            stmt = stmt.where(Item.category == category)
        if kind:
            stmt = stmt.where(Item.kind == kind)
        if source_id is not None:
            stmt = stmt.where(Item.source_id == source_id)
        if has_tutorial is not None:
            # Published items must have text or a reviewed deliverable resource when marked as tutorials.
            available = Item.has_tutorial.is_(True) & Source.allow_member.is_(True)
            stmt = stmt.where(available if has_tutorial else ~available)
        total = s.scalar(select(func.count()).select_from(stmt.subquery()))
        if sort == "score":
            rating = select(func.avg(Feedback.rating)).where(Feedback.item_id == Item.id,
                        Feedback.approved.is_(True)).correlate(Item).scalar_subquery()
            stmt = stmt.order_by(func.coalesce(rating, 0).desc())
        stmt = stmt.order_by(Item.published_at.desc(), Item.id.desc())
        return {"items": [preview(s, i, src, note) for i, src, note in s.execute(stmt.offset(offset).limit(limit))],
                "limit": limit, "offset": offset, "total": total}

    @app.get("/categories")
    def categories(library: Library | None = None, s: Session = Depends(db), u=Depends(user)):
        stmt = select(Item.category, func.count(Item.id)).join(Source, Item.source_id == Source.id).where(
            Item.status == "published", Source.allow_preview.is_(True))
        if library:
            stmt = stmt.where(library_filter(library))
        rows = s.execute(stmt.group_by(Item.category).order_by(Item.category)).all()
        return [{"category": category, "count": count} for category, count in rows]

    @app.get("/intelligence/{item_id}")
    def detail(item_id: int, s: Session = Depends(db), u=Depends(user)):
        item, source = visible(s, item_id)
        return preview(s, item, source, s.get(ItemEvidence, item.id))

    @app.get("/intelligence/{item_id}/content")
    def full(item_id: int, render: bool = False, s: Session = Depends(db), u=Depends(user)):
        member(u)
        i, src = visible(s, item_id)
        if not src.allow_member or not i.content:
            raise HTTPException(404, "No deliverable content")
        result = {"id": i.id, "content": i.content, "has_tutorial": i.has_tutorial}
        if render:
            from backend.reader import reading_view
            result["reading"] = reading_view(i.id, i.content, eligible_resources(i, src))
        return result

    @app.get("/intelligence/{item_id}/resources")
    def resources(item_id: int, s: Session = Depends(db), u=Depends(user)):
        member(u)
        i, src = visible(s, item_id)
        return [{"name": r["name"], "url": r["url"]} if r.get("url") else
                {"name": r["name"], "download_path": f"/intelligence/{i.id}/resources/{idx}/download"}
                for idx, r in eligible_resources(i, src)]

    @app.get("/intelligence/{item_id}/resources/{index}/download")
    def download(item_id: int, index: int, s: Session = Depends(db), u=Depends(user)):
        member(u)
        i, src = visible(s, item_id)
        r = dict(eligible_resources(i, src)).get(index)
        if not r or not r.get("file"):
            raise HTTPException(404, "Resource unavailable")
        rel = Path(r["file"])
        path = (root / rel).resolve()
        if rel.is_absolute() or not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, "Resource unavailable")
        download_name = r["name"].replace("\\", "/").split("/")[-1]
        if not Path(download_name).suffix and path.suffix:
            download_name += path.suffix
        return FileResponse(path, filename=download_name, media_type="application/octet-stream",
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.put("/intelligence/{item_id}/feedback")
    def submit(item_id: int, data: FeedbackInput, s: Session = Depends(db), u=Depends(user)):
        if not u:
            raise HTTPException(401, "Authentication required")
        visible(s, item_id)
        f = s.scalar(select(Feedback).where(Feedback.item_id == item_id, Feedback.user_id == u.id))
        if f is None:
            f = Feedback(item_id=item_id, user_id=u.id)
        for k, v in data.model_dump().items():
            setattr(f, k, v)
        f.approved = False
        s.add(f); s.commit(); s.refresh(f)
        return {"id": f.id, "status": "pending_review"}

    @app.get("/intelligence/{item_id}/feedback")
    def comments(item_id: int, s: Session = Depends(db), u=Depends(user)):
        visible(s, item_id)
        return [{"rating": f.rating, "comment": f.comment, "experience": f.experience} for f in
                s.scalars(select(Feedback).where(Feedback.item_id == item_id, Feedback.approved.is_(True))
                          .order_by(Feedback.id.desc()).limit(100))]

    @app.get("/admin/feedback", dependencies=[Depends(admin)])
    def review_queue(s: Session = Depends(db)):
        return [{"id": f.id, "item_id": f.item_id, "rating": f.rating, "comment": f.comment,
                 "experience": f.experience, "approved": f.approved} for f in
                s.scalars(select(Feedback).where(Feedback.approved.is_(False)).limit(100))]

    @app.put("/admin/feedback/{feedback_id}", dependencies=[Depends(admin)])
    def moderate(feedback_id: int, data: ReviewInput, s: Session = Depends(db)):
        f = s.get(Feedback, feedback_id)
        if not f:
            raise HTTPException(404, "Unknown feedback")
        f.approved = data.approved; s.commit()
        return {"approved": data.approved}

    @app.middleware("http")
    async def no_cache(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    from backend.collection import register_collection
    register_collection(app, db, admin, store_item)
    from backend.operations import register_operations
    register_operations(app, db, admin, store_item, root)
    from backend.intake import register_intake
    register_intake(app, db, admin, store_item, root)
    from backend.public_radar import register_radar
    register_radar(app, db, admin, store_item)
    from backend.site import register_site
    register_site(app)
    from backend.portal_assets import register_covers
    register_covers(app, db, admin, visible, root)
    from backend.source_pack import register_source_pack
    register_source_pack(app, db, admin, store_item)
    from backend.workflow import register_workflow
    register_workflow(app, db, admin, store_item)
    return app

app = create_app()
