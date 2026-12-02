"""V0.8 portal presentation and safe public raster cover staging."""
import re
import secrets
from pathlib import Path

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse

MAX_COVER = 5 * 1024 * 1024
COVER_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}


def raster_type(head):
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return ".webp"
    return None


def resolve_cover(root, relative):
    if not relative or not re.fullmatch(r"covers/[0-9a-f]{32}\.(?:png|jpg|webp)", relative):
        return None
    path = (root / relative).resolve()
    try:
        if not path.is_relative_to(root / "covers") or not path.is_file() or not 0 < path.stat().st_size <= MAX_COVER:
            return None
        with path.open("rb") as stream:
            return path if raster_type(stream.read(16)) == path.suffix else None
    except OSError:
        return None


class ReadingPreviewInput(BaseModel):
    content: str = Field(max_length=300000)


def register_covers(app, db, admin, visible, root):
    from backend.app import ItemPresentation
    import json

    @app.post("/admin/portal/reading-preview", dependencies=[Depends(admin)])
    def preview_reading(data: ReadingPreviewInput):
        from backend.reader import reading_view
        # No attachment access in unsaved editor previews; members see only
        # published, approved attachments through the ordinary resource route.
        return reading_view(0, data.content, [])

    @app.post("/admin/portal/covers", dependencies=[Depends(admin)], status_code=201)
    async def stage_cover(request: Request, filename: str = Query(min_length=1, max_length=200)):
        """Separate explicitly public-cover upload; never repurpose private attachments."""
        suffix = Path(filename).suffix.lower()
        if suffix == ".jpeg":
            suffix = ".jpg"
        if suffix not in COVER_TYPES:
            raise HTTPException(415, "Use PNG, JPEG or WebP")
        folder = root / "covers"
        folder.mkdir(parents=True, exist_ok=True)
        if folder.resolve() != folder:
            raise HTTPException(422, "Unsafe cover directory")
        relative = "covers/" + secrets.token_hex(16) + suffix
        path = root / relative
        created = False
        try:
            with path.open("xb") as stream:
                created = True
                size = 0
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_COVER:
                        raise HTTPException(413, "Cover exceeds 5 MiB")
                    stream.write(chunk)
            if resolve_cover(root, relative) is None:
                raise HTTPException(415, "Invalid raster image signature")
        except BaseException:
            if created:
                path.unlink(missing_ok=True)
            raise
        return {"cover_file": relative, "size": size, "status": "staged_for_review"}

    @app.get("/intelligence/{item_id}/cover")
    def cover(item_id: int, s=Depends(db)):
        visible(s, item_id)
        meta = s.get(ItemPresentation, item_id)
        path = resolve_cover(root, json.loads(meta.note).get("cover_file")) if meta and meta.note else None
        if path is None:
            raise HTTPException(404, "No public cover")
        return FileResponse(path, media_type=COVER_TYPES[path.suffix], headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        })
