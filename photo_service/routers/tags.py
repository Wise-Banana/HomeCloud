from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import select

from photo_service.database import get_db, photos, tags, photo_tags


class TagBody(BaseModel):
    tag: str

router = APIRouter()


@router.get("/tags")
async def list_tags(db: Session = Depends(get_db)):
    rows = db.execute(select(tags.c.name).order_by(tags.c.name)).fetchall()
    return JSONResponse(content={"tags": [r.name for r in rows]})


@router.post("/photos/{hash}/tags")
async def add_tag_to_photo(hash: str, body: TagBody, db: Session = Depends(get_db)):
    tag_name = body.tag.strip()
    if not tag_name:
        return JSONResponse(status_code=400, content={"error": "tag name required"})
    if "/" in tag_name:
        return JSONResponse(status_code=400, content={"error": "tag name may not contain /"})

    photo_row = db.execute(photos.select().where(photos.c.hash == hash)).fetchone()
    if photo_row is None:
        return JSONResponse(status_code=404, content={"error": "photo not found"})

    row = db.execute(tags.select().where(tags.c.name == tag_name)).fetchone()
    if row is None:
        result = db.execute(tags.insert().values(name=tag_name))
        tag_id = result.inserted_primary_key[0]
    else:
        tag_id = row.id

    existing = db.execute(
        photo_tags.select().where(
            photo_tags.c.photo_hash == hash,
            photo_tags.c.tag_id == tag_id,
        )
    ).fetchone()
    added = existing is None
    if added:
        db.execute(photo_tags.insert().values(photo_hash=hash, tag_id=tag_id))
    db.commit()
    return JSONResponse(content={"tag": tag_name, "added": added})


@router.get("/photos/{hash}/tags")
async def get_photo_tags(hash: str, db: Session = Depends(get_db)):
    rows = db.execute(
        select(tags.c.name)
        .join(photo_tags, tags.c.id == photo_tags.c.tag_id)
        .where(photo_tags.c.photo_hash == hash)
        .order_by(tags.c.name)
    ).fetchall()
    return JSONResponse(content={"tags": [r.name for r in rows]})


@router.delete("/photos/{hash}/tags/{tag_name}")
async def remove_tag_from_photo(hash: str, tag_name: str, db: Session = Depends(get_db)):
    row = db.execute(tags.select().where(tags.c.name == tag_name)).fetchone()
    if row is not None:
        db.execute(
            photo_tags.delete().where(
                photo_tags.c.photo_hash == hash,
                photo_tags.c.tag_id == row.id,
            )
        )
        db.commit()
    return JSONResponse(content={"removed": True})


@router.delete("/tags/{tag_name}")
async def delete_tag(tag_name: str, db: Session = Depends(get_db)):
    row = db.execute(tags.select().where(tags.c.name == tag_name)).fetchone()
    if row is None:
        return JSONResponse(content={"deleted": False, "detached_from": 0})

    count_result = db.execute(
        select(photo_tags).where(photo_tags.c.tag_id == row.id)
    ).fetchall()
    n = len(count_result)

    db.execute(photo_tags.delete().where(photo_tags.c.tag_id == row.id))
    db.execute(tags.delete().where(tags.c.id == row.id))
    db.commit()
    return JSONResponse(content={"deleted": True, "detached_from": n})
