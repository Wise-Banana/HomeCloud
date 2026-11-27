from pathlib import Path
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import select

import photo_service.config as config
from photo_service.database import get_db, photos, photo_tags

router = APIRouter()


class DeleteRequest(BaseModel):
    hashes: List[str]


@router.post("/photos/delete")
async def delete_photos(body: DeleteRequest, db: Session = Depends(get_db)):
    deleted = []
    errors = []
    for h in body.hashes:
        try:
            row = db.execute(select(photos).where(photos.c.hash == h)).fetchone()
            if not row:
                errors.append({"hash": h, "error": "not found"})
                continue
            ext = Path(row.original_filename or "").suffix.lower()
            orig = Path(config.STORAGE_PATH) / "originals" / f"{h}{ext}"
            if orig.exists():
                orig.unlink()
            if row.thumbnail_path:
                thumb = Path(config.STORAGE_PATH) / row.thumbnail_path
                if thumb.exists():
                    thumb.unlink()
            db.execute(photo_tags.delete().where(photo_tags.c.photo_hash == h))
            db.execute(photos.delete().where(photos.c.hash == h))
            db.commit()
            deleted.append(h)
        except Exception as e:
            errors.append({"hash": h, "error": str(e)})
    return {"deleted": deleted, "errors": errors}


@router.get("/thumbnails/{photo_hash}")
async def get_thumbnail(photo_hash: str, db: Session = Depends(get_db)):
    result = db.execute(select(photos).where(photos.c.hash == photo_hash))
    row = result.fetchone()
    if row is None or row.thumbnail_path is None:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    path = Path(config.STORAGE_PATH) / row.thumbnail_path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file not found on disk")
    return FileResponse(str(path), media_type="image/jpeg")


@router.get("/media/{photo_hash}")
async def get_media(photo_hash: str, db: Session = Depends(get_db)):
    result = db.execute(select(photos).where(photos.c.hash == photo_hash))
    row = result.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Media not found")
    ext = Path(row.original_filename or "").suffix
    path = Path(config.STORAGE_PATH) / "originals" / f"{photo_hash}{ext}"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Media file not found on disk")
    return FileResponse(str(path), media_type=row.mime_type)
