from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import select

import photo_service.config as config
from photo_service.database import get_db, photos

router = APIRouter()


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
