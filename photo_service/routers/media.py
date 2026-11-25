from fastapi import APIRouter, HTTPException

router = APIRouter()


@router.get("/media/{photo_hash}")
async def get_media(photo_hash: str):
    raise HTTPException(status_code=501, detail="Not implemented")


@router.get("/thumbnails/{photo_hash}")
async def get_thumbnail(photo_hash: str):
    raise HTTPException(status_code=501, detail="Not implemented")
